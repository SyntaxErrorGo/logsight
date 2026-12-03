"""Рендер отчёта в терминал (rich), markdown и JSON."""
from __future__ import annotations

import json
from datetime import datetime

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text
from rich import box

from .core.analyzer import Report

LEVEL_STYLE = {"TRACE": "dim", "DEBUG": "cyan", "INFO": "green", "NOTICE": "blue", "WARN": "yellow",
               "ERROR": "red", "CRITICAL": "bold red", "FATAL": "bold white on red", "UNKNOWN": "dim"}


def _fmt_dt(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S") if dt else "—"


def _fmt_dur(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    s = int(seconds)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    parts = [f"{d}д" if d else "", f"{h}ч" if h else "", f"{m}м" if m else "", f"{s}с"]
    return " ".join(p for p in parts if p)


def _sparkline(values: list[int], width: int = 60) -> str:
    bars = "▁▂▃▄▅▆▇█"
    if not values:
        return ""
    if len(values) > width:  # сжимаем до ширины
        step = len(values) / width
        values = [sum(values[int(i * step):int((i + 1) * step) or int(i * step) + 1]) for i in range(width)]
    mx = max(values) or 1
    return "".join(bars[min(7, int(v / mx * 7.999))] if v else " " for v in values)


def render_console(rep: Report, console: Console, title: str = "LogSight") -> None:
    # --- сводка
    t = Table.grid(padding=(0, 2))
    t.add_column(style="bold"); t.add_column()
    t.add_row("Строк в файле", f"{rep.total_lines:,}")
    t.add_row("Записей (после фильтра)", f"{rep.filtered_entries:,}" + (f"  [dim]многострочных: {rep.multiline_entries}[/]" if rep.multiline_entries else ""))
    t.add_row("Период", f"{_fmt_dt(rep.time_start)} → {_fmt_dt(rep.time_end)}  [dim]({_fmt_dur(rep.duration.total_seconds() if rep.duration else None)})[/]")
    if rep.rate_per_min:
        t.add_row("Интенсивность", f"{rep.rate_per_min:,.1f} записей/мин")
    t.add_row("Форматы", ", ".join(f"{k}: {v}" for k, v in rep.formats.items()))
    if rep.without_timestamp:
        t.add_row("Без метки времени", f"{rep.without_timestamp:,}")
    console.print(Panel(t, title=f"[bold]{title}[/] — сводка", border_style="blue"))

    # --- уровни
    lt = Table(box=box.SIMPLE, show_edge=False)
    lt.add_column("Уровень"); lt.add_column("Кол-во", justify="right"); lt.add_column("Доля", justify="right"); lt.add_column("")
    total = max(1, rep.filtered_entries)
    for lvl, n in rep.levels.items():
        share = n / total
        lt.add_row(Text(lvl, style=LEVEL_STYLE.get(lvl, "")), f"{n:,}", f"{share:6.1%}",
                   Text("█" * int(share * 40), style=LEVEL_STYLE.get(lvl, "")))
    console.print(Panel(lt, title="Уровни", border_style="blue"))

    # --- таймлайн
    if rep.timeline:
        totals = [b.total for b in rep.timeline]
        errs = [sum(v for k, v in b.by_level.items() if k in ("ERROR", "CRITICAL", "FATAL")) for b in rep.timeline]
        g = Group(Text(f"все:    ", style="bold") + Text(_sparkline(totals), style="green"),
                  Text(f"ошибки: ", style="bold") + Text(_sparkline(errs), style="red"),
                  Text(f"шаг {rep.bucket_seconds}с, {len(rep.timeline)} корзин, макс {max(totals)} записей/корзину", style="dim"))
        console.print(Panel(g, title="Таймлайн", border_style="blue"))

    # --- аномалии
    if rep.anomalies:
        at = Table(box=box.SIMPLE, show_edge=False)
        at.add_column("Тип"); at.add_column("Когда"); at.add_column("Описание")
        icons = {"spike": "📈", "error_burst": "🔥", "new_error": "🆕", "gap": "🔇"}
        for a in rep.anomalies:
            at.add_row(f"{icons.get(a.kind,'')} {a.kind}", a.at.strftime("%H:%M:%S") if a.at else "—", a.description)
        console.print(Panel(at, title=f"[bold red]Аномалии ({len(rep.anomalies)})[/]", border_style="red"))

    # --- топ ошибок
    if rep.top_errors:
        et = Table(box=box.SIMPLE, show_edge=False)
        et.add_column("#", justify="right"); et.add_column("Шаблон ошибки"); et.add_column("Пример", style="dim", max_width=60)
        for tpl, n, ex in rep.top_errors:
            et.add_row(f"{n:,}", tpl, ex.splitlines()[0][:120])
        console.print(Panel(et, title="Топ ошибок (по шаблону)", border_style="red"))
    if rep.exceptions:
        console.print(Panel(Text("\n".join(f"{n:>6}  {name}" for name, n in rep.exceptions)), title="Исключения", border_style="red"))

    # --- топ сообщений / источников
    mt = Table(box=box.SIMPLE, show_edge=False)
    mt.add_column("#", justify="right"); mt.add_column("Шаблон сообщения")
    for tpl, n, _ in rep.top_messages:
        mt.add_row(f"{n:,}", tpl)
    console.print(Panel(mt, title="Топ сообщений", border_style="blue"))
    if rep.top_sources:
        st = Table(box=box.SIMPLE, show_edge=False)
        st.add_column("#", justify="right"); st.add_column("Источник")
        for s, n in rep.top_sources:
            st.add_row(f"{n:,}", s)
        console.print(Panel(st, title="Топ источников", border_style="blue"))

    # --- HTTP
    if rep.http:
        h = rep.http
        rows = []
        if "requests" in h:
            rows.append(("Запросов", f"{h['requests']:,}   ошибок 5xx: {h['error_rate']}%   трафик: {h['bytes_total']/1e6:.1f} MB"))
            rows.append(("Статусы", "  ".join(f"[{'red' if s>=500 else 'yellow' if s>=400 else 'green'}]{s}[/]: {n}" for s, n in h["status"].items())))
            rows.append(("Методы", "  ".join(f"{m}: {n}" for m, n in h["methods"].items())))
            rows.append(("Топ путей", "\n".join(f"{n:>6}  {p}" for p, n in h["top_paths"])))
            rows.append(("Топ IP", "\n".join(f"{n:>6}  {ip}" for ip, n in h["top_ips"])))
            if h.get("slowest"):
                rows.append(("Самые медленные", "\n".join(f"{ms:>8.0f} ms  {p}" for ms, p in h["slowest"][:5])))
        if "latency_ms" in h:
            l = h["latency_ms"]
            rows.append(("Латентность", f"p50 {l['p50']:.0f} ms   p90 {l['p90']:.0f} ms   p99 {l['p99']:.0f} ms   max {l['max']:.0f} ms   (n={l['count']})"))
        ht = Table.grid(padding=(0, 2)); ht.add_column(style="bold"); ht.add_column()
        for k, v in rows:
            ht.add_row(k, v)
        console.print(Panel(ht, title="HTTP", border_style="magenta"))


def render_markdown(rep: Report, title: str = "LogSight") -> str:
    L = [f"# {title} — отчёт", "", f"- Строк: **{rep.total_lines:,}**, записей: **{rep.filtered_entries:,}**",
         f"- Период: {_fmt_dt(rep.time_start)} → {_fmt_dt(rep.time_end)} ({_fmt_dur(rep.duration.total_seconds() if rep.duration else None)})",
         f"- Форматы: {', '.join(f'{k}: {v}' for k, v in rep.formats.items())}", "", "## Уровни", "",
         "| Уровень | Кол-во | Доля |", "|---|---:|---:|"]
    L += [f"| {k} | {v:,} | {v / max(1, rep.filtered_entries):.1%} |" for k, v in rep.levels.items()]
    if rep.anomalies:
        L += ["", "## Аномалии", ""] + [f"- **{a.kind}** {a.at.strftime('%H:%M:%S') if a.at else ''} — {a.description}" for a in rep.anomalies]
    if rep.top_errors:
        L += ["", "## Топ ошибок", "", "| # | Шаблон |", "|---:|---|"] + [f"| {n} | `{t}` |" for t, n, _ in rep.top_errors]
    L += ["", "## Топ сообщений", "", "| # | Шаблон |", "|---:|---|"] + [f"| {n} | `{t}` |" for t, n, _ in rep.top_messages]
    if rep.top_sources:
        L += ["", "## Топ источников", ""] + [f"- {s}: {n}" for s, n in rep.top_sources]
    if rep.http:
        h = rep.http
        L += ["", "## HTTP", ""]
        if "requests" in h:
            L += [f"- Запросов: {h['requests']:,}, 5xx: {h['error_rate']}%",
                  "- Статусы: " + ", ".join(f"{s}: {n}" for s, n in h["status"].items()),
                  "- Топ путей: " + ", ".join(f"{p} ({n})" for p, n in h["top_paths"][:5])]
        if "latency_ms" in h:
            l = h["latency_ms"]
            L += [f"- Латентность: p50 {l['p50']:.0f} / p90 {l['p90']:.0f} / p99 {l['p99']:.0f} ms"]
    return "\n".join(L) + "\n"


def render_json(rep: Report) -> str:
    return json.dumps(rep.to_dict(), ensure_ascii=False, indent=2, default=str)
