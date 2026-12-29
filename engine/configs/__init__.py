"""Assistant versions. Each .toml file here describes one, and sync_configs() stores it.

A stored version never changes. If a file or config/models.toml changes, the next sync stores a new version beside the
old one, named "baseline.2", "baseline.3" and so on.
"""
from __future__ import annotations

import hashlib
import json
import tomllib
from pathlib import Path

from psycopg.types.json import Jsonb

from engine.db import Connection, ask_connection
from engine.gateway import supports_effort
from engine.settings import model_settings
from engine.types import AssistantConfig, NotFound, Release

FOLDER = Path(__file__).parent
SELECT = """
  SELECT c.*, b.embedding_model, r.released_at, r.retired_at
  FROM assistant_config c JOIN index_build b ON b.id = c.index_build_id
  LEFT JOIN LATERAL (
    SELECT released_at, retired_at FROM config_release WHERE assistant_config_id = c.id
    ORDER BY retired_at IS NULL DESC, id DESC LIMIT 1
  ) r ON true
"""
SEARCH_KEYS = {"mode", "candidates", "send", "rrf_k"}


class NoRelease(NotFound):
    """No version is live, usually because nothing has been loaded yet."""


def prompt_hash(prompt: str) -> str:
    return hashlib.sha256(prompt.encode()).hexdigest()


def get_config(label: str | None = None) -> AssistantConfig:
    """One version by its label, or the version that is live now."""
    with ask_connection() as db:
        if label is None:
            row = db.execute(f"{SELECT} WHERE r.released_at IS NOT NULL AND r.retired_at IS NULL").fetchone()
        else:
            row = db.execute(f"{SELECT} WHERE c.label = %s", (label,)).fetchone()
    if row is None and label is None:
        raise NoRelease("no assistant version is released. Run: python -m engine load")
    if row is None:
        raise NotFound(f"no assistant config {label!r}. Run: python -m engine load")
    return AssistantConfig(**row)


def release_history(label: str | None = None) -> list[Release]:
    """Every period in which a version was live, oldest first, of one version or of all."""
    with ask_connection() as db:
        rows = db.execute(
            """SELECT r.id, r.assistant_config_id AS config_id, c.label AS config_label, r.released_at, r.retired_at
               FROM config_release r JOIN assistant_config c ON c.id = r.assistant_config_id
               WHERE %(label)s::text IS NULL OR c.label = %(label)s ORDER BY r.released_at, r.id""",
            {"label": label},
        ).fetchall()
    return [Release(**row) for row in rows]


def release_config(db: Connection, config_id: int) -> bool:
    """Make this version the live one and retire the other. False if it was live already. Needs owner_connection().

    The next load releases the version that engine/configs marks as released, so change the mark there as well.
    """
    current = db.execute("SELECT assistant_config_id FROM config_release WHERE retired_at IS NULL FOR UPDATE").fetchone()
    if current and current["assistant_config_id"] == config_id:
        return False
    db.execute("UPDATE config_release SET retired_at = greatest(now(), released_at) WHERE retired_at IS NULL")
    db.execute("INSERT INTO config_release (assistant_config_id) VALUES (%s)", (config_id,))
    return True


def create_config(
    db: Connection, *, label: str, change_summary: str, prompt: str, model: str, search: dict, index_build_id: int,
    gateway: str = "openrouter", effort: str | None = None, reranker: str | None = None, parent_id: int | None = None,
) -> int:
    """Store a version and return its id. Needs owner_connection()."""
    if set(search) != SEARCH_KEYS or search["mode"] not in {"keyword", "vector", "hybrid"}:
        raise ValueError(f"search needs exactly {sorted(SEARCH_KEYS)}, with mode keyword, vector or hybrid")
    if reranker is not None:
        raise ValueError("no re-ranker is built yet, so a version cannot claim to use one")
    if not supports_effort(model):
        effort = None
    row = db.execute(
        """INSERT INTO assistant_config (label, parent_id, change_summary, prompt, prompt_hash, gateway, model, routing,
             effort, search, reranker, index_build_id)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
        (label, parent_id, change_summary, prompt, prompt_hash(prompt), gateway, model,
         Jsonb(model_settings().routing), effort, Jsonb(search), reranker, index_build_id),
    ).fetchone()
    return row["id"]


def read_definitions() -> list[dict]:
    definitions = [tomllib.loads(path.read_text(encoding="utf-8")) for path in sorted(FOLDER.glob("*.toml"))]
    if sum(d.get("released", False) for d in definitions) != 1:
        raise ValueError("exactly one file in engine/configs must say released = true")
    # Parents first, because a child points at its parent.
    return sorted(definitions, key=lambda d: ("parent" in d, d["label"]))


def sync_configs(db: Connection, index_for: dict[str, int]) -> list[str]:
    """Store new or changed definitions and release the marked one. index_for maps index_key() to an index build."""
    created, newest = [], {}
    for definition in read_definitions():
        label = definition["label"]
        settings = {
            "prompt": (FOLDER / "prompts" / f"{definition['prompt']}.md").read_text(encoding="utf-8"),
            "gateway": definition["gateway"],
            "model": model_settings().default if definition["model"] == "default" else definition["model"],
            "effort": definition.get("effort"),
            "search": definition["search"],
            "index_build_id": index_for[index_key(definition)],
        }
        if not supports_effort(settings["model"]):
            settings["effort"] = None
        versions = [
            row for row in db.execute(f"{SELECT} WHERE c.label = %s OR c.label LIKE %s ORDER BY c.id", (label, f"{label}.%"))
        ]
        wanted = {**settings, "routing": model_settings().routing}
        match = next((v for v in reversed(versions) if all(v[key] == value for key, value in wanted.items())), None)
        if match:
            newest[label] = match["id"]
        else:
            name = f"{label}.{len(versions) + 1}" if versions else label
            newest[label] = create_config(
                db, label=name,
                change_summary=definition["change_summary"] if not versions else f"Settings of {label} were changed",
                parent_id=versions[-1]["id"] if versions else newest.get(definition.get("parent")), **settings,
            )
            created.append(name)
        if definition.get("released"):
            released = newest[label]
    release_config(db, released)
    return created


def index_key(definition: dict) -> str:
    return json.dumps(definition["index"], sort_keys=True)
