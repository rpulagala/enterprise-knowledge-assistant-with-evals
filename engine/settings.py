"""Settings from the environment, .env and config/models.toml. Never log or print the values of the keys."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
THREADS, MOST_THREADS = 200, 500  # see worker_threads()
LOCAL_DATABASE = "postgresql://postgres@127.0.0.1:54329/knowledge"  # the cluster made by db/local.sh


@cache
def _load_env_file() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, separator, value = line.partition("=")
        if separator and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def env(name: str, default: str = "") -> str:
    _load_env_file()
    return os.environ.get(name, "").strip() or default


def database_url() -> str:
    return env("DATABASE_URL", LOCAL_DATABASE)


def worker_threads() -> int:
    """How many requests one server process works on at once: ASSISTANT_THREADS, or 200.

    An answer keeps its thread for the two or three seconds that the model writes. In ops/load, 40 threads levelled off at about
    1,000 answers a minute, and 200 kept up with 2,300. The number of database
    connections follows from it, see pool_sizes() in engine/db.py.
    """
    text = env("ASSISTANT_THREADS", str(THREADS))
    if not text.isdecimal() or not 1 <= int(text) <= MOST_THREADS:
        raise ValueError(f"ASSISTANT_THREADS has to be a whole number from 1 to {MOST_THREADS}")
    return int(text)


def is_development() -> bool:
    """Anything that is not clearly development counts as production."""
    return env("ASSISTANT_ENV", "production") == "development"


@dataclass(frozen=True)
class ModelSettings:
    default: str
    candidates: tuple[str, ...]
    judge: str
    fallback: str
    routing: dict[str, object]


REQUIRED_ROUTING = {"data_collection", "zdr", "require_parameters", "allow_fallbacks"}


@cache
def model_settings() -> ModelSettings:
    raw = tomllib.loads((ROOT / "config/models.toml").read_text(encoding="utf-8"))
    if missing := REQUIRED_ROUTING - set(raw.get("routing", {})):
        # OpenRouter's defaults are looser than ours, so a missing line must stop the request, not weaken it.
        raise ValueError(f"config/models.toml [routing] is missing {sorted(missing)}")
    return ModelSettings(raw["default"], tuple(raw["candidates"]), raw["judge"], raw["fallback"], raw["routing"])
