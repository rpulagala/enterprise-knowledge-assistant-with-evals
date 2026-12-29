"""TEST DATA ONLY. Creates and drops the database of one Playwright run.

    python web/tests/support/database.py create NAME    copy the seeded template, building it first if it is out of date
    python web/tests/support/database.py drop NAME
    python web/tests/support/database.py clean          drop every template

Building the template takes about a minute, and a copy a second. Several runs can do this at once: a lock on the server lets one
build while the others wait. NAME must start with kb_e2e_, so that no other database can be dropped by mistake.
"""

from __future__ import annotations

import hashlib
import os
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(HERE)]

import psycopg  # noqa: E402 - the path above must come first

from engine.settings import LOCAL_DATABASE  # noqa: E402

SERVER = os.environ.get("E2E_POSTGRES_URL", LOCAL_DATABASE)
PREFIX, TEMPLATE = "kb_e2e_", "kb_e2etpl_"
LOCK = 7_261_240
SOURCES = [
    "db/migrations",
    "corpus",
    "config/models.toml",
    "evals/dataset",
    "evals/runner",
    "evals/judges",
    "engine/configs",
    "engine/corpus.py",
    "engine/answer.py",
    "web/tests/support/seed.py",
    "web/tests/support/scripted.py",
]
KEEP = 3
_connect = psycopg.connect


def _patient_connect(*args: object, **options: object) -> psycopg.Connection:
    """Several test runs at once can use up the local ports of this machine for up to 30 seconds. Wait instead of failing."""
    for _ in range(45):
        try:
            return _connect(*args, **options)
        except psycopg.OperationalError as error:
            if "assign requested address" not in str(error):
                raise
            time.sleep(1)
    return _connect(*args, **options)


psycopg.connect = _patient_connect


def url(name: str) -> str:
    return urlunsplit(urlsplit(SERVER)._replace(path=f"/{name}"))


def _version() -> str:
    digest = hashlib.sha256()
    for source in SOURCES:
        path = ROOT / source
        for file in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if file.is_file() and "__pycache__" not in file.parts:
                digest.update(str(file.relative_to(ROOT)).encode() + file.read_bytes())
    return digest.hexdigest()[:12]


def _templates(server: psycopg.Connection) -> list[str]:
    rows = server.execute("SELECT datname FROM pg_database WHERE starts_with(datname, %s) ORDER BY oid DESC", (TEMPLATE,))
    return [row[0] for row in rows]


def create(name: str) -> str:
    from seed import seed_evaluation, seed_leak, seed_live_use

    from engine.db import close_pools

    template = TEMPLATE + _version()
    with psycopg.connect(url("postgres"), autocommit=True) as server:
        server.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
        if template not in _templates(server):
            print("building the seeded template, about a minute", file=sys.stderr, flush=True)
            work = f"{TEMPLATE}work"
            server.execute(f'DROP DATABASE IF EXISTS "{work}" WITH (FORCE)')
            server.execute(f'CREATE DATABASE "{work}"')
            seed_evaluation(url(work))
            seed_leak()
            close_pools()
            server.execute(f'ALTER DATABASE "{work}" RENAME TO "{template}"')
            for old in _templates(server)[KEEP:]:
                server.execute(f'DROP DATABASE IF EXISTS "{old}" WITH (FORCE)')
        server.execute(f'CREATE DATABASE "{name}" TEMPLATE "{template}"')
    os.environ["DATABASE_URL"] = url(name)
    seed_live_use()
    close_pools()
    return url(name)


def drop(name: str) -> None:
    with psycopg.connect(url("postgres"), autocommit=True) as server:
        server.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


if __name__ == "__main__":
    command, name = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ""
    if command == "clean":
        with psycopg.connect(url("postgres"), autocommit=True) as connection:
            for found in _templates(connection):
                connection.execute(f'DROP DATABASE "{found}" WITH (FORCE)')
    elif not name.startswith(PREFIX) or not name.replace("_", "").isalnum():
        sys.exit(f"the name must start with {PREFIX}")
    elif command == "create":
        print(create(name))
    elif command == "drop":
        drop(name)
    else:
        sys.exit(__doc__)
