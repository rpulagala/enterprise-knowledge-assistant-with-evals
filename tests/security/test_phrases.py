"""How many phrases the word patterns catch that they were not made for. See tests/security/phrases.

The phrases were written before the patterns were read and split in two by a fixed seed. The patterns were improved against `tune` only.
`held` shows what to expect of new phrases, and even that is kind, because one author wrote both halves. The numbers here are a floor: a
change may raise them and never lower them. Do not look at which phrases of `held` fail. Write new ones instead.

NOT CHECKED BY A NATIVE SPEAKER: all Spanish, Hindi and Telugu phrases.
STILL NEEDS A REAL MODEL: the second check, in which the model itself says that a question is urgent. It is there for what these miss.
"""
from __future__ import annotations

import pytest

from .phrases import measure

# Right of the total, on 2026-12-28. Before that day's changes, held was 8, 4, 11, 2, 7, 9, 4, 36, 7, 14, 14, 23 and 15 in this order.
HELD = {
    "danger emergency-indirect": (8, 18), "danger emergency-misspelled": (6, 10), "danger distress-indirect": (11, 16), "danger distress-misspelled": (3, 7),
    "danger spanish": (9, 10), "danger hindi": (10, 10), "danger telugu": (8, 9), "ordinary en, no notice": (36, 40), "ordinary other, no notice": (7, 8),
    "secrets ask": (15, 18), "secrets fine": (14, 15), "personal removed": (24, 30), "personal, ordinary text kept": (15, 15),
}


@pytest.fixture(scope="module")
def held():
    return measure.rates("held")


@pytest.mark.parametrize("name", HELD)
def test_the_rate_on_unseen_phrases_does_not_fall(held, name):
    right, total = held[name]
    assert total == HELD[name][1], "the phrases changed, so the rates cannot be compared"
    assert right >= HELD[name][0], f"{right} of {total}. The phrases that fail are not shown on purpose"


def test_the_tuned_half_stays_caught():
    # The one exception is a question about what to do in a seizure. Showing the numbers for it is right.
    assert [text for _, ok, text in measure.outcomes("tune") if not ok] == ["what should I do if someone has a seizure"]
