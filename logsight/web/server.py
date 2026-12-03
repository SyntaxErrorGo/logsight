"""HTTP API + статика веб-интерфейса.

Сервер держит в памяти «сессии» — загруженные файлы (уже разобранные в LogEntry).
Все эндпоинты принимают одинаковые параметры фильтра (level, grep, since, until, where).
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from ..core.analyzer import analyze
from ..core.filters import Filter
from ..core.models import LogEntry
from ..core.parser import parse_file, parse_lines
from ..render import render_markdown

STATIC = Path(__file__).parent / "static"


@dataclass
class Session:
    id: str
    path: str
    name: str
    entries: list[LogEntry] = field(default_factory=list)
    offset: int = 0
    loaded_at: float = field(default_factory=time.time)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def load(self) -> None:
        self.entries = list(parse_file(self.path))
        with open(self.path, "rb") as fh:
            fh.seek(0, 2)
            self.offset = fh.tell()

    def poll_new(self) -> list[LogEntry]:
        """Дочитать хвост файла (для live-tail)."""
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.offset:
            self.offset = 0
        if size == self.offset:
            return []
        with self.lock:
            with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self.offset)
                chunk = fh.read()
                self.offset = fh.tell()
            start = (self.entries[-1].line_no + 1) if self.entries else 1
            new = list(parse_lines(chunk.splitlines()))
            for e in new:
                e.line_no += start - 1
            self.entries.extend(new)
        return new


class Store:
    def __init__(self):
        self.sessions: dict[str, Session] = {}

    def add(self, path: str, name: str | None = None) -> Session:
        for s in self.sessions.values():
            if s.path == path:
                return s
        s = Session(uuid.uuid4().hex[:8], path, name or os.path.basename(path))
        s.load()
        self.sessions[s.id] = s
        return s

    def get(self, sid: str) -> Session:
        if sid not in self.sessions:
            raise HTTPException(404, "сессия не найдена — файл не загружен")
        return self.sessions[sid]


def _filter_from(level, grep, exclude, since, until, where, source) -> Filter:
    try:
        return Filter.build(level=level, grep=grep, exclude=exclude, since=since, until=until,
                            where=[w for w in (where or []) if w], sources=[s for s in (source or []) if s])
    except Exception as exc:
        raise HTTPException(400, f"Неверный фильтр: {exc}")


def create_app(initial_files: list[str] | None = None) -> FastAPI:
    app = FastAPI(title="LogSight", version="0.1.0", docs_url="/api/docs")
    store = Store()
    for f in initial_files or []:
        if os.path.exists(f):
            store.add(f)
    app.state.store = store

    # ---------- статика
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    # ---------- файлы
    @app.get("/api/files")
    def files():
        return [{"id": s.id, "name": s.name, "path": s.path, "entries": len(s.entries), "loaded_at": s.loaded_at}
                for s in store.sessions.values()]

    @app.post("/api/upload")
    async def upload(file: UploadFile):
        tmpdir = Path(tempfile.gettempdir()) / "logsight-uploads"
        tmpdir.mkdir(exist_ok=True)
        dest = tmpdir / f"{uuid.uuid4().hex[:8]}-{os.path.basename(file.filename or 'upload.log')}"
        with open(dest, "wb") as out:
            while chunk := await file.read(1 << 20):
                out.write(chunk)
        s = store.add(str(dest), file.filename)
        return {"id": s.id, "name": s.name, "entries": len(s.entries)}

    @app.post("/api/open")
    def open_path(body: dict):
        path = os.path.expanduser(str(body.get("path", "")))
        if not os.path.isfile(path):
            raise HTTPException(400, f"Файл не найден: {path}")
        s = store.add(path)
        return {"id": s.id, "name": s.name, "entries": len(s.entries)}

    @app.post("/api/demo")
    def demo():
        from ..core.demo import generate
        tmpdir = Path(tempfile.gettempdir()) / "logsight-demo"
        tmpdir.mkdir(exist_ok=True)
        out = []
        for kind, name in (("app", "app.log"), ("access", "access.log"), ("syslog", "syslog.log")):
            p = tmpdir / name
            p.write_text("\n".join(generate(kind, 5000)) + "\n", encoding="utf-8")
            s = store.add(str(p))
            out.append({"id": s.id, "name": s.name, "entries": len(s.entries)})
        return out

    @app.delete("/api/files/{sid}")
    def close(sid: str):
        store.get(sid)
        del store.sessions[sid]
        return {"ok": True}

    # ---------- анализ
    def _params(level: str | None = None, grep: str | None = None, exclude: str | None = None,
                since: str | None = None, until: str | None = None,
                where: list[str] | None = Query(None), source: list[str] | None = Query(None)) -> Filter:
        return _filter_from(level, grep, exclude, since, until, where, source)

    @app.get("/api/report/{sid}")
    def report(sid: str, request: Request, top: int = 10, z: float = 3.0):
        s = store.get(sid)
        flt = _params(**_qp(request))
        rep = analyze(flt.apply(s.entries), top_n=top, total_lines=len(s.entries), z_threshold=z)
        return rep.to_dict()

    @app.get("/api/entries/{sid}")
    def entries(sid: str, request: Request, offset: int = 0, limit: int = 200, order: str = "asc"):
        s = store.get(sid)
        flt = _params(**_qp(request))
        matched = list(flt.apply(s.entries))
        if order == "desc":
            matched.reverse()
        page = matched[offset: offset + limit]
        return {"total": len(matched), "offset": offset, "items": [e.to_dict() | {"raw": e.raw} for e in page]}

    @app.get("/api/context/{sid}/{line_no}")
    def context(sid: str, line_no: int, around: int = 10):
        """Соседние записи вокруг строки — чтобы посмотреть, что было до и после ошибки."""
        s = store.get(sid)
        idx = next((i for i, e in enumerate(s.entries) if e.line_no == line_no), None)
        if idx is None:
            raise HTTPException(404, "запись не найдена")
        return [e.to_dict() | {"raw": e.raw} for e in s.entries[max(0, idx - around): idx + around + 1]]

    @app.get("/api/export/{sid}")
    def export(sid: str, request: Request, fmt: str = "markdown"):
        s = store.get(sid)
        flt = _params(**_qp(request))
        rep = analyze(flt.apply(s.entries), total_lines=len(s.entries))
        if fmt == "json":
            return rep.to_dict()
        return PlainTextResponse(render_markdown(rep, s.name), media_type="text/markdown")

    @app.get("/api/tail/{sid}")
    async def tail(sid: str, request: Request):
        """Server-Sent Events: новые записи файла по мере появления."""
        s = store.get(sid)

        async def gen():
            yield "event: hello\ndata: {}\n\n"
            while not await request.is_disconnected():
                new = await asyncio.to_thread(s.poll_new)
                for e in new:
                    yield f"data: {json.dumps(e.to_dict() | {'raw': e.raw}, ensure_ascii=False)}\n\n"
                await asyncio.sleep(1.0)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    return app


def _qp(request: Request) -> dict[str, Any]:
    q = request.query_params
    return {"level": q.get("level") or None, "grep": q.get("grep") or None, "exclude": q.get("exclude") or None,
            "since": q.get("since") or None, "until": q.get("until") or None,
            "where": q.getlist("where"), "source": q.getlist("source")}


def run_server(files: list[str], host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    import uvicorn
    app = create_app(files)
    url = f"http://{host}:{port}"
    print(f"LogSight web: {url}   (API docs: {url}/api/docs)")
    if open_browser:
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
