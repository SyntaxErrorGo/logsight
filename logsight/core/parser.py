"""Распознавание форматов и разбор строк.

Принцип: каждая строка прогоняется через цепочку парсеров (от самых
специфичных к самым общим). Первый, кто уверенно распознал строку, выигрывает.
Строки-продолжения (стектрейсы, отступы) приклеиваются к предыдущей записи.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone, timedelta
from typing import Iterable, Iterator

from .models import LogEntry, normalize_level

# ---------------------------------------------------------------- timestamps
_MONTHS = {m: i for i, m in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}

_TS_PATTERNS = [
    # 2024-01-15T10:23:45.123Z / 2024-01-15 10:23:45,123 +03:00
    re.compile(r"(?P<y>\d{4})-(?P<mo>\d{2})-(?P<d>\d{2})[T ](?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
               r"(?:[.,](?P<f>\d{1,9}))?\s?(?P<tz>Z|[+-]\d{2}:?\d{2})?"),
    # 15/Jan/2024:10:23:45 +0300  (nginx/apache)
    re.compile(r"(?P<d>\d{2})/(?P<mon>[A-Z][a-z]{2})/(?P<y>\d{4}):(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"
               r"\s?(?P<tz>[+-]\d{4})?"),
    # Jan 15 10:23:45  (syslog, без года)
    re.compile(r"(?P<mon>[A-Z][a-z]{2})\s+(?P<d>\d{1,2})\s+(?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"),
    # 15.01.2024 10:23:45
    re.compile(r"(?P<d>\d{2})\.(?P<mo>\d{2})\.(?P<y>\d{4})[ T](?P<h>\d{2}):(?P<mi>\d{2}):(?P<s>\d{2})"),
    # 1705314225 / 1705314225.123 (unix epoch) — только в начале строки или как отдельное поле
    re.compile(r"(?<![\d.])(?P<epoch>1[5-9]\d{8}|2\d{9})(?:\.(?P<ef>\d{1,6}))?(?![\d.])"),
]


def _tz(tzs: str | None):
    if not tzs or tzs == "Z":
        return timezone.utc if tzs else None
    sign = 1 if tzs[0] == "+" else -1
    digits = tzs[1:].replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))


def parse_timestamp(text: str) -> tuple[datetime | None, tuple[int, int] | None]:
    """Находит первую метку времени в строке. Возвращает (datetime, span)."""
    for pat in _TS_PATTERNS:
        m = pat.search(text)
        if not m:
            continue
        g = m.groupdict()
        try:
            if g.get("epoch"):
                frac = int((g.get("ef") or "0").ljust(6, "0"))
                return datetime.fromtimestamp(int(g["epoch"]), tz=timezone.utc).replace(microsecond=frac), m.span()
            year = int(g["y"]) if g.get("y") else datetime.now().year
            month = _MONTHS[g["mon"]] if g.get("mon") else int(g["mo"])
            micro = int((g.get("f") or "0")[:6].ljust(6, "0"))
            dt = datetime(year, month, int(g["d"]), int(g["h"]), int(g["mi"]), int(g["s"]),
                          micro, tzinfo=_tz(g.get("tz")))
            return dt, m.span()
        except (ValueError, KeyError):
            continue
    return None, None


# ------------------------------------------------------------------ parsers
_LEVEL_RE = re.compile(
    r"(?<![A-Za-z])(?P<lvl>TRACE|DEBUG|INFO|NOTICE|WARN(?:ING)?|ERR(?:OR)?|CRIT(?:ICAL)?|FATAL|SEVERE|PANIC|EMERG)"
    r"(?![A-Za-z])", re.IGNORECASE)

# Префиксы контейнерных рантаймов: "2024-01-15T10:23:45.123456789Z stdout F " (CRI) или kubectl "pod/ctr "
_CRI_PREFIX = re.compile(r"^(?P<ts>\d{4}-\d{2}-\d{2}T[\d:.]+Z)\s+(?P<stream>stdout|stderr)\s+[FP]\s+")
_SYSLOG_RE = re.compile(
    r"^(?:<(?P<pri>\d{1,3})>)?(?:\d\s)?(?P<ts>[A-Z][a-z]{2}\s+\d{1,2}\s+\d{2}:\d{2}:\d{2}|\d{4}-\d{2}-\d{2}T[\d:.+\-Z]+)"
    r"\s+(?P<host>[\w.\-]+)\s+(?P<prog>[\w.\-/]+?)(?:\[(?P<pid>\d+)\])?:\s(?P<msg>.*)$")
# RFC5424: <PRI>VERSION TIMESTAMP HOST APP PROCID MSGID [STRUCTURED-DATA] MSG
_SYSLOG5424_RE = re.compile(
    r"^<(?P<pri>\d{1,3})>\d\s+(?P<ts>\S+)\s+(?P<host>\S+)\s+(?P<prog>\S+)\s+(?P<pid>\S+)\s+(?P<msgid>\S+)\s+"
    r"(?P<sd>-|(?:\[[^\]]*\])+)\s*(?P<msg>.*)$")
_ACCESS_RE = re.compile(
    r'^(?P<ip>\S+)\s+\S+\s+(?P<user>\S+)\s+\[(?P<ts>[^\]]+)\]\s+"(?P<method>[A-Z]+)\s+(?P<path>\S+)(?:\s+(?P<proto>[^"]+))?"'
    r'\s+(?P<status>\d{3})\s+(?P<size>\d+|-)(?:\s+"(?P<referer>[^"]*)"\s+"(?P<ua>[^"]*)")?(?:\s+(?P<rt>[\d.]+))?')
_LOGFMT_RE = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|\S+)')
_GENERIC_SRC_RE = re.compile(r"^\[?(?P<src>[A-Za-z_][\w.\-:/]{1,60})\]?\s*[:\-]\s")

# Эвристика уровня по ключевым словам, когда явного уровня в строке нет (syslog, generic).
_INFER_ERROR = re.compile(r"\b(error|fail(?:ed|ure)|exception|panic|fatal|crit(?:ical)?|out of memory|killed|segfault|refused|unreachable|exited.*status=[1-9])\b", re.I)
_INFER_WARN = re.compile(r"\b(warn(?:ing)?|denied|invalid|timeout|timed out|retry(?:ing)?|slow|deprecated|unauthori[sz]ed|too many)\b", re.I)


def infer_level(message: str) -> str | None:
    if _INFER_ERROR.search(message):
        return "ERROR"
    if _INFER_WARN.search(message):
        return "WARN"
    return None


_SYSLOG_SEV = ["FATAL", "CRITICAL", "CRITICAL", "ERROR", "WARN", "NOTICE", "INFO", "DEBUG"]


def _parse_json(line_no: int, raw: str) -> LogEntry | None:
    s = raw.lstrip()
    if not s.startswith("{"):
        return None
    try:
        obj = json.loads(s)
    except json.JSONDecodeError:
        return None
    if not isinstance(obj, dict):
        return None
    msg = None
    for k in ("message", "msg", "text", "event", "log", "error"):
        if k in obj and isinstance(obj[k], str):
            msg = obj.pop(k)
            break
    level = None
    for k in ("level", "lvl", "severity", "levelname", "loglevel", "@l"):
        if k in obj:
            v = obj.pop(k)
            level = normalize_level(str(v)) if not isinstance(v, int) else None
            break
    ts = None
    for k in ("timestamp", "time", "ts", "@timestamp", "t", "asctime", "datetime"):
        if k in obj:
            v = obj.pop(k)
            ts, _ = parse_timestamp(str(v)) if not isinstance(v, (int, float)) else parse_timestamp(str(int(v)))
            break
    src = None
    for k in ("logger", "name", "service", "app", "component", "caller", "host", "container"):
        if k in obj and isinstance(obj[k], str):
            src = obj[k]
            break
    return LogEntry(line_no, raw, msg or json.dumps(obj, ensure_ascii=False), ts, level, src, "json", obj)


def _parse_access(line_no: int, raw: str) -> LogEntry | None:
    m = _ACCESS_RE.match(raw)
    if not m:
        return None
    g = m.groupdict()
    ts, _ = parse_timestamp(g["ts"])
    status = int(g["status"])
    level = "ERROR" if status >= 500 else "WARN" if status >= 400 else "INFO"
    fields = {"ip": g["ip"], "method": g["method"], "path": g["path"], "status": status,
              "size": 0 if g["size"] == "-" else int(g["size"])}
    if g.get("ua"):
        fields["user_agent"] = g["ua"]
    if g.get("referer") and g["referer"] != "-":
        fields["referer"] = g["referer"]
    if g.get("rt"):
        fields["duration_ms"] = float(g["rt"]) * 1000
    if g["user"] != "-":
        fields["user"] = g["user"]
    return LogEntry(line_no, raw, f'{g["method"]} {g["path"]} -> {status}', ts, level, g["ip"], "access", fields)


def _parse_syslog(line_no: int, raw: str) -> LogEntry | None:
    m = _SYSLOG5424_RE.match(raw)
    if m:
        g = m.groupdict()
        ts, _ = parse_timestamp(g["ts"])
        fields = {"host": g["host"], "program": g["prog"]}
        if g["pid"] not in ("-", None):
            fields["pid"] = g["pid"]
        if g["msgid"] != "-":
            fields["msgid"] = g["msgid"]
        if g["sd"] != "-":
            fields["structured_data"] = g["sd"]
        return LogEntry(line_no, raw, g["msg"], ts, _SYSLOG_SEV[int(g["pri"]) % 8], g["prog"], "syslog", fields)
    m = _SYSLOG_RE.match(raw)
    if not m:
        return None
    g = m.groupdict()
    ts, _ = parse_timestamp(g["ts"])
    level = None
    if g["pri"]:
        level = _SYSLOG_SEV[int(g["pri"]) % 8]
    msg = g["msg"]
    lm = _LEVEL_RE.search(msg[:40])
    if lm and not level:
        level = normalize_level(lm.group("lvl"))
    fields = {"host": g["host"], "program": g["prog"]}
    if g["pid"]:
        fields["pid"] = int(g["pid"])
    if not level:
        level = infer_level(msg)
        fields["level_inferred"] = True
    return LogEntry(line_no, raw, msg, ts, level or "INFO", g["prog"], "syslog", fields)


def _parse_logfmt(line_no: int, raw: str) -> LogEntry | None:
    pairs = _LOGFMT_RE.findall(raw)
    if len(pairs) < 2 or sum(len(k) + len(v) + 1 for k, v in pairs) < len(raw.strip()) * 0.6:
        return None
    fields = {k: v[1:-1].replace('\\"', '"') if v.startswith('"') else v for k, v in pairs}
    msg = fields.pop("msg", None) or fields.pop("message", None) or raw.strip()
    level = normalize_level(fields.pop("level", None) or fields.pop("lvl", None))
    ts, _ = parse_timestamp(str(fields.pop("time", None) or fields.pop("ts", None) or fields.pop("t", "")))
    src = fields.get("logger") or fields.get("service") or fields.get("caller")
    return LogEntry(line_no, raw, msg, ts, level, src, "logfmt", fields)


def _parse_generic(line_no: int, raw: str) -> LogEntry:
    """Последний рубеж: вытаскиваем что сможем — время, уровень, источник."""
    text = raw.rstrip("\n")
    ts, span = parse_timestamp(text[:64])
    rest = (text[:span[0]] + text[span[1]:]).strip() if span else text
    level = None
    lm = _LEVEL_RE.search(rest[:48])
    if lm:
        level = normalize_level(lm.group("lvl"))
        rest = (rest[:lm.start()] + rest[lm.end():]).strip(" :[]-|\t")
    src = None
    sm = _GENERIC_SRC_RE.match(rest)
    if sm and " " not in sm.group("src"):
        src = sm.group("src")
        rest = rest[sm.end():].strip()
    fields = {}
    if level is None and (inferred := infer_level(rest)):
        level, fields["level_inferred"] = inferred, True
    return LogEntry(line_no, raw, rest or text, ts, level, src, "generic", fields)


def _strip_cri(raw: str) -> tuple[str, str | None]:
    m = _CRI_PREFIX.match(raw)
    if m:
        return raw[m.end():], m.group("stream")
    return raw, None


def parse_line(line_no: int, raw: str) -> LogEntry:
    body, stream = _strip_cri(raw)
    entry = (_parse_json(line_no, body) or _parse_access(line_no, body)
             or _parse_syslog(line_no, body) or _parse_logfmt(line_no, body) or _parse_generic(line_no, body))
    if stream:
        entry.fields["stream"] = stream
        if stream == "stderr" and entry.level is None:
            entry.level = "ERROR"
        if entry.timestamp is None:
            entry.timestamp, _ = parse_timestamp(raw[:40])
    return entry


_CONTINUATION = re.compile(r"^(\s+at\s|\s+\.\.\.\s\d+ more|Traceback \(most recent|\s{2,}|\t|Caused by:|\s*File \")")
# Завершающая строка python-трейсбека: "ValueError: ..." — продолжение только если мы уже внутри многострочной записи
_EXC_LINE = re.compile(r"^[A-Za-z_][\w.]*(?:Error|Exception|Warning|Interrupt|Exit)\b(?::|$)")


def parse_lines(lines: Iterable[str]) -> Iterator[LogEntry]:
    """Разбирает поток строк, склеивая многострочные записи (стектрейсы и т.п.)."""
    current: LogEntry | None = None
    for i, raw in enumerate(lines, 1):
        raw = raw.rstrip("\r\n")
        if not raw.strip():
            continue
        is_cont = _CONTINUATION.match(raw) or (current is not None and current.fields.get("multiline") and _EXC_LINE.match(raw))
        if current is not None and is_cont and not raw.lstrip().startswith("{"):
            current.raw += "\n" + raw
            current.fields["multiline"] = current.fields.get("multiline", 1) + 1
            if "exception" not in current.fields:
                em = re.search(r"([A-Z][\w.]*(?:Exception|Error)\b)", raw)
                if em:
                    current.fields["exception"] = em.group(1)
            continue
        if current is not None:
            yield current
        current = parse_line(i, raw)
    if current is not None:
        yield current


def parse_file(path: str, encoding: str = "utf-8") -> Iterator[LogEntry]:
    import gzip
    opener = gzip.open if path.endswith(".gz") else open
    with opener(path, "rt", encoding=encoding, errors="replace") as fh:
        yield from parse_lines(fh)
