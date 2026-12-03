"""Модели данных. Одна запись лога = LogEntry, независимо от исходного формата."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

# Канонические уровни в порядке возрастания серьёзности.
LEVELS = ("TRACE", "DEBUG", "INFO", "NOTICE", "WARN", "ERROR", "CRITICAL", "FATAL")
LEVEL_RANK = {name: i for i, name in enumerate(LEVELS)}

# Синонимы уровней из разных экосистем -> канонический уровень.
LEVEL_ALIASES = {
    "trace": "TRACE", "verbose": "TRACE", "finest": "TRACE",
    "debug": "DEBUG", "dbg": "DEBUG", "fine": "DEBUG", "finer": "DEBUG",
    "info": "INFO", "information": "INFO", "informational": "INFO", "notice": "NOTICE",
    "warn": "WARN", "warning": "WARN",
    "error": "ERROR", "err": "ERROR", "severe": "ERROR",
    "critical": "CRITICAL", "crit": "CRITICAL", "alert": "CRITICAL",
    "fatal": "FATAL", "emerg": "FATAL", "emergency": "FATAL", "panic": "FATAL",
}


def normalize_level(raw: str | None) -> str | None:
    if not raw:
        return None
    return LEVEL_ALIASES.get(raw.strip().lower())


@dataclass(slots=True)
class LogEntry:
    """Одна распознанная строка лога."""
    line_no: int
    raw: str
    message: str
    timestamp: datetime | None = None
    level: str | None = None
    source: str | None = None          # logger / host / программа / контейнер
    format: str = "generic"            # имя парсера, который распознал строку
    fields: dict[str, Any] = field(default_factory=dict)  # структурные поля (JSON, logfmt, HTTP)

    @property
    def level_rank(self) -> int:
        return LEVEL_RANK.get(self.level or "", -1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "line_no": self.line_no,
            "timestamp": self.timestamp.isoformat() if self.timestamp else None,
            "level": self.level,
            "source": self.source,
            "format": self.format,
            "message": self.message,
            "fields": self.fields,
        }
