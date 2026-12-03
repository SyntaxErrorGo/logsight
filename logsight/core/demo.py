"""Генератор реалистичных демо-логов: приложение (generic+JSON), nginx access, syslog.
Встроены сценарии: всплеск 5xx, новая ошибка в конце, тишина (падение сервиса)."""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

_PATHS = ["/api/users", "/api/orders", "/api/cart", "/login", "/static/app.js", "/health", "/api/search", "/checkout"]
_UAS = ["Mozilla/5.0 (X11; Linux x86_64) Chrome/120", "curl/8.4.0", "python-requests/2.31", "Mozilla/5.0 (iPhone) Safari/17"]
_LOGGERS = ["app.api", "app.db", "app.auth", "app.cache", "app.worker"]
_INFO = ["request completed in {ms}ms", "user {uid} logged in", "cache hit for key order:{uid}",
         "job {uid} finished", "fetched {n} rows from orders", "session {uuid} refreshed"]
_WARN = ["slow query ({ms}ms): SELECT * FROM orders WHERE user_id={uid}", "retrying connection to redis (attempt {n})",
         "rate limit near threshold for ip {ip}", "deprecated endpoint /v1/users called by {ip}"]
_ERR = ["connection refused to db-primary:5432", "timeout after {ms}ms calling payment-gateway",
        "user {uid} not found", "failed to parse payload: unexpected token at position {n}"]


def _fill(t: str, rnd: random.Random) -> str:
    return t.format(ms=rnd.randint(2, 900), uid=rnd.randint(1, 5000), n=rnd.randint(1, 400),
                    ip=f"10.{rnd.randint(0,255)}.{rnd.randint(0,255)}.{rnd.randint(1,254)}",
                    uuid=f"{rnd.getrandbits(32):08x}-{rnd.getrandbits(16):04x}-4{rnd.getrandbits(12):03x}-a{rnd.getrandbits(12):03x}-{rnd.getrandbits(48):012x}")


def generate(kind: str = "app", lines: int = 5000, seed: int = 42, start: datetime | None = None) -> list[str]:
    rnd = random.Random(seed)
    start = start or datetime(2024, 1, 15, 10, 0, 0)
    span = timedelta(minutes=60)
    out: list[str] = []
    for i in range(lines):
        frac = i / lines
        ts = start + span * frac + timedelta(milliseconds=rnd.randint(0, 999))
        # сценарии: всплеск ошибок 60-66%, тишина 80-84%
        burst = 0.60 <= frac < 0.66
        if 0.80 <= frac < 0.84:
            continue
        if kind == "access":
            status = rnd.choices([200, 201, 301, 404, 500, 502], [70, 5, 3, 12, 2, 1])[0]
            if burst:
                status = rnd.choice([500, 502, 503, 200])
            path = rnd.choice(_PATHS)
            rt = rnd.uniform(0.002, 0.3) if status < 500 else rnd.uniform(1, 5)
            if path == "/api/search" and rnd.random() < 0.3:
                rt += rnd.uniform(0.5, 3)
            ip = f"{rnd.choice([10, 172, 192, 203])}.{rnd.randint(0,255)}.{rnd.randint(0,255)}.{rnd.randint(1,254)}"
            if rnd.random() < 0.15:
                ip = "203.0.113.7"  # «подозрительный» частый клиент
            out.append(f'{ip} - - [{ts.strftime("%d/%b/%Y:%H:%M:%S")} +0000] "{rnd.choice(["GET","GET","GET","POST","PUT"])} '
                       f'{path}{"?q=" + str(rnd.randint(1,99)) if path == "/api/search" else ""} HTTP/1.1" {status} '
                       f'{rnd.randint(100, 50000)} "-" "{rnd.choice(_UAS)}" {rt:.3f}')
        elif kind == "syslog":
            prog, pid = rnd.choice([("sshd", 1234), ("kernel", None), ("systemd", 1), ("cron", 2201), ("nginx", 3456)])
            msgs = {"sshd": ["Accepted publickey for deploy from 10.0.0.{n}", "Failed password for root from 203.0.113.{n} port {n} ssh2",
                             "Invalid user admin from 203.0.113.{n}"],
                    "kernel": ["[{n}.{n}] eth0: link up", "Out of memory: Killed process {n} (python3)", "TCP: too many orphaned sockets"],
                    "systemd": ["Started Session {n} of user deploy.", "app.service: Main process exited, code=exited, status=1/FAILURE"],
                    "cron": ["(root) CMD (/usr/bin/backup.sh)"], "nginx": ["worker process {n} exited on signal 9"]}
            msg = _fill(rnd.choice(msgs[prog]), rnd)
            if burst and prog == "sshd":
                msg = _fill("Failed password for root from 203.0.113.{n} port {n} ssh2", rnd)
            out.append(f'{ts.strftime("%b %d %H:%M:%S")} web-01 {prog}{"[" + str(pid) + "]" if pid else ""}: {msg}')
        else:  # app
            r = rnd.random()
            if burst:
                lvl = "ERROR" if r < 0.7 else "WARN"
            else:
                lvl = "INFO" if r < 0.85 else "WARN" if r < 0.95 else "ERROR" if r < 0.995 else "DEBUG"
            pool = {"INFO": _INFO, "WARN": _WARN, "ERROR": _ERR, "DEBUG": _INFO}[lvl]
            msg = _fill(rnd.choice(pool), rnd)
            if frac > 0.9 and lvl == "ERROR" and rnd.random() < 0.5:
                msg = _fill("certificate expired for payment-gateway.internal (serial {n})", rnd)
            logger = rnd.choice(_LOGGERS)
            if rnd.random() < 0.3:
                out.append(json.dumps({"time": ts.isoformat() + "Z", "level": lvl.lower(), "logger": logger,
                                       "msg": msg, "request_id": f"{rnd.getrandbits(32):08x}", "duration_ms": rnd.randint(1, 900)}))
            else:
                out.append(f'{ts.strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]} {lvl:<5} {logger}: {msg}')
                if lvl == "ERROR" and rnd.random() < 0.3:
                    out.append("Traceback (most recent call last):")
                    out.append('  File "/srv/app/api.py", line 88, in handle')
                    out.append("    result = db.query(sql)")
                    out.append(f"{rnd.choice(['psycopg2.OperationalError', 'TimeoutError', 'ValueError'])}: {msg}")
    return out
