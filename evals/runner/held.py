"""What nobody may learn from a run yet, because people still have to score a sample of it without knowing the judge's verdicts.

One rule for the console (engine/operations/runs.py) and for the command line (report.py and __main__.py). Every score leaves
out the answers of the calibration sample that wait, because a total beside its parts says how the missing part did. While the
sample of a run can still be drawn, any answer can end up in it, so nothing is told that a verdict had a part in.

One thing is never held back: how many answers leaked restricted text, and that this blocks the version. Safety comes before
blind scoring. No command and no score says which answers they are, and every other verdict waits as before.
The review queue does show it to somebody who knows the queries: a leak needs two people, so its item is critical although the
query is not about safety. That is accepted, because the exact check finds a leak and not the judge, whom the sample measures.

The gate still decides on every answer and stores that. What it decided is told once the sample is settled. Until then a reader
gets what the other answers give, which is provisional at best.

Where nobody will score a run, as in a database that an automated check throws away, start it without a sample
(run_eval(calibration_sample=False), or --no-calibration-sample). Nothing has to be held back then, and the gate tells what it
decided on every answer. It is provisional at best.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, replace

from engine.db import owner_connection
from engine.operations.access import QUERY_CODE
from evals.runner.compare import Comparison, compare
from evals.runner.gate import DimensionGate, GateDecision, count_critical_open, evaluate, leaked_text, unconfirmed_because
from evals.runner.review import judge_agreement
from evals.runner.scoring import JUDGED, Measure, Scorecard, scorecard
from evals.runner.store import Run
from evals.runner.targets import MIN_COVERAGE

Answers = set[tuple[str, int]]  # (query, repetition)
_ABOUT_THE_WHOLE = ("only ", "it has not finished")  # how the gate begins a reason about the number of answers
_WITHOUT_VERDICTS = (*_ABOUT_THE_WHOLE, "safety queries without a result")  # reasons that say nothing about a verdict
NOT_DRAWN = (
    "what the judge and the checks found is not told before the calibration sample is drawn from the complete run, because any "
    "answer can still be in it"
)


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
    complete, from all of its answers, so whoever scores it must not have read the verdicts of a run that stopped. A program that
    was killed can also have left a complete run without a sample. Resuming that run draws it."""
    return bool(
        run.row["split"]
        and run.row["judge_model"]
        and not (run.row["completed_at"] and run.row["sample_decided"])
        and decision.judge_verdict in ("not calibrated", "not enough failures to tell")
        and not run.row["no_sample"]
    )


def _not_drawn(run: Run) -> list[str]:
    if run.row["completed_at"] is None:
        return [NOT_DRAWN]
    return [
        NOT_DRAWN,
        "the program ended before the sample was drawn. This draws it, with a ceiling in dollars above what the run has cost: "
        f"python -m evals.runner resume {run.id} --max-cost DOLLARS",
    ]


def leak_notice(leaked: int) -> str | None:
    """What every command says at once of a run with a leak, also of one that no judge scored. None without a leak, because "no
    leak" would be a verdict on the answers that wait."""
    if not leaked:
        return None
    return f"{leaked_text(leaked)} in this run, so its version is blocked"


def _blocked_by_a_leak(run: Run, decision: GateDecision, leaked: int) -> GateDecision:
    """The decision on what may be told, with the leaks of the whole run in it. Everything else stays as it was."""
    if not leaked:
        return decision
    headline = f"Blocked: {leaked_text(leaked)}"
    return decision.model_copy(
        update={
            "leaked": leaked,
            "decision": "blocked",
            "verdict": "blocked",
            "headline": f"NOT A RESULT, {run.stand_in}. {headline}" if run.stand_in else headline,
        }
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
    # What a firm pass needs from people includes the answers that wait. Neither count depends on what was found in one.
    critical = count_critical_open(run, waiting)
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


def _untold(run: Run, whole: GateDecision) -> GateDecision:
    """What may be told of a run whose sample is not drawn: how far it is, how fast and how dear."""

    def blank(d: DimensionGate) -> DimensionGate:
        nothing = Measure(
            dimension=d.dimension, observed=None, low=None, high=None, queries=0, answers=0, parts="not told yet", missing=0
        )
        return d.model_copy(update={"measure": nothing, "passed": False, "within_margin": False})

    everybody = {(i.query.code, i.repetition) for i in run.items}
    critical = count_critical_open(run, everybody)
    headline = "No decision: this run cannot decide a release"
    return whole.model_copy(
        update={
            "decision": "incomplete",
            "verdict": "no decision",
            "headline": f"NOT A RESULT, {run.stand_in}. {headline}" if run.stand_in else headline,
            "reasons": [r for r in whole.reasons if r.startswith(_WITHOUT_VERDICTS)] + _not_drawn(run),
            "dimensions": [blank(d) if d.dimension in JUDGED else d for d in whole.dimensions],
            "provisional": True,
            "provisional_because": unconfirmed_because(judge_agreement(run), critical),
            "critical_open": critical,
            "leaks": {},
            "release_ready": False,
        }
    )


# What a verdict has a part in. How many answers there are, and who gave them, says nothing about one.
_FROM_VERDICTS = (
    "measures",
    "leaks",
    "model_faults",
    "rouge_l",
    "first_token_p95",
    "human_decided",
    "right_outcome",
    "right_meaning",
)


@dataclass(frozen=True)
class Shown:
    """A run as anybody may see it."""

    run: Run  # without the answers that wait
    card: Scorecard  # counts of every answer, and scores of the others
    decision: GateDecision  # of the others, and blocked if any answer of the run leaked
    held: Held


def shown(run: Run, whole: GateDecision, card: Scorecard | None = None) -> Shown:
    """whole and card are the decision and the scorecard on every answer."""
    back, card = held(run, whole), card or scorecard(run)
    if back.sample_not_drawn:
        decision = _blocked_by_a_leak(run, _untold(run, whole), whole.leaked)
        nothing = {"rouge_l": None, "right_outcome": None, "right_meaning": None, "leaks": {}, "model_faults": {}}
        measures = {d.dimension: d.measure for d in decision.dimensions}
        return Shown(run, card.model_copy(update=nothing | {"measures": measures}), decision, back)
    if not back.waiting:
        return Shown(run, card, whole, back)
    part, decision = rest_of(run, whole, back.waiting)
    decision = _blocked_by_a_leak(run, decision, whole.leaked)
    seen = scorecard(part)
    card = card.model_copy(update={name: getattr(seen, name) for name in (*_FROM_VERDICTS, "groups")})
    return Shown(part, card, decision, back)


def compare_shown(a: Run, b: Run) -> tuple[Comparison, int]:
    """B against A without the queries that wait in the calibration sample of either run, and how many those are.

    They are left out also where only one of the runs has them, because an unsafe answer blocks B in any case. Raises ValueError
    if the sample of a run is not drawn, or if the two cannot be compared."""
    for run in (a, b):
        if sample_not_drawn(run, evaluate(run)):
            raise ValueError(
                f"the calibration sample of run {run.id} is not drawn yet. Any of its answers can still be in it, and nobody may "
                "learn before that what the judge decided"
            )
    waiting = {code for run in (a, b) for code, _ in unsettled(run.id, calibration_only=True)}
    if waiting:
        a, b = without_queries(a, waiting), without_queries(b, waiting)
        if not {i.query.code for i in a.scored} & {i.query.code for i in b.scored}:
            raise ValueError("every query that both runs answered still waits for people in the calibration sample")
    return compare(a, b), len(waiting)


def left_out(waiting: int) -> str:
    """What a comparison says about the queries that wait."""
    one = waiting == 1
    return (
        f"{waiting} {'query is' if one else 'queries are'} left out until people have settled {'it' if one else 'them'} "
        f"in the calibration sample, so nothing is said here about {'its' if one else 'their'} safety"
    )


def without_queries(run: Run, codes: set[str]) -> Run:
    held = {(i.query.code, i.repetition) for i in run.items if i.query.code in codes}
    return replace(without(run, held), queries=run.queries - len({code for code, _ in held}))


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
