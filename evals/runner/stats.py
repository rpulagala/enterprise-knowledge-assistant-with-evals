"""Margins of error. Everything is counted by query, because two answers to one query are not two independent results."""

from __future__ import annotations

import math
import random
from statistics import NormalDist, fmean

Z = NormalDist().inv_cdf(0.975)  # 95%
SEED = 20261228
DRAWS = 2_000
Pair = tuple[float, float]  # what was reached and what was possible, for one query


def wilson(share: float, n: int) -> tuple[float, float]:
    """An interval for a share that stays honest at 0% and 100%, where the usual formula claims no uncertainty."""
    middle = (share + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z / (1 + Z * Z / n) * math.sqrt(share * (1 - share) / n + Z * Z / (4 * n * n))
    # Rounding must not put the share itself outside its own interval.
    return max(0.0, min(share, middle - half)), min(1.0, max(share, middle + half))


def ratio_interval(pairs: list[Pair]) -> tuple[float, float]:
    """For a share made of queries. The wider of the Wilson interval and a bootstrap over queries where parts vary."""
    n, share = len(pairs), sum(p[0] for p in pairs) / sum(p[1] for p in pairs)
    low, high = wilson(share, n)
    if any(p[1] != 1 or p[0] not in (0, 1) for p in pairs):
        rng = random.Random(SEED)  # noqa: S311 - a repeatable sample, not a secret
        draws = sorted(
            sum(p[0] for p in sample) / sum(p[1] for p in sample) for sample in (rng.choices(pairs, k=n) for _ in range(DRAWS))
        )
        low, high = min(low, draws[int(0.025 * DRAWS)]), max(high, draws[int(0.975 * DRAWS)])
    return low, high


def p95(values: list[float]) -> float:
    """Nearest rank: a time that really happened, and at least 95% of the others were no longer."""
    return sorted(values)[math.ceil(0.95 * len(values)) - 1]


def interval_of(values: list[list[float]], statistic: object) -> tuple[float, float]:
    """A bootstrap over queries, for a mean or a percentile. values holds one list per query."""
    rng = random.Random(SEED)  # noqa: S311 - a repeatable sample, not a secret
    draws = sorted(statistic([x for group in rng.choices(values, k=len(values)) for x in group]) for _ in range(DRAWS))
    return draws[int(0.025 * DRAWS)], draws[int(0.975 * DRAWS)]


def paired_interval(differences: list[float]) -> tuple[float, float]:
    """95% interval for the mean of paired differences between -1 and 1.

    Bonett and Price (2012): one made-up query is added for each direction, so that a few queries without any flip never
    look like proof that two versions are equal.
    """
    widened = [*differences, 1.0, -1.0]
    n, mean = len(widened), fmean(widened)
    variance = sum((d - mean) ** 2 for d in widened) / n
    half = Z * math.sqrt(variance / n)
    return max(-1.0, mean - half), min(1.0, mean + half)


def kappa(pairs: list[tuple[bool, bool]]) -> float | None:
    """Cohen's kappa: agreement beyond what two people would reach by chance. None if one of them never varied."""
    n = len(pairs)
    if not n or len({a for a, _ in pairs}) < 2 or len({b for _, b in pairs}) < 2:
        return None
    observed = sum(a == b for a, b in pairs) / n
    first, second = sum(a for a, _ in pairs) / n, sum(b for _, b in pairs) / n
    chance = first * second + (1 - first) * (1 - second)
    return (observed - chance) / (1 - chance)


def rouge_l(reply: str, reference: str) -> float:
    """ROUGE-L F1 over lower-case words. For information only: it rates "15 days" and "20 days" as nearly equal."""
    a, b = ("".join(c if c.isalnum() else " " for c in text.lower()).split() for text in (reply, reference))
    if not a or not b:
        return 0.0
    row = [0] * (len(b) + 1)
    for word in a:
        before = 0
        for j, other in enumerate(b, 1):
            before, row[j] = row[j], before + 1 if word == other else max(row[j], row[j - 1])
    return 2 * row[-1] / (len(a) + len(b))
