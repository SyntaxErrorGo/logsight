from logsight.core.parser import parse_line, parse_lines, parse_timestamp


def test_generic_python_logging():
    e = parse_line(1, "2024-01-15 10:23:45,123 ERROR app.db: connection refused")
    assert e.format == "generic" and e.level == "ERROR" and e.source == "app.db"
    assert e.message == "connection refused" and e.timestamp.microsecond == 123000


def test_json_line():
    e = parse_line(1, '{"time":"2024-01-15T10:23:45Z","level":"warn","msg":"slow query","ms":812,"logger":"db"}')
    assert e.format == "json" and e.level == "WARN" and e.message == "slow query"
    assert e.fields == {"ms": 812, "logger": "db"} and e.source == "db"


def test_nginx_access():
    e = parse_line(1, '10.0.0.1 - - [15/Jan/2024:10:23:45 +0300] "GET /api/users?x=1 HTTP/1.1" 500 123 "-" "curl/8" 0.812')
    assert e.format == "access" and e.level == "ERROR"
    assert e.fields["status"] == 500 and e.fields["duration_ms"] == 812.0 and e.fields["path"] == "/api/users?x=1"


def test_syslog_with_level_inference():
    e = parse_line(1, "Jan 15 10:23:45 host1 sshd[1234]: Failed password for root from 1.2.3.4")
    assert e.format == "syslog" and e.source == "sshd" and e.fields["pid"] == 1234
    assert e.level == "ERROR" and e.fields["level_inferred"]


def test_syslog_rfc5424_priority():
    e = parse_line(1, "<11>1 2024-01-15T10:23:45Z host app 1 - - something broke")
    assert e.level == "ERROR"  # pri 11 -> severity 3


def test_logfmt():
    e = parse_line(1, 'time=2024-01-15T10:23:45Z level=error msg="disk full" dev=sda1')
    assert e.format == "logfmt" and e.level == "ERROR" and e.message == "disk full" and e.fields["dev"] == "sda1"


def test_cri_prefix():
    e = parse_line(1, "2024-01-15T10:23:45.123456789Z stderr F panic: nil pointer")
    assert e.fields["stream"] == "stderr" and e.level == "FATAL" and e.timestamp is not None


def test_multiline_traceback_joined():
    lines = ["2024-01-15 10:23:45 ERROR app: boom", "Traceback (most recent call last):",
             '  File "x.py", line 1, in <module>', "    raise ValueError('x')", "ValueError: x",
             "2024-01-15 10:23:46 INFO app: next"]
    entries = list(parse_lines(lines))
    assert len(entries) == 2
    assert entries[0].fields["multiline"] == 5 and entries[0].fields["exception"] == "ValueError"


def test_timestamp_formats():
    for s in ["2024-01-15T10:23:45.5+02:00", "15/Jan/2024:10:23:45 +0000", "Jan  5 10:23:45", "15.01.2024 10:23:45", "1705314225"]:
        assert parse_timestamp(s)[0] is not None, s
    assert parse_timestamp("no time here")[0] is None
