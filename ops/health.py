"""Which part is down?  python -m ops.health [--api http://127.0.0.1:8000] [--web URL] [--mcp URL]

Prints one JSON object and exits with 1 if a part that answers need is down. It asks no model anything, so it costs nothing.
Whether the models work is read from the last ten answers, if they are not older than 15 minutes.
GET /ready of ops/server.py gives the same, without the URLs.
"""
from __future__ import annotations

import argparse
import json
import socket
import sys
import time
from collections.abc import Callable
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import urlopen

import psycopg

from db.migrate import MIGRATIONS
from engine.db import ask_connection, owner_connection
from engine.settings import env
from ops import switch

RECENT = 15  # minutes
LAST = 10  # answers. A share of all answers in that time would take minutes to notice an outage on a busy day
ENOUGH = 3  # failures among them. One can be chance
MODEL_ERRORS = ("connection", "timeout", "rate_limited", "unavailable", "no_provider",
                "payment", "auth", "forbidden", "not_configured", "bad_request")
State = dict[str, object]


def _database() -> State:
    """The way an employee's question takes, with the rights that it has."""
    with ask_connection() as db:
        db.execute("SELECT 1 FROM employee LIMIT 1")
    return {"ok": True}


def _schema(folder: Path = MIGRATIONS) -> State:
    with owner_connection() as db:
        done = {row["name"] for row in db.execute("SELECT name FROM schema_migration")}
    waiting = sorted({f.name for f in folder.glob("*.sql")} - done)
    return {"ok": not waiting} | ({"problem": f"not applied: {', '.join(waiting)}. Run: python -m db.migrate"} if waiting else {})


def _version_and_index() -> State:
    with owner_connection() as db:
        row = db.execute(
            """SELECT c.label, c.model, b.completed_at IS NOT NULL AS built,
                 (SELECT count(*) FROM section s JOIN document_version v ON v.id = s.document_version_id
                  JOIN document d ON d.id = v.document_id
                  WHERE v.published_at IS NOT NULL AND v.superseded_at IS NULL AND d.deleted_at IS NULL
                    AND NOT EXISTS (SELECT 1 FROM chunk k WHERE k.section_id = s.id AND k.index_build_id = b.id)) AS missing,
                 (SELECT count(*) FROM chunk k WHERE k.index_build_id = b.id) AS chunks
               FROM config_release r JOIN assistant_config c ON c.id = r.assistant_config_id
                 JOIN index_build b ON b.id = c.index_build_id
               WHERE r.retired_at IS NULL""").fetchone()
    if row is None:
        return {"ok": False, "problem": "no version of the assistant is released"}
    ok = bool(row["built"] and row["chunks"] and not row["missing"])
    return {"ok": ok, "version": row["label"], "model": row["model"]} | (
        {} if ok else {"problem": f"{row['missing']} published sections cannot be found by search. Run: python -m engine load"})


def _model() -> State:
    if env("ASSISTANT_STAND_IN") == "1":
        return {"ok": True, "note": "the stand-in is on, no model is used"}
    if not env("OPENROUTER_API_KEY"):
        return {"ok": False, "problem": "OPENROUTER_API_KEY is not set"}
    with owner_connection() as db:
        row = db.execute(
            """SELECT count(*) AS answers, count(*) FILTER (WHERE error_class = ANY (%(kinds)s)) AS failed,
                 mode() WITHIN GROUP (ORDER BY error_class) FILTER (WHERE error_class = ANY (%(kinds)s)) AS usual
               FROM (SELECT error_class FROM answer WHERE completed_at > now() - make_interval(mins => %(minutes)s)
                     ORDER BY id DESC LIMIT %(last)s) latest""",
            {"kinds": list(MODEL_ERRORS), "minutes": RECENT, "last": LAST}).fetchone()
    bad = row["failed"] >= ENOUGH and row["failed"] * 2 >= row["answers"]
    found: State = {"ok": not bad, "answers": row["answers"], "failed": row["failed"], "minutes": RECENT}
    return found | ({"problem": f"most answers fail, usually with: {row['usual']}"} if bad else {})


def _alerts() -> State:
    """For information. An alert says that quality or speed missed its target, and not that a part is down."""
    with owner_connection() as db:
        rows = db.execute("SELECT metric FROM alert WHERE resolved_at IS NULL ORDER BY metric").fetchall()
    return {"ok": True, "open": [row["metric"] for row in rows]}


def _switch() -> State:
    if switch.is_off():
        return {"ok": False, "problem": "switched off on purpose. See: python -m ops.switch status"}
    return {"ok": True}


def _answers(url: str) -> State:
    if urlsplit(url).scheme not in ("http", "https"):
        return {"ok": False, "problem": "not an http address"}
    try:
        with urlopen(url, timeout=3) as reply:  # noqa: S310 - checked above, and the operator gives the address
            return {"ok": reply.status < 500}
    except URLError as error:
        status = getattr(error, "code", None)
        if status and status < 500:
            return {"ok": True}
        return {"ok": False, "problem": f"HTTP {status}" if status else "does not answer"}


def _open(url: str) -> State:
    """The Claude Code server has no page to read without a sign-in, so this only connects."""
    at = urlsplit(url)
    with socket.create_connection((at.hostname or "127.0.0.1", at.port or 80), timeout=3):
        return {"ok": True}


def check(extra: dict[str, Callable[[], State]] | None = None) -> dict[str, object]:
    parts: dict[str, State] = {}
    tests: dict[str, Callable[[], State]] = {
        "switch": _switch, "database": _database, "schema": _schema, "search": _version_and_index, "model": _model,
        "alerts": _alerts, **(extra or {})}
    for name, test in tests.items():
        if name in ("schema", "search", "alerts") and not parts["database"]["ok"]:
            parts[name] = {"ok": None, "problem": "not known, because the database is down"}
            continue
        started = time.perf_counter()
        try:
            parts[name] = test()
        except Exception as error:
            # The message can hold the address of the database with its password.
            asleep = name == "database" and isinstance(error, psycopg.Error)
            hint = ". Run: db/local.sh start, or check DATABASE_URL" if asleep else ""
            parts[name] = {"ok": False, "problem": f"{type(error).__name__}{hint}"}
        parts[name]["ms"] = round((time.perf_counter() - started) * 1000)
    down = [name for name, part in parts.items() if part["ok"] is False]
    return {"status": "down" if down else "ok", "down": down, "parts": parts}


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m ops.health")
    parser.add_argument("--api", help="address of the API")
    parser.add_argument("--web", help="address of the web app")
    parser.add_argument("--mcp", help="address of the Claude Code server")
    arguments = parser.parse_args()
    extra: dict[str, Callable[[], State]] = {}
    if arguments.api:
        extra["api"] = lambda: _answers(f"{arguments.api.rstrip('/')}/health")
    if arguments.web:
        extra["web"] = lambda: _answers(arguments.web)
    if arguments.mcp:
        extra["claude_code"] = lambda: _open(arguments.mcp)
    found = check(extra)
    print(json.dumps(found, indent=2))
    return int(found["status"] != "ok")


if __name__ == "__main__":
    sys.exit(main())
