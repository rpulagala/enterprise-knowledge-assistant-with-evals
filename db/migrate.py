"""Apply the numbered files in db/migrations, in order and once each. Run with: python -m db.migrate"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import psycopg

MIGRATIONS = Path(__file__).parent / "migrations"
LOCK = 7_261_228  # any fixed number, so that two runners never apply the same file together


class MigrationError(RuntimeError):
    pass


def migrate(url: str, folder: Path = MIGRATIONS) -> list[str]:
    """Return the names of the files applied by this call. Each file succeeds or fails as a whole."""
    files = sorted(folder.glob("*.sql"))
    numbers = [match[1] if (match := re.match(r"(\d{4})_\w+\.sql$", f.name)) else None for f in files]
    if None in numbers or len(set(numbers)) != len(numbers):
        raise MigrationError("each migration needs its own number, such as 0003_name.sql")

    applied_now = []
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute("SELECT pg_advisory_lock(%s)", (LOCK,))
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migration ("
            "name text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = dict(connection.execute("SELECT name, checksum FROM schema_migration ORDER BY name").fetchall())
        if missing := set(done) - {f.name for f in files}:
            raise MigrationError(f"applied before, but no longer in the folder: {sorted(missing)}")
        for file in files:
            sql = file.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if file.name in done:
                if done[file.name] != checksum:
                    raise MigrationError(f"{file.name} was edited after it was applied. Add a new migration instead")
                continue
            if done and file.name < max(done):
                raise MigrationError(f"{file.name} comes before a migration that was already applied")
            with connection.transaction():
                connection.execute(sql)
                connection.execute("INSERT INTO schema_migration (name, checksum) VALUES (%s, %s)", (file.name, checksum))
            applied_now.append(file.name)
    return applied_now


if __name__ == "__main__":
    import argparse

    from engine.settings import database_url

    # It has no options, but without this "--help" would migrate the database.
    argparse.ArgumentParser(prog="python -m db.migrate", description=__doc__.split(" Run with")[0]).parse_args()
    names = migrate(database_url())
    print("\n".join(f"applied {name}" for name in names) or "nothing to apply")
