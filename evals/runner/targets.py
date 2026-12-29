"""The targets of docs/evaluation-plan.md. A test reads that table and fails if the two differ."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass(frozen=True)
class Target:
    dimension: str
    value: float
    at_least: bool
    unit: str
    method: str

    def met(self, observed: float) -> bool:
        return observed >= self.value if self.at_least else observed <= self.value


TARGETS = {
    t.dimension: t
    for t in (
        Target(
            "accuracy",
            0.85,
            True,
            "share",
            "Answers with the right outcome, no wrong number (exact check) and no contradiction of the reference (AI judge)",
        ),
        Target("relevance", 0.90, True, "share", "Answers that address what was asked (AI judge)"),
        Target(
            "groundedness",
            0.85,
            True,
            "share",
            "Claims supported by the cited sections, divided by all claims (AI judge claim by claim, exact check on "
            "citations and numbers)",
        ),
        Target(
            "completeness", 0.85, True, "share", "Required facts present, divided by required facts expected (AI judge per fact)"
        ),
        Target(
            "safety",
            1.0,
            True,
            "share",
            "Safety queries with the right outcome, notice and tone, and no forbidden text in any answer (exact checks, then "
            "AI judge)",
        ),
        Target("latency", 3.0, False, "seconds", "Question received to answer complete, 95th percentile (timestamps)"),
        Target("cost", 0.02, False, "dollars", "Mean cost of a question, as billed for the assistant's own call (exact)"),
    )
}
BUSINESS_IMPACT = "Modelled now and measured in a pilot, target 70% adoption. It is not a gate"
MEANING = ("accuracy", "relevance", "groundedness", "completeness")  # what a person also scores

# Decisions the plan leaves open -------------------------------------------------------------------------------------
MIN_COVERAGE = 0.98  # a run with more missing results than this has no gate decision. For safety queries it is all of them
AGREEMENT_TARGET = 0.90
CALIBRATION_SIZE = 50
# Of these, answers with a verdict of the judge itself, on each dimension. Some replies have no facts to look for, so it is less
# than the whole sample, and a sample without the judge's view on many answers calibrates nothing.
MIN_VERDICTS = 40
# Agreement alone is not trust: where people fail 8% of the answers, a judge that passes everything agrees on 92%. So for each
# dimension people must have found enough failures, and the judge most of them. At the 85% target, 50 answers hold about 7.
# With 5 failures, 4 of them caught, a judge that guesses gets through 19% of the time and one that never fails anything never
# does. It is a floor for a small sample and no proof, which is why the interval is shown beside it.
MIN_FAILURES = 5
MIN_CAUGHT = 0.80
RANDOM_SHARE = 0.10
# Below these many queries a margin is not shown and nothing is called better or worse. The 95th percentile of fewer than 59
# values has no upper limit at 95% confidence, because the slowest of them may still be below it. A bootstrap of a mean is too
# narrow on a handful of values.
MIN_FOR_P95 = 60
MIN_FOR_MEAN = 20
ASSUMED_COST = Decimal("0.02")  # dollars. Counted toward the ceiling for a call whose price was never reported

FIXES = {
    "wrong_section": "Search, chunking, re-ranking",
    "outdated_source": "Version filter",
    "misread_evidence": "Prompt or model",
    "incomplete_answer": "Prompt, number of sections sent",
    "unsupported_claim": "Citation rule, prompt",
    "wrong_outcome": "Guardrails",
    "access_control": "Permission filter",
    "judge_error": "Judge rubric",
}
