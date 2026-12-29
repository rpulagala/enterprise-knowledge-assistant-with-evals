"""Tests run against a real Postgres, in a database that is made fresh for each session.

The model is replaced at the HTTP boundary, so the real client code runs. A scripted reply shows what the engine does
with a reply. It says nothing about how good any model is.
"""
from __future__ import annotations

import json
import os
from urllib.parse import urlsplit, urlunsplit

import psycopg
import pytest

from engine.settings import database_url, env


def _test_url() -> str:
    """The database of this run, always with a name that ends in _test. Another TEST_DATABASE_URL is another database."""
    parts = urlsplit(os.environ.get("TEST_DATABASE_URL") or database_url())
    name = parts.path.strip("/")
    return urlunsplit(parts._replace(path=f"/{name if name.endswith('_test') else name + '_test'}"))


# Real keys are remembered for the live tests and hidden from all others.
LIVE_KEYS = {}
for _name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY"):
    LIVE_KEYS[_name] = env(_name)
    os.environ[_name] = ""
for _name in ("ASSISTANT_ENV", "ASSISTANT_DEV_SIGN_IN", "ASSISTANT_STAND_IN"):
    os.environ[_name] = ""
TEST_URL = _test_url()
os.environ["DATABASE_URL"] = TEST_URL

import httpx2 as httpx  # noqa: E402 - the settings above must come first

from db.migrate import migrate  # noqa: E402
from engine import gateway, get_config, get_employee, load_corpus  # noqa: E402
from engine.db import close_pools, owner_connection  # noqa: E402
from engine.standin import openrouter_stream  # noqa: E402


def pytest_addoption(parser):
    group = parser.getgroup("knowledge assistant", (
        "knowledge assistant. The tests delete and make their own database, named after DATABASE_URL with _test at the end. Two runs at "
        "the same time need two of them, on the same server if you like: TEST_DATABASE_URL=postgresql://postgres@127.0.0.1:54329/agent2 pytest "
        "uses agent2_test and migrates it. The database role knowledge_ask belongs to the whole server and is shared without harm"))
    group.addoption("--live", action="store_true", help=(
        "also call real models, which costs money: about 45 cents for all of them, of which the tests of the real judge take 42. "
        'Add -k "live and not judge_passes and not near_misses" for the 3 cents that check the connections'))


def pytest_collection_modifyitems(config, items):
    """A key in .env is not permission to spend money, so real calls need --live as well."""
    for item in items:
        if (marker := item.get_closest_marker("live")) and not config.getoption("--live"):
            item.add_marker(pytest.mark.skip(reason="calls a real model. Run with --live to allow it"))
        elif marker and not LIVE_KEYS[marker.args[0]]:
            item.add_marker(pytest.mark.skip(reason=f"{marker.args[0]} is not set, so no real model was called"))


@pytest.fixture(scope="session", autouse=True)
def database():
    parts = urlsplit(TEST_URL)
    name = parts.path.strip("/")
    assert name.endswith("_test"), "the tests delete their database, so its name must end in _test"
    try:
        server = psycopg.connect(urlunsplit(parts._replace(path="/postgres")), autocommit=True)
    except psycopg.OperationalError as error:
        pytest.exit(f"Postgres is not running. Start it with: db/local.sh start\n{error}", returncode=3)
    with server:
        server.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        server.execute(f'CREATE DATABASE "{name}"')
        migrate(TEST_URL)
        load_corpus()
        yield
        close_pools()


@pytest.fixture
def owner():
    """A connection with full rights. What a test changes is undone at its end."""
    with owner_connection() as db:
        yield db
        db.rollback()


@pytest.fixture
def change():
    """Run SQL that the engine must be able to see, and undo it at the end of the test."""
    undo = []

    def run(sql: str, *values, undo_sql: str) -> None:
        with owner_connection() as db:
            db.execute(sql, values)
        undo.append(undo_sql)

    yield run
    with owner_connection() as db:
        for sql in reversed(undo):
            db.execute(sql)


@pytest.fixture(scope="session")
def people(database):
    return {
        name: get_employee(f"test-{name}")
        for name in ("us", "india", "warehouse", "unspecified", "hr-partner", "reviewer", "project-team")
    }


@pytest.fixture(scope="session")
def config(database):
    return get_config()


def reply(outcome="answer", answer="Scripted text.", citations=(), urgent="none") -> dict:
    return {
        "outcome": outcome, "answer": answer, "urgent": urgent,
        "citations": [{"section": section, "quote": quote} for section, quote in citations],
    }


USAGE = {
    "prompt_tokens": 1200, "completion_tokens": 250, "cost": 0.0123,
    "prompt_tokens_details": {"cached_tokens": 100}, "completion_tokens_details": {"reasoning_tokens": 40},
}


class FakeModel:
    """Plays the servers of OpenRouter and Anthropic, and keeps every request it receives."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.reply = reply(outcome="abstain_not_found", answer="Not in the sections.")
        self.finish = "stop"
        self.openrouter = None  # set to a function, a response or an exception to replace the normal reply
        self.claude_stop = "end_turn"

    def __call__(self, request: httpx.Request) -> httpx.Response:
        request.read()
        self.requests.append(request)
        if request.url.host == "api.anthropic.com":
            return self._claude(request)
        assert str(request.url) == gateway.OPENROUTER_URL
        if isinstance(self.openrouter, Exception):
            raise self.openrouter
        if self.openrouter is not None:
            return self.openrouter(request) if callable(self.openrouter) else self.openrouter
        return openrouter_stream(self.reply, model=self.bodies[-1]["model"], provider="FakeProvider", finish=self.finish, usage=USAGE)

    def _claude(self, request: httpx.Request) -> httpx.Response:
        text = json.dumps(self.reply)
        events = [
            {"type": "message_start", "message": {
                "id": "msg_test", "type": "message", "role": "assistant", "model": json.loads(request.content)["model"],
                "content": [], "stop_reason": None, "stop_sequence": None,
                "usage": {"input_tokens": 1000, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": text}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": self.claude_stop, "stop_sequence": None},
             "usage": {"output_tokens": 200}},
            {"type": "message_stop"},
        ]
        body = "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]

    @property
    def everything_sent(self) -> str:
        return "\n".join(request.content.decode() for request in self.requests)


@pytest.fixture
def model(monkeypatch):
    fake = FakeModel()
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(fake))
    return fake
