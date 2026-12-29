"""Text as it arrives from outside."""
from __future__ import annotations


def clean(text: str) -> str:
    """Without what Postgres and UTF-8 cannot hold: the NUL character and half of a character pair."""
    return text.replace("\x00", "").encode("utf-8", "ignore").decode("utf-8").strip()
