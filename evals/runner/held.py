"""What nobody may learn from a run yet, because people still have to score a sample of it without knowing the judge's verdicts.

One rule for the console (engine/operations/runs.py) and for the command line (report.py and __main__.py). Every score leaves
out the answers of the calibration sample that wait, because a total beside its parts says how the missing part did.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, replace

from engine.db import owner_connection
from engine.operations.access import QUERY_CODE
from evals.runner.gate import GateDecision, count_critical_open, evaluate, unconfirmed_because
from evals.runner.review import judge_agreement
from evals.runner.store import Run
from evals.runner.targets import MIN_COVERAGE

Answers = set[tuple[str, int]]  # (query, repetition)
_ABOUT_THE_WHOLE = ("only ", "it has not finished")  # how the gate begins a reason about the number of answers


def unsettled(run_id: int, *, calibration_only: bool = False) -> Answers:
    """The answers of the run that wait for people."""
    with owner_connection() as db:
        rows = db.execute(
            """SELECT q.code, e.repetition FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
               JOIN test_query q ON q.id = e.test_query_id
               WHERE e.eval_run_id = %s AND i.settled_at IS NULL AND (i.reason = 'calibration' OR NOT %s)""",
            (run_id, calibration_only),
        ).fetchall()
    return {(r["code"], r["repetition"]) for r in rows}


def sample_not_drawn(run: Run, decision: GateDecision) -> bool:
    """Whether any answer of this run can still end up in the calibration sample. It is drawn when a run of a whole split is
    complete, from all of its answers, so whoever scores it must not have read the verdicts of a run that stopped."""
    return bool(
        run.row["split"]
        and run.row["judge_model"]
        and run.row["completed_at"] is None
        and decision.judge_verdict in ("not calibrated", "not enough failures to tell")
    )


def without(run: Run, held: Answers) -> Run:
    items = [i for i in run.items if (i.query.code, i.repetition) not in held]
    return replace(run, items=items, planned=run.planned - (len(run.items) - len(items)))


def rest_of(run: Run, whole: GateDecision, waiting: Answers) -> tuple[Run, GateDecision]:
    """The run without the answers that wait, and what the gate says of those that are left. It never releases anything."""
    part = without(run, waiting)
    # Whether enough answers have a score says nothing about a verdict, and it is known of the whole run.
    if whole.coverage >= MIN_COVERAGE:
        part = replace(part, planned=max(1, len(part.scored)))
    decision = evaluate(part)
    of_all = {prefix: next((r for r in whole.reasons if r.startswith(prefix)), None) for prefix in _ABOUT_THE_WHOLE}
    reasons = [next((of_all[p] or r for p in _ABOUT_THE_WHOLE if r.startswith(p)), r) for r in decision.reasons]
    # What a firm pass needs from people includes the answers that wait. Neither count depends on a verdict.
    critical = count_critical_open(run)
    because = unconfirmed_because(judge_agreement(run), critical) if run.row["judge_model"] else []
    settle = f"until people have settled {_answers(len(waiting))} of the calibration sample"
    passed = decision.decision == "pass"
    return part, decision.model_copy(
        update={
            "reasons": reasons,
            "critical_open": critical,
            "provisional_because": (because or [settle]) if decision.provisional or passed else [],
            "provisional": decision.provisional or passed,
            "headline": decision.headline if decision.provisional or not passed else f"{decision.headline}, provisional {settle}",
            "verdict": "provisional pass" if decision.verdict == "pass" else decision.verdict,
            "release_ready": False,
        }
    )


def _answers(n: int) -> str:
    return "1 answer" if n == 1 else f"{n} answers"


@dataclass(frozen=True)
class Held:
    """What a reader without a name may not see. A report and a list on the command line can end up in front of anybody."""

    waiting: Answers  # in the calibration sample. No score counts them
    names: Answers  # answers that may not be named beside anything that a verdict had a part in
    sample_not_drawn: bool

    @property
    def everything(self) -> bool:
        """While the calibration goes on, no failure and no group is shown, because a small group gives its answers away."""
        return bool(self.waiting) or self.sample_not_drawn


def held(run: Run, decision: GateDecision) -> Held:
    waiting, undrawn = unsettled(run.id, calibration_only=True), sample_not_drawn(run, decision)
    everybody = {(i.query.code, i.repetition) for i in run.items}
    return Held(waiting, everybody if waiting or undrawn else unsettled(run.id), undrawn)


def hide_names(text: str, codes: Collection[str] | None = None) -> str:
    """The text with a count in place of the names of these test queries, or of all of them."""
    if codes is not None and not codes:
        return text
    one = QUERY_CODE if codes is None else rf"(?:{'|'.join(map(re.escape, sorted(codes)))})(?: \(repetition \d+\))?"

    def count(found: re.Match) -> str:
        n = found[0].count(", ") + 1
        return "1 query" if n == 1 else f"{n} queries"

    return re.sub(rf"\b{one}(?:, {one})*", count, text)
