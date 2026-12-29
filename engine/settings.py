"""Settings from the environment, .env and config/models.toml. Never log or print the values of the keys."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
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
