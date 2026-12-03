"""Слежение за файлом (tail -f) с поддержкой ротации (truncate / replace)."""
from __future__ import annotations

import os
import time
from collections import deque
from typing import Iterator

from .models import LogEntry
from .parser import parse_lines


def follow(path: str, initial_lines: int = 20, poll: float = 0.3) -> Iterator[LogEntry]:
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        tail = deque(fh, maxlen=initial_lines)
        yield from parse_lines(tail)
        pos = fh.tell()
        inode = os.fstat(fh.fileno()).st_ino
        buf: list[str] = []
        while True:
            line = fh.readline()
            if line:
                if line.endswith("\n"):
                    buf.append(line)
                    # продолжения (стектрейс) ждём до следующей "полной" строки
                    if len(buf) >= 2 and not (line.startswith((" ", "\t"))):
                        yield from parse_lines(buf[:-1]); buf = [line]
                    elif not line.startswith((" ", "\t", "Traceback")):
                        yield from parse_lines(buf); buf = []
                continue
            if buf:
                yield from parse_lines(buf); buf = []
            time.sleep(poll)
            try:
                st = os.stat(path)
            except FileNotFoundError:
                continue
            if st.st_ino != inode or st.st_size < fh.tell():   # ротация
                fh.close()
                fh = open(path, "r", encoding="utf-8", errors="replace")
                inode = st.st_ino
