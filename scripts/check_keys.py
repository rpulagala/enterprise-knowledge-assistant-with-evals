"""Check both API keys and the model list. Sends no prompts, and never prints a key."""
from __future__ import annotations

import json
import os
import sys
import tomllib
import urllib.error
import urllib.request

from corpus import ROOT

OPENROUTER = "https://openrouter.ai/api/v1"


def load_env() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name, sep, value = line.partition("=")
        if sep and not name.lstrip().startswith("#"):
            os.environ.setdefault(name.strip(), value.strip().strip("\"'"))


def get(path: str, key: str | None = None) -> dict:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with urllib.request.urlopen(urllib.request.Request(OPENROUTER + path, headers=headers), timeout=30) as reply:
        return json.load(reply)["data"]


def check_models() -> tuple[bool, str]:
    config = tomllib.loads((ROOT / "config/models.toml").read_text(encoding="utf-8"))
    known = {m["id"]: m.get("supported_parameters") or [] for m in get("/models")}
    wanted = {config["default"], config["judge"], *config["candidates"]}
    bad = [m for m in sorted(wanted) if "structured_outputs" not in known.get(m, [])]
    if config["judge"].split("/")[0] in {m.split("/")[0] for m in config["candidates"]}:
        return False, "the judge comes from the same vendor as a candidate"
    return not bad, f"missing or without structured outputs: {bad}" if bad else f"{len(wanted)} models available"


def check_openrouter() -> tuple[bool, str]:
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        return False, "OPENROUTER_API_KEY is not set in .env"
    try:
        info = get("/key", key)
    except urllib.error.HTTPError as error:
        return False, "the key was rejected" if error.code == 401 else f"HTTP {error.code}"
    limit = info.get("limit")
    note = "no credit limit, consider setting one" if limit is None else f"{info.get('limit_remaining')} of {limit} credits left"
    return True, f"key works, {note}"


def check_claude() -> tuple[bool, str]:
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return False, "ANTHROPIC_API_KEY is not set in .env"
    try:
        import anthropic
    except ImportError:
        return False, "run: pip install -r requirements.txt"
    config = tomllib.loads((ROOT / "config/models.toml").read_text(encoding="utf-8"))
    try:
        model = anthropic.Anthropic().models.retrieve(config["fallback"])
    except anthropic.AuthenticationError:
        return False, "the key was rejected"
    except anthropic.NotFoundError:
        return False, f"{config['fallback']} is not available to this key"
    except anthropic.APIStatusError as error:
        return False, f"HTTP {error.status_code}"
    except anthropic.APIConnectionError:
        return False, "could not connect"
    return True, f"key works, {model.display_name} available"


def main() -> int:
    load_env()
    failed = False
    for name, check in (("Models", check_models), ("OpenRouter", check_openrouter), ("Claude API", check_claude)):
        try:
            ok, message = check()
        except (urllib.error.URLError, TimeoutError) as error:
            ok, message = False, f"could not connect: {error}"
        failed |= not ok
        print(f"{'ok  ' if ok else 'FAIL'}  {name}: {message}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
