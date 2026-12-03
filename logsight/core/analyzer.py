"""Статистика по набору записей: уровни, таймлайн, шаблоны сообщений, HTTP, аномалии.

Ключевые идеи:
* Шаблонизация сообщений: числа, UUID, IP, hex, пути с id заменяются на плейсхолдеры,
  чтобы "user 42 not found" и "user 17 not found" схлопывались в один шаблон.
* Таймлайн строится по автоматически подобранному шагу (чтобы было ~60-120 корзин).
* Аномалии: корзины, где число ошибок/записей > mean + k*sigma (z-score), плюс
  "новые" шаблоны ошибок, впервые появившиеся во второй половине интервала.
"""
from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from .models import LogEntry, LEVELS

_TEMPLATE_SUBS = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), "<ip>"),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.I), "<hex>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[\d.,:+\-Z]*"), "<ts>"),
    (re.compile(r"(?<=[/=:#])\d+"), "<n>"),
    (re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|s|us|µs|kb|mb|gb|b|%)\b", re.I), "<measure>"),
    (re.compile(r"\b\d+\b"), "<n>"),
    (re.compile(r'"[^"]{0,80}"'), '"<str>"'),
    (re.compile(r"\s+"), " "),
]


def templatize(message: str) -> str:
    t = message.strip()
    for pat, repl in _TEMPLATE_SUBS:
        t = pat.sub(repl, t)
    return t[:200]


@dataclass
class TimeBucket:
    start: datetime
    total: int = 0
    by_level: dict[str, int] = field(default_factory=dict)


@dataclass
class Anomaly:
    kind: str           # "spike" | "error_burst" | "new_error" | "gap"
    at: datetime | None
    score: float
    description: str
    sample: str | None = None


@dataclass
class Report:
    total_lines: int = 0
    total_entries: int = 0
    filtered_entries: int = 0
    formats: dict[str, int] = field(default_factory=dict)
    levels: dict[str, int] = field(default_factory=dict)
    time_start: datetime | None = None
    time_end: datetime | None = None
    without_timestamp: int = 0
    bucket_seconds: int = 0
    timeline: list[TimeBucket] = field(default_factory=list)
    top_sources: list[tuple[str, int]] = field(default_factory=list)
    top_messages: list[tuple[str, int, str]] = field(default_factory=list)   # (template, count, example)
    top_errors: list[tuple[str, int, str]] = field(default_factory=list)
    exceptions: list[tuple[str, int]] = field(default_factory=list)
    http: dict[str, Any] | None = None
    anomalies: list[Anomaly] = field(default_factory=list)
    multiline_entries: int = 0

    @property
    def duration(self) -> timedelta | None:
        if self.time_start and self.time_end:
            return self.time_end - self.time_start
        return None

    @property
    def error_count(self) -> int:
        return sum(v for k, v in self.levels.items() if k in ("ERROR", "CRITICAL", "FATAL"))

    @property
    def rate_per_min(self) -> float | None:
        d = self.duration
        if d and d.total_seconds() > 0:
            return self.filtered_entries / (d.total_seconds() / 60)
        return None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["time_start"] = self.time_start.isoformat() if self.time_start else None
        d["time_end"] = self.time_end.isoformat() if self.time_end else None
        d["duration_seconds"] = self.duration.total_seconds() if self.duration else None
        d["error_count"] = self.error_count
        d["rate_per_min"] = self.rate_per_min
        d["timeline"] = [{"start": b.start.isoformat(), "total": b.total, "by_level": b.by_level}
                         for b in self.timeline]
        d["anomalies"] = [{**asdict(a), "at": a.at.isoformat() if a.at else None} for a in self.anomalies]
        d["top_messages"] = [{"template": t, "count": c, "example": e} for t, c, e in self.top_messages]
        d["top_errors"] = [{"template": t, "count": c, "example": e} for t, c, e in self.top_errors]
        return d


# ------------------------------------------------------------- helpers
def _to_utc(ts: datetime) -> datetime:
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


_BUCKET_STEPS = [1, 5, 10, 30, 60, 300, 600, 900, 1800, 3600, 3 * 3600, 6 * 3600, 12 * 3600, 86400, 7 * 86400]


def choose_bucket(span_seconds: float, target: int = 80) -> int:
    for step in _BUCKET_STEPS:
        if span_seconds / step <= target:
            return step
    return _BUCKET_STEPS[-1]


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    k = (len(s) - 1) * p
    f, c = math.floor(k), math.ceil(k)
    return s[f] if f == c else s[f] + (s[c] - s[f]) * (k - f)


# ------------------------------------------------------------- main
def analyze(entries: Iterable[LogEntry], *, top_n: int = 10, total_lines: int | None = None,
            z_threshold: float = 3.0) -> Report:
    rep = Report()
    levels: Counter = Counter()
    formats: Counter = Counter()
    sources: Counter = Counter()
    messages: Counter = Counter()
    msg_example: dict[str, str] = {}
    errors: Counter = Counter()
    err_example: dict[str, str] = {}
    err_first_seen: dict[str, datetime] = {}
    exceptions: Counter = Counter()
    stamped: list[tuple[datetime, str | None]] = []
    http_status: Counter = Counter()
    http_paths: Counter = Counter()
    http_ips: Counter = Counter()
    http_methods: Counter = Counter()
    http_slow: list[tuple[float, str]] = []
    durations: list[float] = []
    bytes_total = 0

    for e in entries:
        rep.total_entries += 1
        formats[e.format] += 1
        levels[e.level or "UNKNOWN"] += 1
        if e.source:
            sources[e.source] += 1
        tpl = templatize(e.message)
        messages[tpl] += 1
        msg_example.setdefault(tpl, e.message[:300])
        if e.level_rank >= 5:
            errors[tpl] += 1
            err_example.setdefault(tpl, e.raw[:300])
            if e.timestamp:
                err_first_seen.setdefault(tpl, _to_utc(e.timestamp))
        if "exception" in e.fields:
            exceptions[e.fields["exception"]] += 1
        if e.fields.get("multiline"):
            rep.multiline_entries += 1
        if e.timestamp:
            stamped.append((_to_utc(e.timestamp), e.level))
        else:
            rep.without_timestamp += 1
        if e.format == "access":
            f = e.fields
            http_status[f["status"]] += 1
            http_paths[re.sub(r"\?.*$", "", f["path"])] += 1
            http_ips[f["ip"]] += 1
            http_methods[f["method"]] += 1
            bytes_total += f.get("size", 0)
            if "duration_ms" in f:
                durations.append(f["duration_ms"])
                http_slow.append((f["duration_ms"], f"{f['method']} {f['path']}"))
        elif "duration_ms" in e.fields:
            try:
                durations.append(float(e.fields["duration_ms"]))
            except (TypeError, ValueError):
                pass

    rep.filtered_entries = rep.total_entries
    rep.total_lines = total_lines or rep.total_entries
    rep.formats = dict(formats.most_common())
    rep.levels = {lvl: levels[lvl] for lvl in LEVELS if levels[lvl]}
    if levels["UNKNOWN"]:
        rep.levels["UNKNOWN"] = levels["UNKNOWN"]
    rep.top_sources = sources.most_common(top_n)
    rep.top_messages = [(t, c, msg_example[t]) for t, c in messages.most_common(top_n)]
    rep.top_errors = [(t, c, err_example[t]) for t, c in errors.most_common(top_n)]
    rep.exceptions = exceptions.most_common(top_n)

    if http_status:
        rep.http = {
            "requests": sum(http_status.values()),
            "status": dict(sorted(http_status.items())),
            "status_classes": {f"{k}xx": sum(v for s, v in http_status.items() if s // 100 == k)
                               for k in (2, 3, 4, 5) if any(s // 100 == k for s in http_status)},
            "methods": dict(http_methods.most_common()),
            "top_paths": http_paths.most_common(top_n),
            "top_ips": http_ips.most_common(top_n),
            "bytes_total": bytes_total,
            "error_rate": round(100 * sum(v for s, v in http_status.items() if s >= 500)
                                / max(1, sum(http_status.values())), 2),
            "slowest": sorted(http_slow, reverse=True)[:top_n],
        }
    if durations:
        lat = {"count": len(durations), "p50": percentile(durations, .5), "p90": percentile(durations, .9),
               "p99": percentile(durations, .99), "max": max(durations), "avg": statistics.fmean(durations)}
        rep.http = {**(rep.http or {}), "latency_ms": lat}

    # ---- timeline + anomalies
    if stamped:
        stamped.sort(key=lambda x: x[0])
        rep.time_start, rep.time_end = stamped[0][0], stamped[-1][0]
        span = (rep.time_end - rep.time_start).total_seconds()
        step = choose_bucket(span)
        rep.bucket_seconds = step
        base = rep.time_start.replace(microsecond=0)
        base = base - timedelta(seconds=base.timestamp() % step)
        buckets: dict[int, TimeBucket] = {}
        n_buckets = int(span // step) + 1
        for i in range(n_buckets):
            buckets[i] = TimeBucket(base + timedelta(seconds=i * step))
        for ts, lvl in stamped:
            idx = int((ts - base).total_seconds() // step)
            b = buckets.get(idx) or buckets.setdefault(idx, TimeBucket(base + timedelta(seconds=idx * step)))
            b.total += 1
            b.by_level[lvl or "UNKNOWN"] = b.by_level.get(lvl or "UNKNOWN", 0) + 1
        rep.timeline = [buckets[i] for i in sorted(buckets)]
        rep.anomalies = _detect_anomalies(rep.timeline, step, z_threshold, err_first_seen, err_example,
                                          rep.time_start, rep.time_end, stamped)
    return rep


def _detect_anomalies(timeline: list[TimeBucket], step: int, z: float, err_first_seen, err_example,
                      t0: datetime, t1: datetime, stamped) -> list[Anomaly]:
    out: list[Anomaly] = []
    if len(timeline) >= 6:
        totals = [b.total for b in timeline]
        errs = [sum(v for k, v in b.by_level.items() if k in ("ERROR", "CRITICAL", "FATAL")) for b in timeline]
        for name, series, kind in (("записей", totals, "spike"), ("ошибок", errs, "error_burst")):
            mean = statistics.fmean(series)
            sd = statistics.pstdev(series)
            if sd == 0 or mean == 0:
                continue
            for b, v in zip(timeline, series):
                score = (v - mean) / sd
                if score >= z and v >= 5:
                    out.append(Anomaly(kind, b.start, round(score, 1),
                                       f"Всплеск {name}: {v} за {step}с (среднее {mean:.1f}, z={score:.1f})"))
    # пропуски: аномально большая пауза между соседними записями
    if len(stamped) >= 50:
        deltas = sorted((b[0] - a[0]).total_seconds() for a, b in zip(stamped, stamped[1:]))
        median = deltas[len(deltas) // 2]
        threshold = max(median * 50, 5.0, (t1 - t0).total_seconds() * 0.01)
        for a, b in zip(stamped, stamped[1:]):
            gap = (b[0] - a[0]).total_seconds()
            if gap >= threshold:
                out.append(Anomaly("gap", a[0], round(gap / max(median, 0.001), 1),
                                   f"Тишина {gap:.0f}с (обычно между записями {median:.2f}с) — возможно, сервис не писал логи"))
    # новые ошибки: шаблон, впервые появившийся после середины интервала
    mid = t0 + (t1 - t0) / 2
    for tpl, first in err_first_seen.items():
        if first > mid and (t1 - t0).total_seconds() > 60:
            out.append(Anomaly("new_error", first, 1.0,
                               f"Новый тип ошибки, впервые появился в {first.strftime('%H:%M:%S')}: {tpl[:90]}",
                               sample=err_example.get(tpl)))
    out.sort(key=lambda a: (-a.score if a.kind != "new_error" else 0, a.at or t0))
    return out[:25]
