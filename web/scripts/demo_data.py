"""The database of the demo, filled with made-up sample data. No model is called and nothing costs money.

    python web/scripts/demo_data.py prepare    fill a new demo database. One that holds anything is left as it is
    python web/scripts/demo_data.py reset      drop the demo database and make it again

The data is that of the browser tests, web/tests/support/seed.py. Both commands work on the database in DATABASE_URL and refuse
every other than the demo's own. The comment on the database says how far it got, so an interrupted start is noticed.
"""

from __future__ import annotations

import logging
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "web/tests/support")]

import psycopg  # noqa: E402 - the path above must come first
from psycopg import conninfo, sql  # noqa: E402

from engine.settings import database_url  # noqa: E402

NAME = "knowledge_demo"
OWN = re.compile(rf"{NAME}(_[a-z0-9_]+)?")  # a second demo beside it can be started, and only the first can be reset
LOCAL = ("127.0.0.1", "localhost", "::1")
BUILDING, READY = "Fernhollow demo: sample data, not finished", "Fernhollow demo: sample data"


def _address() -> dict:
    try:
        return conninfo.conninfo_to_dict(database_url())
    except psycopg.ProgrammingError:
        sys.exit("DATABASE_URL is not a Postgres address.")


def _local(address: dict) -> bool:
    """The address has to say so itself, because without a host the settings of the shell would decide."""
    return address.get("host") in LOCAL and address.get("hostaddr", "127.0.0.1") in LOCAL


def _connect(address: dict, name: str) -> psycopg.Connection:
    try:
        return psycopg.connect(**(address | {"dbname": name, "connect_timeout": 10}), autocommit=True)
    except psycopg.OperationalError:
        sys.exit(f"The database {name} could not be opened. Check that Postgres runs, and the user and password.")


def _state(server: psycopg.Connection, name: str) -> str | None:
    row = server.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s", (name,)).fetchone()
    return row and row[0]


def _say(server: psycopg.Connection, name: str, state: str) -> None:
    server.execute(sql.SQL("COMMENT ON DATABASE {} IS {}").format(sql.Identifier(name), sql.Literal(state)))


def _new(server: psycopg.Connection, name: str) -> None:
    server.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
    server.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))


def _in_use(address: dict, name: str) -> bool:
    """Whether anybody has asked, evaluated or changed something in it."""
    with _connect(address, name) as db:
        if not db.execute("SELECT to_regclass('audit_event')").fetchone()[0]:
            return False
        return db.execute(
            "SELECT EXISTS (SELECT 1 FROM conversation) OR EXISTS (SELECT 1 FROM eval_run) "
            "OR EXISTS (SELECT 1 FROM audit_event WHERE employee_id IS NOT NULL)"
        ).fetchone()[0]


def _fill(address: dict, name: str) -> None:
    from seed import seed_evaluation, seed_live_use

    from engine.db import close_pools

    print("Making the sample data. This takes up to a minute, and only the first time.", flush=True)
    logging.getLogger("engine.answer").setLevel(logging.CRITICAL)  # one answer in each made-up run fails on purpose
    with _connect(address, "postgres") as server:
        _say(server, name, BUILDING)
    seed_evaluation(database_url())
    seed_live_use()
    close_pools()
    with _connect(address, "postgres") as server:
        _say(server, name, READY)


def prepare() -> None:
    address = _address()
    name = address.get("dbname") or ""
    if not OWN.fullmatch(name) or not _local(address):
        print("This is not the database of the demo, so it gets no sample data.")
        return
    with _connect(address, "postgres") as server:
        state = _state(server, name)
        if state == BUILDING:
            print("The sample data was not finished the last time, so it is made again.")
            _new(server, name)
    if state == READY:
        with _connect(address, name) as db:
            newest = db.execute("SELECT max(received_at) FROM answer WHERE model_served = 'synthetic-traffic'").fetchone()[0]
        if newest and newest < datetime.now(UTC) - timedelta(days=1):
            print(f"The made-up traffic on Monitoring ends on {newest:%B %-d, %Y}. For newer traffic: npm run demo:reset")
    elif state != BUILDING and _in_use(address, name):
        print(
            "This demo database was used before there was sample data, so it is left as it is. To get the data: npm run demo:reset"
        )
    else:
        _fill(address, name)


def reset() -> None:
    address = _address()
    name = address.get("dbname") or ""
    if name != NAME:
        sys.exit(f"Nothing was changed. This drops only {NAME}, and DATABASE_URL names another database.")
    if not _local(address):
        sys.exit("Nothing was changed. The demo database is on this computer, and DATABASE_URL names another one.")
    with _connect(address, "postgres") as server:
        if server.execute("SELECT 1 FROM pg_stat_activity WHERE datname = %s LIMIT 1", (name,)).fetchone():
            sys.exit(f"Nothing was changed. Something uses {name}. Stop the demo with Ctrl+C first.")
        _new(server, name)
    _fill(address, name)
    print(f"{name} is new. Start the demo with: npm run demo")


if __name__ == "__main__":
    commands = {"prepare": prepare, "reset": reset}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]]()
