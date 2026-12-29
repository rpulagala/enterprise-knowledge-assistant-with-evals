"""The off switch. It works without the database and without a restart, for the web API and for the Claude Code server.

  python -m ops.switch off "why"     nobody can ask, open a policy or use the console. Emergency numbers still show
  python -m ops.switch on
  python -m ops.switch status

While it is off, every signed-in route answers 503 with the same words as when the database is down, so each screen already
knows what to show. POST /safety-notice, /health and /ready keep working. An answer that a model has begun is still finished, and
an evaluation run that has started goes on until its cost ceiling: stop the process to end those.

The switch is a file, ASSISTANT_OFF_FILE or .local/assistant-off. Every process on this computer sees it at the next request.
With several servers, the file has to be on each of them.
"""
from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

from psycopg_pool import PoolTimeout

from engine.settings import ROOT, env


class SwitchedOff(PoolTimeout):
    """The API and the Claude Code server already turn a PoolTimeout into a 503 with the emergency numbers."""


def file() -> Path:
    return Path(env("ASSISTANT_OFF_FILE") or ROOT / ".local/assistant-off")


def is_off() -> bool:
    """If it cannot be told, it counts as off."""
    try:
        return file().exists()
    except OSError:
        return True


def guard(authenticator):
    """Make this sign-in refuse everybody while the switch is off."""
    check = authenticator.subject

    def subject(token: str) -> str | None:
        if is_off():
            raise SwitchedOff("the assistant is switched off")
        return check(token)

    authenticator.subject = subject
    return authenticator


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m ops.switch", description="The off switch of the assistant")
    parser.add_argument("state", choices=("off", "on", "status"))
    parser.add_argument("reason", nargs="?", default="no reason given")
    arguments = parser.parse_args()
    if arguments.state == "off" and not is_off():
        file().parent.mkdir(parents=True, exist_ok=True)
        file().write_text(f"{datetime.now(UTC).isoformat(timespec='seconds')} {arguments.reason}\n", encoding="utf-8")
    elif arguments.state == "on":
        file().unlink(missing_ok=True)
    print(f"OFF since {file().read_text(encoding='utf-8').strip()}" if is_off() else "ON")
    return 0


if __name__ == "__main__":
    sys.exit(main())
