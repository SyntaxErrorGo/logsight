"""Командный интерфейс LogSight.

    logsight analyze app.log            — отчёт в терминал
    logsight analyze app.log -l error   — только ошибки
    logsight grep app.log "timeout"     — выборка строк с фильтрами
    logsight tail app.log               — live-просмотр (как tail -f, но с разбором)
    logsight tui app.log                — интерактивный терминальный интерфейс
    logsight serve                      — веб-интерфейс на http://127.0.0.1:8765
    logsight desktop                    — то же в нативном окне
    logsight demo                       — сгенерировать демо-логи
"""
from __future__ import annotations

import sys
import time
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console

from . import __version__
from .core.analyzer import analyze as run_analysis
from .core.filters import Filter
from .core.parser import parse_file, parse_lines
from .render import render_console, render_json, render_markdown, LEVEL_STYLE

app = typer.Typer(add_completion=False, no_args_is_help=True, rich_markup_mode="rich",
                  help="LogSight — анализатор логов: терминал, веб, десктоп.")
console = Console()

# Общие опции фильтра (повторяются в analyze / grep / tail)
_LEVEL = typer.Option(None, "--level", "-l", help="Минимальный уровень: debug/info/warn/error")
_GREP = typer.Option(None, "--grep", "-g", help="Regex, который должна содержать строка")
_EXCL = typer.Option(None, "--exclude", "-x", help="Regex, которого строка содержать не должна")
_SINCE = typer.Option(None, "--since", help="Начало: '15m', '2h', '2024-01-15 10:00'")
_UNTIL = typer.Option(None, "--until", help="Конец, тот же формат")
_WHERE = typer.Option(None, "--where", "-w", help="Условие по полю: status=500, path=/api*, duration_ms=>500")
_SOURCE = typer.Option(None, "--source", "-s", help="Только указанный источник (logger/host/program)")


def _count_lines(path: Path) -> int:
    import gzip
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as fh:
        return sum(1 for _ in fh)


def _entries(paths: list[Path], flt: Filter):
    for p in paths:
        if not p.exists():
            console.print(f"[red]Файл не найден:[/] {p}")
            raise typer.Exit(2)
        yield from flt.apply(parse_file(str(p)))


def _version(value: bool):
    if value:
        console.print(f"LogSight {__version__}")
        raise typer.Exit()


@app.callback()
def _main(version: bool = typer.Option(False, "--version", "-V", callback=_version, is_eager=True)):
    pass


@app.command()
def analyze(
    files: list[Path] = typer.Argument(..., help="Файлы логов (.log, .txt, .gz, '-' для stdin)"),
    level: Optional[str] = _LEVEL, grep: Optional[str] = _GREP, exclude: Optional[str] = _EXCL,
    since: Optional[str] = _SINCE, until: Optional[str] = _UNTIL,
    where: Optional[list[str]] = _WHERE, source: Optional[list[str]] = _SOURCE,
    top: int = typer.Option(10, "--top", "-n", help="Размер топов"),
    fmt: str = typer.Option("console", "--format", "-f", help="console | json | markdown"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="Сохранить отчёт в файл"),
    z: float = typer.Option(3.0, "--z", help="Порог z-score для аномалий"),
):
    """Полный отчёт: уровни, таймлайн, топ ошибок, HTTP-метрики, аномалии."""
    flt = Filter.build(level=level, grep=grep, exclude=exclude, since=since, until=until,
                       where=where or [], sources=source or [])
    t0 = time.perf_counter()
    if len(files) == 1 and str(files[0]) == "-":
        entries = list(flt.apply(parse_lines(sys.stdin)))
        total_lines = None
        title = "stdin"
    else:
        entries = list(_entries(files, flt))
        total_lines = sum(_count_lines(p) for p in files)
        title = ", ".join(p.name for p in files)
    rep = run_analysis(entries, top_n=top, total_lines=total_lines, z_threshold=z)
    elapsed = time.perf_counter() - t0
    if fmt == "json":
        text = render_json(rep)
    elif fmt == "markdown":
        text = render_markdown(rep, title)
    else:
        if output:
            rec = Console(file=open(output, "w", encoding="utf-8"), width=120, force_terminal=False)
            render_console(rep, rec, title)
            console.print(f"[green]Отчёт сохранён:[/] {output}")
        else:
            render_console(rep, console, title)
            console.print(f"[dim]обработано за {elapsed:.2f}с[/]")
        return
    if output:
        output.write_text(text, encoding="utf-8")
        console.print(f"[green]Отчёт сохранён:[/] {output}")
    else:
        sys.stdout.write(text)


@app.command()
def grep(
    file: Path = typer.Argument(...), pattern: Optional[str] = typer.Argument(None, help="Regex"),
    level: Optional[str] = _LEVEL, exclude: Optional[str] = _EXCL, since: Optional[str] = _SINCE,
    until: Optional[str] = _UNTIL, where: Optional[list[str]] = _WHERE, source: Optional[list[str]] = _SOURCE,
    limit: int = typer.Option(200, "--limit", "-m", help="Максимум строк (0 = без ограничения)"),
    raw: bool = typer.Option(False, "--raw", help="Печатать строки как есть, без подсветки"),
    count: bool = typer.Option(False, "--count", "-c", help="Только посчитать совпадения"),
):
    """Выборка записей с теми же фильтрами, что у analyze. Подсвечивает уровень и время."""
    flt = Filter.build(level=level, grep=pattern, exclude=exclude, since=since, until=until,
                       where=where or [], sources=source or [])
    n = 0
    for e in _entries([file], flt):
        n += 1
        if count:
            continue
        if raw:
            print(e.raw)
        else:
            ts = e.timestamp.strftime("%m-%d %H:%M:%S") if e.timestamp else "              "
            console.print(f"[dim]{e.line_no:>7}[/] [dim]{ts}[/] [{LEVEL_STYLE.get(e.level or 'UNKNOWN','')}]{(e.level or '-'):<8}[/] "
                          f"[cyan]{(e.source or '')[:18]:<18}[/] {e.message}", highlight=False, markup=True, soft_wrap=True)
        if limit and n >= limit:
            console.print(f"[dim]… остановлено на {limit} строках (--limit 0 снимает ограничение)[/]")
            break
    if count:
        print(n)


@app.command()
def tail(
    file: Path = typer.Argument(...), level: Optional[str] = _LEVEL, grep: Optional[str] = _GREP,
    exclude: Optional[str] = _EXCL, where: Optional[list[str]] = _WHERE,
    lines: int = typer.Option(20, "--lines", "-n", help="Сколько последних строк показать сразу"),
):
    """Следить за файлом в реальном времени (tail -f с разбором и подсветкой)."""
    from .core.tailer import follow
    flt = Filter.build(level=level, grep=grep, exclude=exclude, where=where or [])
    console.print(f"[dim]Слежу за {file} — Ctrl+C для выхода[/]")
    try:
        for e in flt.apply(follow(str(file), initial_lines=lines)):
            ts = e.timestamp.strftime("%H:%M:%S") if e.timestamp else "        "
            console.print(f"[dim]{ts}[/] [{LEVEL_STYLE.get(e.level or 'UNKNOWN','')}]{(e.level or '-'):<8}[/] "
                          f"[cyan]{(e.source or '')[:18]:<18}[/] {e.message}", highlight=False, markup=True)
    except KeyboardInterrupt:
        pass


@app.command()
def tui(file: Path = typer.Argument(...), level: Optional[str] = _LEVEL, grep: Optional[str] = _GREP):
    """Интерактивный терминальный интерфейс (Textual): дашборд, таблица записей, live-режим."""
    from .tui.app import LogSightApp
    LogSightApp(str(file), level=level, grep=grep).run()


@app.command()
def serve(
    files: Optional[list[Path]] = typer.Argument(None, help="Файлы, доступные сразу (можно загрузить и через UI)"),
    host: str = typer.Option("127.0.0.1", "--host"), port: int = typer.Option(8765, "--port", "-p"),
    open_browser: bool = typer.Option(True, "--open/--no-open", help="Открыть браузер"),
):
    """Веб-интерфейс: графики, фильтры, таблица, live-tail."""
    from .web.server import run_server
    run_server([str(f) for f in files or []], host=host, port=port, open_browser=open_browser)


@app.command()
def desktop(files: Optional[list[Path]] = typer.Argument(None), port: int = typer.Option(0, "--port")):
    """Десктоп-приложение: веб-интерфейс в нативном окне (pywebview)."""
    from .desktop import run_desktop
    run_desktop([str(f) for f in files or []], port=port)


@app.command()
def demo(
    out: Path = typer.Option(Path("samples"), "--out", "-o", help="Каталог для демо-логов"),
    lines: int = typer.Option(5000, "--lines", "-n"),
):
    """Сгенерировать демо-логи (app.log, access.log, syslog.log) со встроенными аномалиями."""
    from .core.demo import generate
    out.mkdir(parents=True, exist_ok=True)
    for kind, name in (("app", "app.log"), ("access", "access.log"), ("syslog", "syslog.log")):
        p = out / name
        p.write_text("\n".join(generate(kind, lines)) + "\n", encoding="utf-8")
        console.print(f"[green]✓[/] {p}  ({_count_lines(p):,} строк)")
    console.print(f"\nПопробуйте: [bold]logsight analyze {out / 'app.log'}[/]")


@app.command()
def formats():
    """Показать поддерживаемые форматы логов."""
    from rich.table import Table
    t = Table(title="Поддерживаемые форматы")
    t.add_column("Формат"); t.add_column("Пример")
    t.add_row("json", '{"time":"2024-01-15T10:23:45Z","level":"error","msg":"db down","logger":"app.db"}')
    t.add_row("access (nginx/apache)", '10.0.0.1 - - [15/Jan/2024:10:23:45 +0300] "GET /api HTTP/1.1" 500 123 "-" "curl" 0.812')
    t.add_row("syslog (RFC3164/5424)", "Jan 15 10:23:45 host1 sshd[1234]: Failed password for root from 1.2.3.4")
    t.add_row("logfmt", 'time=2024-01-15T10:23:45Z level=error msg="disk full" dev=sda1')
    t.add_row("generic (python/java/go/...)", "2024-01-15 10:23:45,123 ERROR app.db: connection refused")
    t.add_row("docker / k8s CRI prefix", "2024-01-15T10:23:45.123456789Z stderr F panic: nil pointer")
    t.add_row("многострочные записи", "Traceback / '  at ...' / 'Caused by:' приклеиваются к предыдущей записи")
    console.print(t)


def main():
    app()


if __name__ == "__main__":
    main()
