"""Every way to start the assistant has the off switch, the clean log and room for many people.

PROVES: on real processes, that "python -m mcp_server" and the whole demo (npm run demo and npm run dev) obey the switch at the next request,
and that no question, address of a document or token reaches a log, also not that of the web app. The health check answers while every worker
thread is busy. DOES NOT PROVE: npm run demo:real, which waits for a person to type yes. It starts the same three commands.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import httpx2 as httpx
import psycopg
import pytest

from engine import db as database
from engine import safety
from engine.db import owner_connection
from engine.settings import ROOT, worker_threads

from .test_off_switch import EMERGENCY, turn
from .test_personal_data import server

WEB = ROOT / "web"
QUESTION = "How many PTO days do I accrue in my first three years, asks zebra-in-a-question?"


def free_ports(count: int) -> list[int]:
    sockets = [socket.create_server(("127.0.0.1", 0)) for _ in range(count)]
    ports = [s.getsockname()[1] for s in sockets]
    for s in sockets:
        s.close()
    return ports


@contextmanager
def process(command: list[str], ready: list[str], log: Path, cwd: Path = ROOT, seconds: int = 150, **env: str):
    with log.open("w") as out:
        running = subprocess.Popen(  # noqa: S603 - our own commands
            command, cwd=cwd, stdout=out, stderr=subprocess.STDOUT, start_new_session=True, stdin=subprocess.DEVNULL,
            env={**os.environ, "ASSISTANT_ENV": "development", "ASSISTANT_DEV_SIGN_IN": "1", "ASSISTANT_STAND_IN": "1", "ASSISTANT_ALERT_CHECK": "0", **env})
        try:
            for url in ready:
                end = time.time() + seconds
                while True:
                    try:
                        httpx.get(url, timeout=60)
                        break
                    except httpx.HTTPError:
                        assert running.poll() is None and time.time() < end, log.read_text()[-3000:]
                        time.sleep(0.2)
            yield running
        finally:
            running.send_signal(signal.SIGTERM)
            running.wait(30)


def sign_in(url: str) -> str:
    return httpx.post(f"{url}/auth/dev-sign-in", json={"subject": "test-us"}, timeout=30).json()["token"]


def ask_claude_code(url: str, token: str, question: str) -> str:
    return httpx.post(f"{url}/mcp", timeout=60, headers={"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-11-25", "Authorization": f"Bearer {token}"},
                      json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "ask_policy", "arguments": {"question": question}}}).text


def assert_clean(log: str, *tokens: str) -> None:
    for typed in ("zebra", "hr-01", "warehouse", *tokens):
        assert typed not in log, typed


def test_the_claude_code_server_starts_with_the_switch_and_the_clean_log(security_database, tmp_path):
    [port], off, log = free_ports(1), str(tmp_path / "off"), tmp_path / "log"
    url = f"http://127.0.0.1:{port}"
    with process([sys.executable, "-m", "mcp_server", "--port", str(port)], [url], log, DATABASE_URL=security_database, ASSISTANT_OFF_FILE=off):
        token = sign_in(url)
        assert "15 days" in ask_claude_code(url, token, QUESTION)
        httpx.get(f"{url}/sections/hr-01%231?q=zebra", headers={"Authorization": f"Bearer {token}"})
        turn("off", off)
        assert "15 days" not in (stopped := ask_claude_code(url, token, QUESTION))
        assert "911" in stopped
        assert "4999" in ask_claude_code(url, token, EMERGENCY)
        turn("on", off)
        assert "15 days" in ask_claude_code(url, token, QUESTION)
    assert_clean(log.read_text(), token)
    rows = [json.loads(line) for line in log.read_text().splitlines()]  # every line
    assert ("POST", "/mcp") in {(row.get("method"), row.get("route")) for row in rows}


def test_the_scripts_start_the_guarded_servers():
    """Also where the test below is skipped, because the web packages are not installed there."""
    start = (WEB / "scripts/start.mjs").read_text(encoding="utf-8")
    assert "ops.server:api" in start
    assert "ops/logging.json" in start
    assert "api.main:app" not in start
    browser_tests = (WEB / "tests/support/serve.py").read_text(encoding="utf-8")
    assert "from ops.server import api" in browser_tests
    assert "ops/logging.json" in browser_tests


@pytest.fixture
def demo_database():
    """Its name begins with knowledge_demo, so npm run demo fills it, and it is never the one of the real demo."""
    server_url, name = os.environ["DATABASE_URL"].rsplit("/", 1)[0], f"knowledge_demo_test_{os.getpid()}"
    yield f"{server_url}/{name}"
    with psycopg.connect(f"{server_url}/postgres", autocommit=True) as db:
        db.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.mark.skipif(not (WEB / "node_modules/.bin/next").exists() or not (ROOT / ".venv/bin/python").exists(), reason="needs npm ci in web/ and .venv")
@pytest.mark.parametrize("options", [[], ["--reload"]], ids=["demo", "dev"])
def test_everything_that_npm_starts_obeys_the_switch_and_logs_nothing_typed(demo_database, tmp_path, options):
    (web, api, claude), off, log = free_ports(3), str(tmp_path / "off"), tmp_path / "log"
    web, api, claude = (f"http://127.0.0.1:{port}" for port in (web, api, claude))
    ports = {"PORT": web, "API_PORT": api, "MCP_PORT": claude}
    with process(["node", "scripts/start.mjs", *options], [f"{api}/health", f"{claude}/", f"{web}/overview"], log, cwd=WEB, DATABASE_URL=demo_database, ASSISTANT_OFF_FILE=off,
                 **{name: url.rsplit(":", 1)[1] for name, url in ports.items()}):
        token, other = sign_in(api), sign_in(claude)
        browser = {"Cookie": f"fernhollow_session={token}", "Origin": web, "X-Requested-With": "fernhollow"}

        def ask(question: str) -> httpx.Response:
            return httpx.post(f"{web}/api/ask", json={"question": question}, headers=browser, timeout=60)
        assert ask(QUESTION).json()["outcome"] == "answer"
        assert httpx.get(f"{web}/api/sections/hr-01%231?q=zebra", headers=browser, timeout=60).status_code == 200
        assert httpx.get(f"{web}/operations/documents?code=hr-01&q=zebra", headers=browser, timeout=60).status_code == 200
        assert httpx.get(f"{api}/sections/hr-01%231?q=zebra", headers={"Authorization": f"Bearer {token}"}).status_code == 200
        assert httpx.get(f"{api}/ready").status_code == 200
        assert "15 days" in ask_claude_code(claude, other, QUESTION)
        turn("off", off)
        assert (ask(QUESTION).status_code, ask(QUESTION).json()["safety_notice"]) == (503, safety.standing())
        assert ask(EMERGENCY).json()["safety_notice"].startswith(safety.notice("emergency"))
        assert "15 days" not in ask_claude_code(claude, other, QUESTION)
        assert "4999" in ask_claude_code(claude, other, EMERGENCY)
        turn("on", off)
        assert ask(QUESTION).json()["outcome"] == "answer"
    assert_clean(log.read_text(), token, other)


def test_the_start_says_that_the_assistant_is_switched_off():
    """The switch is a file, so it outlives a restart, and somebody would look for the fault elsewhere."""
    assert re.search(r"ops\.switch.*status", (WEB / "scripts/start.mjs").read_text(encoding="utf-8"))


# Room for many people ----------------------------------------------------------------------------------------------

def test_the_health_check_answers_while_every_thread_is_busy(security_database, monkeypatch):
    monkeypatch.setenv("ASSISTANT_THREADS", "4")
    with server(security_database) as (url, _):
        me = {"Authorization": f"Bearer {sign_in(url)}"}
        with owner_connection() as db:
            db.execute("LOCK TABLE employee IN ACCESS EXCLUSIVE MODE")  # so every request that needs a person waits two seconds
            waiting = [threading.Thread(target=lambda: httpx.get(f"{url}/me", headers=me, timeout=60)) for _ in range(60)]
            for thread in waiting:
                thread.start()
            time.sleep(1)
            started = time.perf_counter()
            assert httpx.get(f"{url}/health", timeout=30).status_code == 200
            took = time.perf_counter() - started
            db.rollback()
        for thread in waiting:
            thread.join(60)
    assert took < 0.5


@pytest.mark.parametrize(("value", "threads"), [("", 200), ("64", 64)])
def test_one_setting_gives_both_servers_their_threads(security_database, monkeypatch, value, threads):
    import anyio.to_thread

    from ops import server as guarded
    monkeypatch.setenv("ASSISTANT_THREADS", value)
    monkeypatch.setenv("ASSISTANT_ALERT_CHECK", "0")

    async def threads_of(app) -> int:
        found, messages, stop = [], [{"type": "lifespan.startup"}], asyncio.Event()

        async def receive() -> dict:
            if messages:
                return messages.pop()
            await stop.wait()
            return {"type": "lifespan.shutdown"}

        async def send(message: dict) -> None:
            assert message["type"] in ("lifespan.startup.complete", "lifespan.shutdown.complete"), message
            found.append(anyio.to_thread.current_default_thread_limiter().total_tokens)
            stop.set()
        await app({"type": "lifespan", "asgi": {"version": "3.0"}, "state": {}}, receive, send)
        return found[0]
    assert asyncio.run(threads_of(guarded.api)) == threads
    assert asyncio.run(threads_of(guarded.claude_code())) == threads


@pytest.mark.parametrize("value", ["0", "-1", "many", "501", "1.5"])
def test_a_wrong_number_of_threads_is_refused(monkeypatch, value):
    monkeypatch.setenv("ASSISTANT_THREADS", value)
    with pytest.raises(ValueError, match="ASSISTANT_THREADS"):
        worker_threads()


@pytest.mark.parametrize("command", [
    ["mcp_server", "--port"],
    ["uvicorn", "ops.server:claude_code", "--factory", "--log-config", "ops/logging.json", "--port"],
    ["uvicorn", "ops.server:api", "--log-config", "ops/logging.json", "--port"],
], ids=["claude code", "claude code with uvicorn", "api"])
def test_no_server_starts_with_a_wrong_number_of_threads(security_database, command):
    """The Claude Code server went on, and an urgent question got a bare 500. The log of the API left out the reason."""
    done = subprocess.run([sys.executable, "-m", *command, str(free_ports(1)[0])], cwd=ROOT, capture_output=True, text=True, timeout=60, check=False,  # noqa: S603
                          env={**os.environ, "ASSISTANT_THREADS": "many", "ASSISTANT_ALERT_CHECK": "0", "DATABASE_URL": security_database})
    assert done.returncode != 0
    assert "does not start: ASSISTANT_THREADS has to be a whole number from 1 to 500" in done.stdout + done.stderr


def test_two_servers_can_never_ask_postgres_for_more_connections_than_it_has(security_database, monkeypatch):
    with owner_connection() as db:
        most = int(db.execute("SHOW max_connections").fetchone()["max_connections"]) - int(db.execute("SHOW superuser_reserved_connections").fetchone()["superuser_reserved_connections"])
    for threads in (1, 40, 200, 500):
        monkeypatch.setenv("ASSISTANT_THREADS", str(threads))
        ask, owner = database.pool_sizes()
        assert 2 * (ask + owner) < most, threads
        assert ask >= 10
    monkeypatch.setenv("ASSISTANT_THREADS", "200")
    assert database.pool_sizes()[0] >= 200 / 8  # a request holds one for a few milliseconds, and never while the model writes
