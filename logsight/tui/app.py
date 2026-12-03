"""Интерактивный терминальный интерфейс (Textual).

Вкладки: Дашборд (сводка/уровни/таймлайн/аномалии), Записи (таблица с фильтром и
деталями), Ошибки (топ шаблонов). Клавиша F включает live-режим — файл дочитывается
каждую секунду, таблица и статистика обновляются.
"""
from __future__ import annotations

import os
from datetime import datetime

from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (DataTable, Footer, Header, Input, Label, Select, Static, TabbedContent, TabPane)

from ..core.analyzer import analyze, Report
from ..core.filters import Filter
from ..core.models import LogEntry, LEVELS
from ..core.parser import parse_file, parse_lines
from ..render import LEVEL_STYLE, _sparkline, _fmt_dt, _fmt_dur

MAX_ROWS = 5000


class Dashboard(VerticalScroll):
    def update_report(self, rep: Report, path: str) -> None:
        self.query_one("#summary", Static).update(self._summary(rep, path))
        self.query_one("#levels", Static).update(self._levels(rep))
        self.query_one("#timeline", Static).update(self._timeline(rep))
        self.query_one("#anomalies", Static).update(self._anomalies(rep))
        self.query_one("#http", Static).update(self._http(rep))

    def compose(self) -> ComposeResult:
        for i in ("summary", "levels", "timeline", "anomalies", "http"):
            yield Static(id=i, classes="card")

    @staticmethod
    def _summary(rep: Report, path: str) -> Text:
        t = Text()
        t.append(f"{os.path.basename(path)}\n", style="bold")
        t.append(f"Записей: {rep.filtered_entries:,}   Ошибок: ", style="")
        t.append(f"{rep.error_count:,}", style="red bold")
        t.append(f"   Период: {_fmt_dt(rep.time_start)} → {_fmt_dt(rep.time_end)} "
                 f"({_fmt_dur(rep.duration.total_seconds() if rep.duration else None)})\n")
        if rep.rate_per_min:
            t.append(f"Интенсивность: {rep.rate_per_min:,.1f}/мин   ")
        t.append("Форматы: " + ", ".join(f"{k}: {v}" for k, v in rep.formats.items()), style="dim")
        return t

    @staticmethod
    def _levels(rep: Report) -> Text:
        t = Text("Уровни\n", style="bold underline")
        total = max(1, rep.filtered_entries)
        for lvl, n in rep.levels.items():
            t.append(f"{lvl:<9}", style=LEVEL_STYLE.get(lvl, ""))
            t.append(f"{n:>8,} {n / total:6.1%}  ")
            t.append("█" * int(n / total * 50) + "\n", style=LEVEL_STYLE.get(lvl, ""))
        return t

    @staticmethod
    def _timeline(rep: Report) -> Text:
        t = Text("Таймлайн\n", style="bold underline")
        if not rep.timeline:
            return t.append("нет меток времени", style="dim")
        totals = [b.total for b in rep.timeline]
        errs = [sum(v for k, v in b.by_level.items() if k in ("ERROR", "CRITICAL", "FATAL")) for b in rep.timeline]
        t.append("все:    ").append(_sparkline(totals, 90) + "\n", style="green")
        t.append("ошибки: ").append(_sparkline(errs, 90) + "\n", style="red")
        t.append(f"шаг {rep.bucket_seconds}с · {len(rep.timeline)} корзин · пик {max(totals)}", style="dim")
        return t

    @staticmethod
    def _anomalies(rep: Report) -> Text:
        t = Text(f"Аномалии ({len(rep.anomalies)})\n", style="bold underline red")
        icons = {"spike": "📈", "error_burst": "🔥", "new_error": "🆕", "gap": "🔇"}
        for a in rep.anomalies[:12]:
            t.append(f"{icons.get(a.kind, '')} {a.at.strftime('%H:%M:%S') if a.at else '—'}  ", style="bold")
            t.append(a.description + "\n")
        if not rep.anomalies:
            t.append("не обнаружено", style="dim")
        return t

    @staticmethod
    def _http(rep: Report) -> Text:
        t = Text()
        if not rep.http:
            return t
        h = rep.http
        t.append("HTTP\n", style="bold underline magenta")
        if "requests" in h:
            t.append(f"Запросов {h['requests']:,}  5xx {h['error_rate']}%  ")
            t.append("  ".join(f"{s}:{n}" for s, n in h["status"].items()) + "\n")
            t.append("Топ путей: " + ", ".join(f"{p} ({n})" for p, n in h["top_paths"][:5]) + "\n")
            t.append("Топ IP: " + ", ".join(f"{p} ({n})" for p, n in h["top_ips"][:5]) + "\n")
        if "latency_ms" in h:
            l = h["latency_ms"]
            t.append(f"Латентность p50 {l['p50']:.0f}  p90 {l['p90']:.0f}  p99 {l['p99']:.0f}  max {l['max']:.0f} ms")
        return t


class LogSightApp(App):
    TITLE = "LogSight"
    CSS = """
    .card { border: round $primary-darken-2; padding: 0 1; margin: 0 0 1 0; }
    #filters { height: 3; }
    #filters Input { width: 1fr; }
    #filters Select { width: 18; }
    #detail { height: 10; border: round $secondary; padding: 0 1; overflow-y: auto; }
    #status { height: 1; background: $panel; color: $text-muted; padding: 0 1; }
    DataTable { height: 1fr; }
    """
    BINDINGS = [
        Binding("q", "quit", "Выход"),
        Binding("slash", "focus_filter", "/ фильтр"),
        Binding("f", "toggle_follow", "F live"),
        Binding("r", "reload", "R перечитать"),
        Binding("e", "errors_only", "E ошибки"),
        Binding("1", "tab('dash')", "1 дашборд"), Binding("2", "tab('entries')", "2 записи"),
        Binding("3", "tab('errors')", "3 топ ошибок"),
    ]

    def __init__(self, path: str, level: str | None = None, grep: str | None = None):
        super().__init__()
        self.path = path
        self.entries: list[LogEntry] = []
        self.report: Report | None = None
        self.follow = False
        self._offset = 0
        self._level = level or ""
        self._grep = grep or ""

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with TabbedContent(initial="dash"):
            with TabPane("Дашборд", id="dash"):
                yield Dashboard(id="dashboard")
            with TabPane("Записи", id="entries"):
                with Vertical():
                    with Horizontal(id="filters"):
                        yield Input(placeholder="regex-фильтр по строке (Enter)", id="grep", value=self._grep)
                        yield Select([(l, l) for l in LEVELS], prompt="уровень ≥", id="level", allow_blank=True)
                    yield DataTable(id="table", cursor_type="row", zebra_stripes=True)
                    yield Static("выберите запись — здесь появится сырой текст", id="detail")
            with TabPane("Ошибки", id="errors"):
                yield DataTable(id="errtable", cursor_type="row", zebra_stripes=True)
        yield Static(id="status")
        yield Footer()

    def on_mount(self) -> None:
        tbl = self.query_one("#table", DataTable)
        tbl.add_columns("№", "время", "уровень", "источник", "сообщение")
        if self._level:
            self.query_one("#level", Select).value = self._level.upper()
        et = self.query_one("#errtable", DataTable)
        et.add_columns("кол-во", "шаблон", "пример")
        self.load_file()

    # ---------------------------------------------------------------- data
    @work(thread=True, exclusive=True)
    def load_file(self) -> None:
        entries = list(parse_file(self.path))
        with open(self.path, "rb") as fh:
            fh.seek(0, 2)
            self._offset = fh.tell()
        self.call_from_thread(self._set_entries, entries)

    def _set_entries(self, entries: list[LogEntry]) -> None:
        self.entries = entries
        self.refresh_views()

    def _filter(self) -> Filter:
        sel = self.query_one("#level", Select)
        return Filter.build(level=None if sel.is_blank() else str(sel.value),
                            grep=self.query_one("#grep", Input).value or None)

    def refresh_views(self) -> None:
        try:
            flt = self._filter()
        except Exception as exc:  # неправильный regex
            self.query_one("#status", Static).update(f"[red]ошибка фильтра: {exc}")
            return
        shown = list(flt.apply(self.entries))
        self.report = analyze(shown, total_lines=len(self.entries))
        self.query_one("#dashboard", Dashboard).update_report(self.report, self.path)
        tbl = self.query_one("#table", DataTable)
        tbl.clear()
        for e in shown[-MAX_ROWS:]:
            tbl.add_row(str(e.line_no), e.timestamp.strftime("%H:%M:%S") if e.timestamp else "",
                        Text(e.level or "-", style=LEVEL_STYLE.get(e.level or "UNKNOWN", "")),
                        (e.source or "")[:20], e.message[:160].replace("\n", " "), key=str(e.line_no))
        if shown:
            tbl.move_cursor(row=len(shown[-MAX_ROWS:]) - 1)
        et = self.query_one("#errtable", DataTable)
        et.clear()
        for tpl, n, ex in self.report.top_errors:
            et.add_row(str(n), tpl, ex.splitlines()[0][:100])
        self.query_one("#status", Static).update(
            f"{self.path}  ·  показано {len(shown):,} из {len(self.entries):,}  ·  ошибок {self.report.error_count:,}"
            f"  ·  {'● LIVE' if self.follow else 'статично (F — live)'}  ·  {datetime.now():%H:%M:%S}")

    # ---------------------------------------------------------------- events
    def on_input_submitted(self, _: Input.Submitted) -> None:
        self.refresh_views()

    def on_select_changed(self, _: Select.Changed) -> None:
        self.refresh_views()

    def on_data_table_row_highlighted(self, ev: DataTable.RowHighlighted) -> None:
        if ev.data_table.id != "table" or ev.row_key is None:
            return
        ln = int(str(ev.row_key.value))
        e = next((x for x in self.entries if x.line_no == ln), None)
        if e:
            extra = "  ".join(f"{k}={v}" for k, v in e.fields.items() if k != "multiline")
            self.query_one("#detail", Static).update(Text(f"[{e.format}] {extra}\n", style="dim") + Text(e.raw))

    def action_focus_filter(self) -> None:
        self.query_one(TabbedContent).active = "entries"
        self.query_one("#grep", Input).focus()

    def action_tab(self, name: str) -> None:
        self.query_one(TabbedContent).active = name

    def action_reload(self) -> None:
        self.load_file()

    def action_errors_only(self) -> None:
        sel = self.query_one("#level", Select)
        if not sel.is_blank() and sel.value == "ERROR":
            sel.clear()
        else:
            sel.value = "ERROR"

    def action_toggle_follow(self) -> None:
        self.follow = not self.follow
        if self.follow:
            self.set_interval(1.0, self._poll, name="follow")
        else:
            for t in self._timers:
                if t.name == "follow":
                    t.stop()
        self.refresh_views()

    def _poll(self) -> None:
        if not self.follow:
            return
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return
        if size < self._offset:          # ротация
            self._offset = 0
        if size == self._offset:
            return
        with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
            fh.seek(self._offset)
            chunk = fh.read()
            self._offset = fh.tell()
        start = (self.entries[-1].line_no + 1) if self.entries else 1
        new = list(parse_lines(chunk.splitlines()))
        for e in new:
            e.line_no += start - 1
        if new:
            self.entries.extend(new)
            self.refresh_views()
