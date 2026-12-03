from logsight.core.analyzer import analyze, templatize
from logsight.core.demo import generate
from logsight.core.filters import Filter
from logsight.core.parser import parse_lines


def test_templatize():
    assert templatize("user 42 not found") == templatize("user 17 not found") == "user <n> not found"
    assert templatize("req 3fa85f64-5717-4562-b3fc-2c963f66afa6 from 10.0.0.1:8080 took 12ms") == "req <uuid> from <ip> took <measure>"


def test_demo_app_report_detects_scenarios():
    rep = analyze(parse_lines(generate("app", 5000)))
    assert rep.filtered_entries > 4000 and rep.error_count > 300
    kinds = {a.kind for a in rep.anomalies}
    assert "error_burst" in kinds and "new_error" in kinds and "gap" in kinds
    assert rep.top_errors[0][1] > 50 and rep.http["latency_ms"]["count"] > 0


def test_access_report_http_section():
    rep = analyze(parse_lines(generate("access", 3000)))
    h = rep.http
    assert h["requests"] == rep.filtered_entries and 500 in h["status"]
    assert h["top_ips"][0][0] == "203.0.113.7"
    assert h["latency_ms"]["p99"] >= h["latency_ms"]["p50"]


def test_filters():
    entries = list(parse_lines(generate("app", 2000)))
    f = Filter.build(level="error", grep="timeout")
    out = list(f.apply(entries))
    assert out and all(e.level_rank >= 5 and "timeout" in e.raw.lower() for e in out)
    f2 = Filter.build(where=["logger=app.db"], since="2024-01-15 10:30", until="2024-01-15 10:40")
    out2 = list(f2.apply(entries))
    assert out2 and all(e.fields.get("logger") == "app.db" for e in out2)
    assert all(30 <= e.timestamp.minute <= 40 for e in out2)
    assert list(Filter.build(where=["duration_ms=>800"]).apply(entries))


def test_empty_input():
    rep = analyze([])
    assert rep.filtered_entries == 0 and rep.timeline == [] and rep.anomalies == []
