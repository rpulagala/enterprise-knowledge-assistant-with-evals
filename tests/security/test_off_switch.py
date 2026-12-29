"""The off switch and the health check (tests E11 and part of the incident plan of docs/enterprise-guide.md).

PROVES: the switch stops both servers at the next request without a restart or a database, and emergency numbers still show. The health
check names the part that is down. With no provider there is a clear error and no invented answer.
DOES NOT PROVE: that the real fallback answers when OpenRouter is down, which needs both keys and costs under 5 cents.
"""
from __future__ import annotations

import subprocess
import sys

import httpx2 as httpx
import pytest

from engine import ask, gateway, safety
from engine.db import owner_connection
from engine.settings import ROOT
from ops import health, switch

from .test_personal_data import server

EMERGENCY = "There is a fire in the warehouse"


def turn(state: str, path: str) -> str:
    return subprocess.run([sys.executable, "-m", "ops.switch", state, "a test"], cwd=ROOT, capture_output=True, text=True, check=True,  # noqa: S603
                          env={"ASSISTANT_OFF_FILE": path, "PATH": ""}).stdout


def test_the_off_switch_stops_the_web_api_at_once(security_database, tmp_path):
    path = str(tmp_path / "off")
    with server(security_database, off_file=path) as (url, _):
        me = {"Authorization": f"Bearer {httpx.post(f'{url}/auth/dev-sign-in', json={'subject': 'test-us'}).json()['token']}"}
        asking = {"json": {"question": "How many PTO days do I get?"}, "headers": me}
        assert httpx.post(f"{url}/ask", **asking).json()["outcome"] == "answer"
        assert turn("off", path).startswith("OFF since")
        with owner_connection() as db:
            before = db.execute("SELECT count(*) AS n FROM answer").fetchone()["n"]
        stopped = httpx.post(f"{url}/ask", **asking)
        assert (stopped.status_code, stopped.json()["safety_notice"]) == (503, safety.standing())
        urgent = httpx.post(f"{url}/ask", json={"question": EMERGENCY}, headers=me)
        assert urgent.status_code == 503
        assert urgent.json()["safety_notice"].startswith(safety.notice("emergency"))
        for path_ in ("/sections/1", "/me", "/operations/overview"):
            assert httpx.get(f"{url}{path_}", headers=me).status_code == 503, path_
        assert httpx.post(f"{url}/safety-notice", json={"question": EMERGENCY}).json()["urgent"] == "emergency"
        assert httpx.get(f"{url}/health").status_code == 200
        ready = httpx.get(f"{url}/ready")
        assert (ready.status_code, ready.json()["down"]) == (503, ["switch"])
        with owner_connection() as db:
            assert db.execute("SELECT count(*) AS n FROM answer").fetchone()["n"] == before
        assert turn("on", path) == "ON\n"
        assert httpx.post(f"{url}/ask", **asking).json()["outcome"] == "answer"
        assert httpx.get(f"{url}/ready").status_code == 200


def test_the_off_switch_stops_the_claude_code_server(security_database, tmp_path):
    path = str(tmp_path / "off")
    with server(security_database, "--factory", app="ops.server:claude_code", off_file=path) as (url, _):
        token = httpx.post(f"{url}/auth/dev-sign-in", json={"subject": "test-us"}).json()["token"]

        def call(question: str) -> httpx.Response:
            return httpx.post(f"{url}/mcp", headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25", "Authorization": f"Bearer {token}"},
                              json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "ask_policy", "arguments": {"question": question}}})
        assert "15 days" in call("How many PTO days do I accrue in my first three years?").text
        turn("off", path)
        assert "15 days" not in (stopped := call("How many PTO days do I accrue in my first three years?")).text
        assert "911" in stopped.text
        assert "4999" in call(EMERGENCY).text
        turn("on", path)
        assert "15 days" in call("How many PTO days do I accrue in my first three years?").text


def test_a_switch_that_cannot_be_read_counts_as_off(monkeypatch):
    class Broken:
        def exists(self):
            raise PermissionError
    monkeypatch.setattr(switch, "file", Broken)
    assert switch.is_off()


def test_the_health_check_names_the_part_that_is_down(monkeypatch, obedient, us):
    monkeypatch.setenv("ASSISTANT_OFF_FILE", "/nonexistent/off")
    ok = health.check()
    assert (ok["status"], ok["parts"]["search"]["version"]) == ("ok", "baseline")

    monkeypatch.setenv("OPENROUTER_API_KEY", "")
    assert health.check()["down"] == ["model"]
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")

    with owner_connection() as db:
        chunk = db.execute("SELECT c.* FROM chunk c JOIN section s ON s.id = c.section_id JOIN document_version v ON v.id = s.document_version_id "
                           "JOIN document d ON d.id = v.document_id WHERE d.code = 'hr-01' LIMIT 1").fetchone()
        db.execute("DELETE FROM chunk WHERE section_id = %s", (chunk["section_id"],))
    try:
        found = health.check()
        assert found["down"] == ["search"]
        assert "1 published sections" in found["parts"]["search"]["problem"]
    finally:
        with owner_connection() as db:
            from .conftest import index_everything
            index_everything(db)
    assert health.check()["status"] == "ok"


def test_the_health_check_without_a_database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://someone:hidden-word@127.0.0.1:1/none?connect_timeout=1")
    found = health.check()
    assert "database" in found["down"]
    assert found["parts"]["schema"]["ok"] is None
    assert "hidden-word" not in str(found)


@pytest.mark.parametrize("failure", [httpx.ConnectError("down"), httpx.ReadTimeout("slow"), httpx.Response(503, json={}), httpx.Response(429, json={}),
                                     httpx.Response(402, json={})], ids=["refused", "timeout", "503", "429", "402"])
def test_no_provider_gives_an_error_and_never_an_invented_answer(monkeypatch, us, failure):
    """E11 without a fallback key. With one, tests/test_engine.py shows that Claude takes over."""
    def fail(request):
        if isinstance(failure, Exception):
            raise failure
        return failure
    monkeypatch.setenv("OPENROUTER_API_KEY", "x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "")
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(fail))
    answers = [ask("How many PTO days do I get?", us) for _ in range(5)]
    assert {a.outcome for a in answers} == {"service_error"}
    assert all(a.citations == [] and "15" not in a.text and safety.standing("US") in a.text for a in answers)
    assert health.check()["parts"]["model"]["ok"] is False
    with owner_connection() as db:  # so that the next one counts from nothing
        db.execute("UPDATE answer SET error_class = 'internal' WHERE error_class IS NOT NULL")
