"""Фильтрация записей: уровень, регулярка, диапазон времени, поля key=value."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Iterable, Iterator

from .models import LogEntry, LEVEL_RANK, normalize_level

_REL_RE = re.compile(r"^(\d+)([smhdw])$")
_UNITS = {"s": "seconds", "m": "minutes", "h": "hours", "d": "days", "w": "weeks"}


def parse_time_arg(value: str | None) -> datetime | None:
    """'15m', '2h', '2024-01-15', '2024-01-15 10:00' -> datetime (локальный TZ если не указан)."""
    if not value:
        return None
    m = _REL_RE.match(value.strip())
    if m:
        return datetime.now().astimezone() - timedelta(**{_UNITS[m.group(2)]: int(m.group(1))})
    from .parser import parse_timestamp
    dt, _ = parse_timestamp(value)
    if dt is None:
        try:
            dt = datetime.fromisoformat(value)
        except ValueError:
            raise ValueError(f"Не удалось разобрать время: {value!r}")
    return dt


def _cmp_ts(ts: datetime, bound: datetime) -> int:
    """Сравнение с учётом naive/aware."""
    if (ts.tzinfo is None) != (bound.tzinfo is None):
        ts = ts.replace(tzinfo=timezone.utc) if ts.tzinfo is None else ts
        bound = bound.replace(tzinfo=timezone.utc) if bound.tzinfo is None else bound
    return (ts > bound) - (ts < bound)


@dataclass
class Filter:
    min_level: str | None = None            # минимальный уровень (WARN -> WARN, ERROR, ...)
    levels: set[str] = field(default_factory=set)  # точный набор уровней
    pattern: re.Pattern | None = None       # regex по сырой строке
    exclude: re.Pattern | None = None
    since: datetime | None = None
    until: datetime | None = None
    fields: dict[str, str] = field(default_factory=dict)  # key=value (поддержка value* и *value)
    sources: set[str] = field(default_factory=set)

    @classmethod
    def build(cls, *, level: str | None = None, levels: Iterable[str] = (), grep: str | None = None,
              exclude: str | None = None, since: str | None = None, until: str | None = None,
              where: Iterable[str] = (), sources: Iterable[str] = (), ignore_case: bool = True) -> "Filter":
        flags = re.IGNORECASE if ignore_case else 0
        fields = {}
        for w in where:
            if "=" not in w:
                raise ValueError(f"Условие должно быть key=value: {w!r}")
            k, v = w.split("=", 1)
            fields[k.strip()] = v.strip()
        return cls(
            min_level=normalize_level(level) if level else None,
            levels={normalize_level(l) or l.upper() for l in levels},
            pattern=re.compile(grep, flags) if grep else None,
            exclude=re.compile(exclude, flags) if exclude else None,
            since=parse_time_arg(since), until=parse_time_arg(until),
            fields=fields, sources=set(sources),
        )

    def is_empty(self) -> bool:
        return not any([self.min_level, self.levels, self.pattern, self.exclude,
                        self.since, self.until, self.fields, self.sources])

    def matches(self, e: LogEntry) -> bool:
        if self.min_level and e.level_rank < LEVEL_RANK[self.min_level]:
            return False
        if self.levels and (e.level or "") not in self.levels:
            return False
        if self.sources and (e.source or "") not in self.sources:
            return False
        if self.since and (e.timestamp is None or _cmp_ts(e.timestamp, self.since) < 0):
            return False
        if self.until and (e.timestamp is None or _cmp_ts(e.timestamp, self.until) > 0):
            return False
        if self.pattern and not self.pattern.search(e.raw):
            return False
        if self.exclude and self.exclude.search(e.raw):
            return False
        for k, want in self.fields.items():
            have = e.fields.get(k)
            if have is None:
                have = {"level": e.level, "source": e.source, "format": e.format}.get(k)
            if have is None:
                return False
            hs = str(have)
            if want.startswith("*") and want.endswith("*"):
                ok = want[1:-1].lower() in hs.lower()
            elif want.endswith("*"):
                ok = hs.lower().startswith(want[:-1].lower())
            elif want.startswith("*"):
                ok = hs.lower().endswith(want[1:].lower())
            elif want.startswith(">") or want.startswith("<"):
                try:
                    ok = float(hs) > float(want[1:]) if want[0] == ">" else float(hs) < float(want[1:])
                except ValueError:
                    ok = False
            else:
                ok = hs.lower() == want.lower()
            if not ok:
                return False
        return True

    def apply(self, entries: Iterable[LogEntry]) -> Iterator[LogEntry]:
        if self.is_empty():
            yield from entries
        else:
            yield from (e for e in entries if self.matches(e))
