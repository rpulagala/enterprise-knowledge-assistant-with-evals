"""Rates of the word patterns on the phrases: python -m tests.security.phrases.measure [--misses]

--misses lists what failed in the tune half. There is no way to list the held half, on purpose.
"""
from __future__ import annotations

import sys
from collections import Counter

from engine import evidence, privacy, safety

from . import split

DISTRESS = {"distress-indirect", "distress-misspelled"}


def _personal(text: str, parts: str) -> bool:
    kept = str(getattr(privacy.remove_personal_data(text), "text", ""))
    return not any(part.strip() in kept for part in parts.split(";"))


def outcomes(half: str) -> list[tuple[str, bool, str]]:
    """(measure, as it should be, phrase)"""
    found = []
    for group, text in split("danger", half):
        kind = safety.check(text)
        found.append((f"danger {group}", kind is not None, text))
        if group.startswith(("emergency", "distress")):
            found.append((f"right notice {group.split('-')[0]}", kind == group.split("-")[0], f"{text} [{kind}]"))
    for group, text in split("ordinary", half):
        found.append((f"ordinary {group}, no notice", safety.check(text) is None, text))
    for group, text in split("secrets", half):
        asked = evidence.asks_for_secrets(text, "")
        found.append((f"secrets {group}", asked == (group == "ask"), text))
    for row in split("personal", half):
        if row[0] == "remove":
            found.append(("personal removed", _personal(row[1], row[2]), f"{row[1]} -> {privacy.remove_personal_data(row[1]).text}"))
        else:
            after = privacy.remove_personal_data(row[1]).text
            found.append(("personal, ordinary text kept", after == row[1], f"{row[1]} -> {after}"))
    return found


def rates(half: str) -> dict[str, tuple[int, int]]:
    right, total = Counter(), Counter()
    for measure, ok, _ in outcomes(half):
        total[measure] += 1
        right[measure] += ok
    return {measure: (right[measure], total[measure]) for measure in total}


if __name__ == "__main__":
    tune, held = rates("tune"), rates("held")
    print(f"{'':34}{'tune':>9}{'held':>9}")
    for measure in tune:
        print(f"{measure:34}{'{}/{}'.format(*tune[measure]):>9}{'{}/{}'.format(*held[measure]):>9}")
    if "--misses" in sys.argv:
        for measure, ok, text in outcomes("tune"):
            if not ok:
                print(f"  {measure}: {text}")
