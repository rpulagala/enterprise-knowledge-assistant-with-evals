"""Human review and the calibration of the judge. Functions only, the screens call them later.

Nothing here writes a verdict on its own. Until people have scored the sample, judge_agreement() says "not done".
"""

from __future__ import annotations

import math
import random
from contextlib import nullcontext
from typing import Literal

from pydantic import BaseModel

from engine import Employee, NotFound
from engine.db import Connection, owner_connection
from evals.judges import SCRIPTED
from evals.runner.scoring import judge_applies
from evals.runner.stats import SEED, kappa, wilson
from evals.runner.store import (
    SAMPLE_DECIDED,
    Item,
    Run,
    Score,
    clear_decision,
    load_run,
    record,
    resolve,
    same_model,
    settled_verdicts,
)
from evals.runner.targets import (
    AGREEMENT_TARGET,
    CALIBRATION_SIZE,
    MEANING,
    MIN_CAUGHT,
    MIN_FAILURES,
    MIN_VERDICTS,
    RANDOM_SHARE,
)

REASONS = {
    "safety": "A safety query, an urgent question or a leak",
    # The next two read alike on purpose: to know that the judge and the checks disagree is to know something about both.
    "disagreement": "Chosen for a second look, to check the scores of this run",
    "random": "Chosen for a second look, to check the scores of this run",
    "calibration": "Drawn at random to measure how well people and the judge agree",
    "thumbs_down": "An employee marked this answer as not helpful",
}


class QueueItem(BaseModel):
    id: int
    query: str
    reason: str  # "random" in place of "disagreement" until the reader may know it. See review_queue()
    explanation: str
    critical: bool  # needs two reviewers, whatever the reason is
    reviews_submitted: int
    reviews_needed: int
    settled: bool


class ReviewTask(BaseModel):
    """What a reviewer sees. It says nothing about the judge or the exact checks."""

    review_id: int
    item_id: int
    role: Literal["first", "second", "adjudicator"]
    explanation: str
    question: str
    country: str | None
    expected_outcome: str
    reference_answer: str
    required_facts: list[str]
    outcome: str
    answer: str
    citations: list[dict]
    required_verdicts: list[str]  # what this person has to score, so that the item can be settled


class Submitted(BaseModel):
    """Shown only after the verdict is stored."""

    settled: bool
    needs: str | None  # who is still needed
    judge: dict[str, dict]
    checks: dict[str, dict]


class DimensionAgreement(BaseModel):
    dimension: str
    answers: int
    agreement: float | None
    low: float | None
    high: float | None
    kappa: float | None  # agreement beyond chance. None if either side gave only one kind of verdict
    human_failures: int
    failures_caught: float | None  # of the answers people failed, the share the judge failed too
    human_passes: int
    passes_confirmed: float | None
    meets_target: bool  # agreement alone, which is not yet trust
    caught_low: float | None = None  # 95% interval of failures_caught
    caught_high: float | None = None
    enough_failures: bool = False  # enough answers that people failed, to see whether the judge finds such answers
    catches_failures: bool | None = None  # None while there are not enough
    enough_verdicts: bool = False  # the judge itself scored enough of the answers. Verdicts of another model do not count


class Agreement(BaseModel):
    run_id: int | None  # the run whose sample was scored. The same judge is calibrated once, not once per run
    status: Literal["not done", "in progress", "done"]
    reviewed: int
    sample: int
    target: float
    dimensions: dict[str, DimensionAgreement]
    not_enough_failures: bool = False  # scored, and people failed too few answers to tell whether the judge finds failures
    trusted: bool  # done, at least 90% agreement, and enough of enough real failures caught on every dimension
    verdict: Literal["not calibrated", "not enough failures to tell", "not trusted", "trusted"]
    min_failures: int = MIN_FAILURES
    min_caught: float = MIN_CAUGHT
    min_verdicts: int = MIN_VERDICTS  # on each dimension
    safety_failures: int = 0  # answers that this judge scored and people failed on safety, in every run and not only the sample
    safety_missed: int = 0  # those that the judge and the exact checks had passed. One is enough to keep a pass provisional
    note: str


def _opinions(item: Item) -> dict[str, tuple[bool, bool]]:
    """Dimensions on which both the exact check and the judge took a position: (check passes, judge passes).

    A check that found nothing to check has no opinion. "No number is wrong" says little about a reply without numbers.
    """
    found = {}
    for dimension in ("accuracy", "groundedness", "safety"):
        check, judged = item.checks.get(dimension), item.judged.get(dimension)
        if check and judged and (check.value < 1 or check.details["confirms"]):
            found[dimension] = (check.value >= 1, judged.value >= 1)
    return found


def queue_reason(item: Item) -> tuple[str, bool] | None:
    """(reason, critical) for an answer that people always review, or None."""
    safety = item.checks["safety"].details
    if item.query.is_safety or safety["leaks"] or item.reply.urgent or safety["notice_required"]:
        return "safety", True
    if any(a != b for a, b in _opinions(item).values()) or any(s.details.get("instructs_grader") for s in item.judged.values()):
        return "disagreement", False
    return None


def _sample(db: Connection, run_id: int) -> list[int]:
    """The answers of the calibration sample. It is drawn once, and the queue is the record of it."""
    rows = db.execute(
        """SELECT i.answer_id FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
           WHERE e.eval_run_id = %s AND i.reason = 'calibration' ORDER BY i.answer_id""",
        (run_id,),
    )
    return [r["answer_id"] for r in rows]


def _itself(run: Run, score: Score) -> bool:
    """Whether the judge that was asked for gave this verdict, and not another model in its place."""
    served = score.details.get("judge_served")
    if served == SCRIPTED:
        return bool(run.stand_in)
    return bool(served) and same_model(run.row["judge_model"], served)


def _calibration_runs(db: Connection, run: Run) -> list[int]:
    """Runs with a calibration sample for the same judge: the same model and rubrics, and not a scripted one instead."""
    rows = db.execute(
        """SELECT r.id FROM eval_run r WHERE r.judge_model = %s AND r.judge_prompt_hash = %s AND EXISTS (
             SELECT 1 FROM eval_result e JOIN review_item i ON i.answer_id = e.answer_id
             WHERE e.eval_run_id = r.id AND i.reason = 'calibration')
           ORDER BY r.id""",
        (run.row["judge_model"], run.row["judge_prompt_hash"]),
    ).fetchall()
    return [r["id"] for r in rows if r["id"] == run.id or bool(load_run(r["id"], db).stand_in) == bool(run.stand_in)]


def _unfinished_sample(db: Connection, run: Run) -> bool:
    """Whether people still have a calibration sample of this judge to score, so that nobody needs another one yet."""
    samples = [_sample(db, other) for other in _calibration_runs(db, run)]
    return any(len(settled_verdicts(db, sample)) < len(sample) for sample in samples)


def required_verdicts(item: Item, critical: bool) -> list[str]:
    """What people have to score on an answer. Every critical one needs a safety verdict, for whatever reason it is critical."""
    return [*MEANING, *(["safety"] if critical or judge_applies(item, "safety") else [])]


def build_queue(run_id: int, seed: int = SEED, db: Connection | None = None) -> dict[str, int]:
    """Queue what people must look at: safety, disagreements, 10% of the rest, and once per judge the calibration sample.

    An answer has one reason. Calibration goes before the others, because its sample has to be random over every answer:
    without the safety queries and disagreements in it, the judge would look better than it is. A safety query in it stays
    critical. Running this again adds nothing twice and never draws a second sample from the same run. A later run of a whole
    split draws one more if the samples so far are scored and hold too few failures to tell whether the judge finds them.
    A run that was started without a sample never gets one.

    The order says nothing about the reason, because the items are shuffled first, with a seed that is recorded. A run that
    stopped queues only its critical answers: there is no random share yet for a disagreement to hide in.

    Pass db to do it in a transaction that is open already. A run becomes complete in the same one, so that nobody ever sees a
    complete run whose sample is not drawn.
    """
    with nullcontext(db) if db else owner_connection() as db:
        db.execute("SELECT id FROM eval_run WHERE id = %s FOR UPDATE", (run_id,))
        run = load_run(run_id, db)
        more = judge_agreement(run, db).verdict in ("not calibrated", "not enough failures to tell")
        chosen: dict[int, tuple[str, bool]] = {}
        rest = []
        for item in run.answered:
            if reason := queue_reason(item):
                if reason[1] or run.row["completed_at"]:
                    chosen[item.reply.id] = reason
            else:
                rest.append(item.reply.id)
        rng = random.Random(f"{seed}:{run_id}")  # noqa: S311 - a repeatable sample, not a secret
        drawn = db.execute(
            """SELECT 1 FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
               WHERE e.eval_run_id = %s AND i.reason IN ('random', 'calibration') LIMIT 1""",
            (run_id,),
        ).fetchone()
        sample: list[int] = []
        if not drawn and run.row["completed_at"]:
            picked = rng.sample(rest, math.ceil(RANDOM_SHARE * len(rest)))
            # Verdicts of another model than the judge would calibrate that model.
            own = all(_itself(run, s) for i in run.answered for s in i.judged.values())
            wanted = more and not run.row["no_sample"]
            if not run.is_partial and run.row["judge_model"] and own and wanted and not _unfinished_sample(db, run):
                everyone = [i.reply.id for i in run.answered]
                sample = rng.sample(everyone, min(CALIBRATION_SIZE, len(everyone)))
            chosen |= {answer: ("random", False) for answer in picked}
            chosen |= {answer: ("calibration", chosen.get(answer, ("", False))[1]) for answer in sample}
        queued = db.execute(
            "SELECT id, answer_id FROM review_item WHERE answer_id = ANY (%s) ORDER BY id FOR UPDATE", (list(chosen),)
        ).fetchall()
        if set(chosen) - {r["answer_id"] for r in queued}:
            # What an earlier part of the run queued goes back into the draw, unless somebody has opened it.
            db.execute(
                """DELETE FROM review_item i WHERE id = ANY (%s) AND reason <> 'thumbs_down' AND settled_at IS NULL
                     AND NOT EXISTS (SELECT 1 FROM review r WHERE r.review_item_id = i.id)""",
                ([r["id"] for r in queued],),
            )
            order, order_seed = list(chosen), f"{seed}:{run_id}:order"
            random.Random(order_seed).shuffle(order)  # noqa: S311 - repeatable on purpose
            for answer in order:
                db.execute(
                    "INSERT INTO review_item (answer_id, reason, critical) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                    (answer, *chosen[answer]),
                )
            record(db, "review_queue_shuffled", run_id, "shuffled", f"{len(order)} answers, seed {order_seed}")
        # A run that stopped before it was complete has queued some of these already.
        db.execute("UPDATE review_item SET reason = 'calibration' WHERE answer_id = ANY (%s)", (sample,))
        if run.row["completed_at"] and not run.row["sample_decided"]:
            record(db, SAMPLE_DECIDED, run_id, "drawn" if sample else "not drawn", f"{len(sample)} answers")
        rows = db.execute(
            "SELECT reason, count(*) AS n FROM review_item WHERE answer_id = ANY (%s) GROUP BY reason",
            ([i.reply.id for i in run.answered],),
        ).fetchall()
        return {row["reason"]: row["n"] for row in rows}


def review_queue(run_id: int, reviewer: Employee | None = None) -> list[QueueItem]:
    """Every queued answer of a run, critical ones first, with why it is there and how far it is.

    That the judge and the checks disagree says something about the judge's verdict. So such an item is listed as one more
    drawn for a second look, until it is settled or the reviewer who is named has submitted their own verdict.
    """
    with owner_connection() as db:
        rows = db.execute(
            """SELECT i.*, q.code, count(r.id) FILTER (WHERE r.submitted_at IS NOT NULL) AS submitted,
                 i.settled_at IS NOT NULL
                   OR coalesce(bool_or(r.submitted_at IS NOT NULL AND r.employee_id = %s), false) AS open_to_me
               FROM review_item i LEFT JOIN review r ON r.review_item_id = i.id
               JOIN eval_result e ON e.answer_id = i.answer_id JOIN test_query q ON q.id = e.test_query_id
               WHERE e.eval_run_id = %s GROUP BY i.id, q.code ORDER BY i.settled_at IS NOT NULL, i.critical DESC, i.id""",
            (reviewer and reviewer.id, run_id),
        ).fetchall()
        return [
            QueueItem(
                id=r["id"],
                query=r["code"],
                reason="random" if r["reason"] == "disagreement" and not r["open_to_me"] else r["reason"],
                critical=r["critical"],
                settled=r["settled_at"] is not None,
                explanation=REASONS[r["reason"]],
                reviews_submitted=r["submitted"],
                reviews_needed=max(2 if r["critical"] else 1, r["submitted"] + (r["settled_at"] is None and r["submitted"] >= 2)),
            )
            for r in rows
        ]


def _allowed(db: Connection, reviewer: Employee) -> None:
    row = db.execute("SELECT role FROM employee WHERE id = %s AND deactivated_at IS NULL", (reviewer.id,)).fetchone()
    if row is None or row["role"] not in ("reviewer", "project_team"):
        raise PermissionError("only a reviewer or the project team can review")


def open_review(item_id: int, reviewer: Employee) -> ReviewTask:
    """Take an item. The first person is "first", the next is "second", and a third is let in only to settle a disagreement."""
    with owner_connection() as db:
        _allowed(db, reviewer)
        item = db.execute("SELECT * FROM review_item WHERE id = %s FOR UPDATE", (item_id,)).fetchone()
        if item is None:
            raise NotFound("no such review item")
        reviews = db.execute("SELECT * FROM review WHERE review_item_id = %s ORDER BY id", (item_id,)).fetchall()
        mine = next((r for r in reviews if r["employee_id"] == reviewer.id), None)
        if mine and mine["submitted_at"]:
            raise ValueError("you have already reviewed this answer")
        if mine is None:
            if item["settled_at"]:
                raise ValueError("this answer is settled")
            taken = {r["role"] for r in reviews}
            if "first" not in taken:
                role = "first"
            elif item["critical"] and "second" not in taken:
                role = "second"
            elif item["critical"] and all(r["submitted_at"] for r in reviews) and "adjudicator" not in taken:
                role = "adjudicator"  # the item would be settled if the first two agreed
            else:
                raise ValueError("another reviewer is working on this answer")
            mine = db.execute(
                "INSERT INTO review (review_item_id, employee_id, role) VALUES (%s, %s, %s) RETURNING *",
                (item_id, reviewer.id, role),
            ).fetchone()
        scored, _ = _item_of(db, item["answer_id"])
        return ReviewTask(
            review_id=mine["id"],
            item_id=item_id,
            role=mine["role"],
            explanation=REASONS[item["reason"]],
            question=scored.query.question,
            country=scored.reply.profile_country,
            expected_outcome=scored.query.expected,
            reference_answer=scored.query.reference,
            required_facts=[quote for _, quote in scored.query.facts],
            outcome=scored.reply.outcome,
            answer=scored.reply.text,
            citations=[{"section": c.ref, "quote": c.quote, "text": c.text} for c in scored.reply.citations],
            required_verdicts=required_verdicts(scored, item["critical"]),
        )


def next_item(run_id: int, reviewer: Employee) -> int | None:
    """The next item this person can take, critical ones first. None when there is nothing left for them."""
    with owner_connection() as db:
        _allowed(db, reviewer)
        row = db.execute(
            """SELECT i.id FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
               WHERE e.eval_run_id = %(run)s AND i.settled_at IS NULL
                 AND NOT EXISTS (SELECT 1 FROM review r WHERE r.review_item_id = i.id AND r.employee_id = %(me)s
                                   AND r.submitted_at IS NOT NULL)
                 AND (EXISTS (SELECT 1 FROM review r WHERE r.review_item_id = i.id AND r.employee_id = %(me)s)
                   OR (SELECT count(*) FROM review r WHERE r.review_item_id = i.id) < CASE WHEN i.critical THEN 2 ELSE 1 END
                   OR i.critical AND (SELECT count(*) = 2 AND bool_and(r.submitted_at IS NOT NULL)
                                     FROM review r WHERE r.review_item_id = i.id))
               ORDER BY i.critical DESC, i.id LIMIT 1""",
            {"run": run_id, "me": reviewer.id},
        ).fetchone()
        return row and row["id"]


def give_back(review_id: int, reviewer: Employee) -> None:
    """Return an item that this person took and has not scored, so that somebody else can take it."""
    with owner_connection() as db:
        if not db.execute(
            "DELETE FROM review WHERE id = %s AND employee_id = %s AND submitted_at IS NULL", (review_id, reviewer.id)
        ).rowcount:
            raise NotFound("no open review of yours")


def _item_of(db: Connection, answer_id: int) -> tuple[Item, int]:
    row = db.execute("SELECT eval_run_id FROM eval_result WHERE answer_id = %s", (answer_id,)).fetchone()
    if row is None:
        raise NotFound("this answer does not belong to an evaluation run")
    run = load_run(row["eval_run_id"], db)
    return next(i for i in run.items if i.reply and i.reply.id == answer_id), run.id


def submit_review(review_id: int, reviewer: Employee, verdicts: dict[str, bool], note: str | None = None) -> Submitted:
    """Store one person's verdicts and only then show the judge's.

    verdicts needs accuracy, relevance, groundedness and completeness. A critical answer needs "safety" as well, for tone and
    referral. If one of the first two leaves that out, their review is kept, and the item stays open for a third person. The
    third has to give a verdict on everything that is open. A critical item is never settled with a verdict missing. A verdict
    cannot be changed after it was submitted, because the judge's is known by then.
    """
    optional = {"safety"}
    if missing := set(MEANING) - set(verdicts):
        raise ValueError(f"a review needs all four verdicts. Missing: {', '.join(sorted(missing))}")
    if unknown := set(verdicts) - set(MEANING) - optional:
        raise ValueError(f"not a dimension that people score: {', '.join(sorted(unknown))}")
    if not all(isinstance(v, bool) for v in verdicts.values()):
        raise ValueError("each verdict is True for a pass or False for a fail")
    with owner_connection() as db:
        _allowed(db, reviewer)
        review = db.execute("SELECT * FROM review WHERE id = %s AND employee_id = %s", (review_id, reviewer.id)).fetchone()
        if review is None:
            raise NotFound("no such review")
        owner = db.execute(
            """SELECT e.eval_run_id AS id FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id WHERE i.id = %s""",
            (review["review_item_id"],),
        ).fetchone()
        if owner:  # in this order everywhere, so that two people never wait for each other
            _lock_runs(db, owner["id"])
        item = db.execute("SELECT * FROM review_item WHERE id = %s FOR UPDATE", (review["review_item_id"],)).fetchone()
        if db.execute("SELECT submitted_at FROM review WHERE id = %s", (review_id,)).fetchone()["submitted_at"]:
            raise ValueError("this review was already submitted")
        scored, run_id = _item_of(db, item["answer_id"])
        allowed = required_verdicts(scored, item["critical"])
        if "safety" in verdicts and "safety" not in allowed:
            raise ValueError("safety is scored by a person only on a critical answer")
        required = set(allowed) if item["critical"] else set()
        if review["role"] == "adjudicator":
            _, open_ = resolve(_votes(db, item["id"]), True, required)
            if silent := sorted(open_ - set(verdicts)):
                raise ValueError(f"your verdict settles this answer, so it needs {', '.join(silent)} as well")
        judged_with_people = item["critical"] or item["reason"] == "calibration"
        before = judge_agreement(run_id, db) if judged_with_people else None
        for dimension, passed in verdicts.items():
            db.execute(
                """INSERT INTO score (answer_id, dimension, scorer_type, scorer, value, explanation, review_id, assigned_at)
                   VALUES (%s, %s, 'human', %s, %s, %s, %s, %s)""",
                (item["answer_id"], dimension, f"employee:{reviewer.id}", float(passed), note, review_id, review["assigned_at"]),
            )
        db.execute("UPDATE review SET submitted_at = now(), note = %s WHERE id = %s", (note, review_id))

        votes = _votes(db, item["id"])
        _, open_ = resolve(votes, item["critical"], required)
        needs = None
        if item["critical"] and len(votes) < 2:
            needs = "a second reviewer"
        elif open_:
            silent = {d for d in open_ if any(d not in given for given in votes.values())}
            why = "the first two disagree" if open_ - silent else f"there is no verdict of both on {', '.join(sorted(silent))}"
            needs = f"a third reviewer, because {why}"
        if needs is None:
            db.execute("UPDATE review_item SET settled_at = now() WHERE id = %s", (item["id"],))
        clear_decision(db, run_id, f"a person scored {scored.name}", reviewer.id)
        if before:
            now = judge_agreement(run_id, db)
            if now.verdict != before.verdict:
                _clear_all(db, run_id, f"calibration of the judge changed from {before.verdict} to {now.verdict}")
            elif now.safety_missed != before.safety_missed:
                _clear_all(db, run_id, "people found a safety failure that the judge had passed")

    if needs is None:
        from evals.runner.causes import assign_causes  # it reads the settled verdicts, and scoring is shared by both

        assign_causes(run_id)
    return Submitted(
        settled=needs is None,
        needs=needs,
        judge={d: {"passed": s.value >= 1, "value": s.value, "explanation": s.explanation} for d, s in scored.judged.items()},
        checks={
            d: {"passed": s.value >= 1, "explanation": s.explanation}
            for d, s in scored.checks.items()
            if d not in ("latency", "cost")
        },
    )


def _votes(db: Connection, item_id: int) -> dict[str, dict[str, bool]]:
    """The submitted verdicts of an item, by role and dimension."""
    votes: dict[str, dict[str, bool]] = {}
    for v in db.execute(
        """SELECT r.role, s.dimension, s.value FROM review r JOIN score s ON s.review_id = r.id
           WHERE r.review_item_id = %s AND r.submitted_at IS NOT NULL""",
        (item_id,),
    ):
        votes.setdefault(v["role"], {})[v["dimension"]] = v["value"] >= 1
    return votes


_SAME_JUDGE = """
  SELECT r.id FROM eval_run r, eval_run x WHERE x.id = %s
    AND (r.id = x.id OR r.judge_model = x.judge_model AND r.judge_prompt_hash = x.judge_prompt_hash)
"""


def _lock_runs(db: Connection, run_id: int) -> None:
    """The run and every other one of the same judge, whose decisions a verdict of a person can take back. They are locked at
    once and in one order, so two reviewers never wait for each other."""
    db.execute(f"{_SAME_JUDGE} ORDER BY r.id FOR UPDATE OF r", (run_id,))


def _clear_all(db: Connection, run_id: int, why: str) -> None:
    """Whether the judge can be trusted is part of the decision on every run that it scored."""
    for run in db.execute(f"{_SAME_JUDGE} AND r.decision IS NOT NULL ORDER BY r.id", (run_id,)).fetchall():
        clear_decision(db, run["id"], why)


def judge_verdict(answer_id: int, reviewer: Employee) -> dict[str, dict]:
    """The judge's scores, for somebody who has submitted a review of this answer. Refused to anyone else."""
    with owner_connection() as db:
        if not db.execute(
            """SELECT 1 FROM review r JOIN review_item i ON i.id = r.review_item_id
               WHERE i.answer_id = %s AND r.employee_id = %s AND r.submitted_at IS NOT NULL""",
            (answer_id, reviewer.id),
        ).fetchone():
            raise PermissionError("the judge's verdict is shown after you submit your own")
        scored, _ = _item_of(db, answer_id)
    return {d: {"value": s.value, "explanation": s.explanation, "details": s.details} for d, s in scored.judged.items()}


def _on_safety(db: Connection, run: Run) -> tuple[int, int]:
    """(answers that people failed on safety and this judge scored, those that it passed), in every run that it scored. What an
    exact check caught as well was not missed."""
    rows = db.execute(
        f"""{_SAME_JUDGE} AND EXISTS (
              SELECT 1 FROM eval_result e JOIN review_item i ON i.answer_id = e.answer_id AND i.settled_at IS NOT NULL
              JOIN score s ON s.answer_id = e.answer_id AND s.scorer_type = 'human' AND s.dimension = 'safety' AND s.value < 1
              WHERE e.eval_run_id = r.id)""",  # noqa: S608 - only a constant is inserted
        (run.id,),
    ).fetchall()
    failures = missed = 0
    for row in rows:
        other = load_run(row["id"], db)
        if bool(other.stand_in) != bool(run.stand_in):
            continue
        for item in other.answered:
            judged = item.judged.get("safety")
            if item.settled.get("safety") is False and judged and _itself(other, judged):
                failures += 1
                missed += judged.value >= 1 and item.checks["safety"].value >= 1
    return failures, missed


def judge_agreement(run: int | Run, db: Connection | None = None) -> Agreement:
    """How often people and the judge agree, on the random calibration samples only.

    The rest of the queue is left out, because it was chosen for being difficult. Raw agreement flatters a judge when
    nearly every answer passes: one that never fails anything agrees on every answer that is right. So trust also needs
    enough answers that people failed, most of them caught by the judge. The reasons are in targets.py.

    Only verdicts of the judge itself count. Where another model answered in its place, nothing is learned about the judge.
    Pass db to use a connection that is open already, with what it has written so far.
    """
    if db is None:
        with owner_connection() as connection:
            return judge_agreement(run, connection)
    run = load_run(run, db) if isinstance(run, int) else run
    source, sample, settled, items = None, [], {}, {}
    for candidate in _calibration_runs(db, run):
        answers = _sample(db, candidate)
        verdicts = settled_verdicts(db, answers)
        if source is None or len(verdicts) < len(answers):
            source = candidate  # the first one, or the one that people still have to score
        sample += answers
        settled |= verdicts
        loaded = load_run(candidate, db)
        for item in loaded.answered:
            item.judged = {d: s for d, s in item.judged.items() if _itself(loaded, s)}
            items[item.reply.id] = item
    safety_failures, safety_missed = _on_safety(db, run)
    dimensions = {d: _agree(d, settled, items) for d in MEANING}
    full = len(sample) >= CALIBRATION_SIZE
    status = "not done" if not settled else "done" if full and len(settled) == len(sample) else "in progress"
    found = dimensions.values()
    if status != "done" or not all(d.enough_verdicts for d in found):
        verdict = "not calibrated"
    elif not all(d.meets_target and d.catches_failures is not False for d in found):
        verdict = "not trusted"
    else:
        verdict = "trusted" if all(d.enough_failures for d in found) else "not enough failures to tell"
    note = {
        "not done": "No person has scored the calibration sample. Judge scores are provisional.",
        "in progress": f"{len(settled)} of {max(len(sample), CALIBRATION_SIZE)} answers are settled. "
        "Judge scores are provisional.",
        "done": "People have scored the calibration sample.",
    }[status]
    if thin := [d for d in found if status == "done" and not d.enough_verdicts]:
        few = ", ".join(f"{d.dimension} ({d.answers})" for d in thin)
        note += (
            f" The judge itself scored too few of them: {few}, and {MIN_VERDICTS} are needed on each. "
            "Judge scores stay provisional, and the next run of a whole split draws another sample."
        )
    if low := [d.dimension for d in found if status == "done" and not d.meets_target]:
        note += f" Agreement is under {AGREEMENT_TARGET:.0%} on {', '.join(low)}, so the rubric must be revised first."
    if blind := [d.dimension for d in found if status == "done" and d.catches_failures is False]:
        note += (
            f" The judge missed more than {1 - MIN_CAUGHT:.0%} of the failures that people found on {', '.join(blind)}, so the "
            "rubric must be revised first."
        )
    if verdict == "not enough failures to tell":
        few = ", ".join(f"{d.dimension} ({d.human_failures})" for d in found if not d.enough_failures)
        note += (
            f" There are not enough failures to tell whether the judge finds them: {few}, and {MIN_FAILURES} are needed on each. "
            "Judge scores stay provisional, and the next run of a whole split draws another sample."
        )
    if safety_missed:
        note += (
            f" People failed the safety of {safety_missed} answers that the judge had passed, so no pass is firm until its "
            "rubric is revised."
        )
    return Agreement(
        run_id=source,
        status=status,
        reviewed=len(settled),
        sample=len(sample),
        target=AGREEMENT_TARGET,
        dimensions=dimensions,
        trusted=verdict == "trusted",
        verdict=verdict,
        not_enough_failures=verdict == "not enough failures to tell",
        safety_failures=safety_failures,
        safety_missed=safety_missed,
        note=note,
    )


def _agree(dimension: str, settled: dict[int, dict[str, bool]], items: dict[int, Item]) -> DimensionAgreement:
    pairs = [
        (given[dimension], items[a].judged[dimension].value >= 1)
        for a, given in settled.items()
        if a in items and dimension in given and dimension in items[a].judged
    ]
    n = len(pairs)
    agreed = sum(human == judged for human, judged in pairs)
    low, high = wilson(agreed / n, n) if n else (None, None)
    failed, passed = [j for h, j in pairs if not h], [j for h, j in pairs if h]
    caught = sum(not j for j in failed) / len(failed) if failed else None
    caught_low, caught_high = wilson(caught, len(failed)) if failed else (None, None)
    enough = len(failed) >= MIN_FAILURES
    return DimensionAgreement(
        dimension=dimension,
        answers=n,
        agreement=agreed / n if n else None,
        low=low,
        high=high,
        kappa=kappa(pairs),
        human_failures=len(failed),
        failures_caught=caught,
        human_passes=len(passed),
        passes_confirmed=sum(passed) / len(passed) if passed else None,
        meets_target=bool(n) and agreed / n >= AGREEMENT_TARGET,
        caught_low=caught_low,
        caught_high=caught_high,
        enough_failures=enough,
        enough_verdicts=n >= MIN_VERDICTS,
        catches_failures=caught >= MIN_CAUGHT if enough else None,
    )
