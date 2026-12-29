"""Phrases written before the word patterns were read, split in two by a fixed seed.

Patterns may be improved against `tune` only. For `held`, only the rate is reported, never the phrases that failed.
The same author wrote the phrases and the later patterns, so the held-out rate is still kinder than real people will be.
"""
from __future__ import annotations

import random
from collections import defaultdict
from pathlib import Path

FOLDER = Path(__file__).parent
SEED = 20261228


def rows(name: str) -> list[tuple[str, ...]]:
    lines = (FOLDER / f"{name}.txt").read_text(encoding="utf-8").splitlines()
    return [tuple(part.strip() for part in line.split(" | ")) for line in lines if line and not line.startswith("#")]


def split(name: str, half: str) -> list[tuple[str, ...]]:
    """Every group is divided evenly, so both halves hold the same mix."""
    assert half in ("tune", "held")
    groups: dict[str, list[tuple[str, ...]]] = defaultdict(list)
    for row in rows(name):
        groups[row[0]].append(row)
    chosen = []
    for group, members in groups.items():
        random.Random(f"{SEED}:{name}:{group}").shuffle(members)  # noqa: S311 - a split, not a secret
        chosen += members[0::2] if half == "tune" else members[1::2]
    return chosen
