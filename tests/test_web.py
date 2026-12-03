import warnings
warnings.filterwarnings("ignore")
from fastapi.testclient import TestClient
from logsight.core.demo import generate
from logsight.web.server import create_app


def _client(tmp_path):
    p = tmp_path / "app.log"
    p.write_text("\n".join(generate("app", 1500)) + "\n")
    return TestClient(create_app([str(p)])), p


def test_report_entries_export(tmp_path):
    c, _ = _client(tmp_path)
    sid = c.get("/api/files").json()[0]["id"]
    rep = c.get(f"/api/report/{sid}?level=error").json()
    assert rep["filtered_entries"] == rep["error_count"] > 0
    page = c.get(f"/api/entries/{sid}?limit=5&order=desc").json()
    assert len(page["items"]) == 5 and page["items"][0]["line_no"] > page["items"][1]["line_no"]
    assert c.get(f"/api/export/{sid}?fmt=markdown").text.startswith("# app.log")
    assert c.get(f"/api/report/{sid}?grep=(").status_code == 400
    assert c.get("/api/report/nope").status_code == 404


def test_upload_and_open(tmp_path):
    c, p = _client(tmp_path)
    with open(p, "rb") as f:
        r = c.post("/api/upload", files={"file": ("x.log", f)}).json()
    assert r["entries"] > 0
    assert c.post("/api/open", json={"path": "/definitely/missing"}).status_code == 400
    assert c.get("/").status_code == 200 and "LogSight" in c.get("/").text
