"""Budget alert tests: temp database, a local HTTP server standing in for Slack."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

os.environ["LLMOBS_DB"] = str(Path(tempfile.mkdtemp()) / "test.db")
os.environ["LLMOBS_ALERT_INTERVAL"] = "0"  # no background loop; tests call check_all()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app import budgets, db  # noqa: E402
from app.main import app  # noqa: E402

RECEIVED: list[dict] = []


class Hook(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        RECEIVED.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def hook_url():
    srv = HTTPServer(("127.0.0.1", 0), Hook)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/hook"
    srv.shutdown()


@pytest.fixture
def client():
    with TestClient(app) as c:
        with db.tx() as conn:
            for t in ("spans", "traces", "budgets", "alerts"):
                conn.execute(f"DELETE FROM {t}")
        RECEIVED.clear()
        yield c


def add_spend(c: TestClient, usd: float, project: str = "bot", at: float | None = None) -> None:
    span = {"id": os.urandom(8).hex(), "trace_id": os.urandom(8).hex(), "kind": "llm", "project": project,
            "model": "claude-opus-5-5", "started_at": at or time.time(), "latency_ms": 100, "cost_usd": usd}
    assert c.post("/api/ingest", json={"spans": [span]}).status_code == 200


def test_thresholds_fire_once_per_period(client, hook_url):
    b = client.post("/api/budgets", json={"name": "bot daily", "project": "bot", "limit_usd": 10,
                                          "thresholds": [50, 80, 100], "webhook_url": hook_url}).json()
    assert b["status"]["level"] == "ok" and b["has_webhook"]
    assert b["webhook_url"] == "http://127.0.0.1/…"  # path (where the secret lives) never returned

    add_spend(client, 6)  # 60%
    fired = budgets.check_all()
    assert [f["threshold"] for f in fired] == [50] and fired[0]["delivery"] == "sent"
    assert "reached 50%" in RECEIVED[-1]["text"] and RECEIVED[-1]["llmobs"]["spend_usd"] == pytest.approx(6)

    assert budgets.check_all() == []  # same threshold, same period: silent
    assert len(RECEIVED) == 1

    add_spend(client, 5)  # 110%: jumps past 80 and 100 at once -> one message for 100
    fired = budgets.check_all()
    assert [f["threshold"] for f in fired] == [100]
    assert "over its limit" in RECEIVED[-1]["text"] and len(RECEIVED) == 2

    alerts = client.get("/api/alerts").json()
    assert [a["threshold"] for a in alerts] == [100, 50]
    status = client.get("/api/budgets").json()[0]["status"]
    assert status["level"] == "over" and status["percent_used"] == pytest.approx(110)


def test_project_scope_and_other_periods(client):
    client.post("/api/budgets", json={"name": "bot", "project": "bot", "limit_usd": 10, "thresholds": [100]})
    add_spend(client, 50, project="other")  # different project
    add_spend(client, 50, project="bot", at=time.time() - 2 * 86400)  # earlier day
    assert budgets.check_all() == []

    client.post("/api/budgets", json={"name": "everything", "limit_usd": 10, "thresholds": [100]})
    fired = client.post("/api/budgets/check").json()["fired"]
    # created over the limit -> fired at creation, so the explicit check finds nothing new
    assert fired == []
    assert [a["budget_name"] for a in client.get("/api/alerts").json()] == ["everything"]
    assert client.get("/api/alerts").json()[0]["delivery"] == "no webhook"


def test_failed_webhook_is_recorded(client):
    client.post("/api/budgets", json={"name": "b", "limit_usd": 1, "thresholds": [100],
                                      "webhook_url": "http://127.0.0.1:9/unreachable"})
    add_spend(client, 2)
    budgets.check_all()
    (a,) = client.get("/api/alerts").json()
    assert a["delivery"] == "failed" and a["delivery_error"]


def test_monthly_period_bounds():
    start, end = budgets.period_bounds("monthly", 1796929000)  # 2026-12-10
    assert time.gmtime(start)[:3] == (2026, 12, 1) and time.gmtime(end)[:3] == (2027, 1, 1)
    start, end = budgets.period_bounds("daily", 1796929000)
    assert end - start == 86400 and start <= 1796929000 < end


def test_validation_patch_and_delete(client, hook_url):
    assert client.post("/api/budgets", json={"name": "x", "limit_usd": 0}).status_code == 422
    assert client.post("/api/budgets", json={"name": "x", "limit_usd": 5, "webhook_url": "ftp://x"}).status_code == 422
    b = client.post("/api/budgets", json={"name": "x", "limit_usd": 5, "webhook_url": hook_url}).json()
    assert b["has_webhook"]

    p = client.patch(f"/api/budgets/{b['id']}", json={"limit_usd": 20, "enabled": False}).json()
    assert p["limit_usd"] == 20 and p["enabled"] is False and p["has_webhook"]  # webhook kept
    p = client.patch(f"/api/budgets/{b['id']}", json={"webhook_url": ""}).json()
    assert p["has_webhook"] is False

    assert client.post(f"/api/budgets/{b['id']}/test").status_code == 400  # no webhook now
    assert client.delete(f"/api/budgets/{b['id']}").json() == {"ok": True}
    assert client.get("/api/budgets").json() == []


def test_test_webhook(client, hook_url):
    b = client.post("/api/budgets", json={"name": "t", "limit_usd": 5, "webhook_url": hook_url}).json()
    assert client.post(f"/api/budgets/{b['id']}/test").json() == {"ok": True}
    assert RECEIVED[-1]["text"].startswith("🧪 Test alert") and RECEIVED[-1]["llmobs"]["test"] is True
