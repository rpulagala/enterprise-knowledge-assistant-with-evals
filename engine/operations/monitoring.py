"""What live use shows. Evaluation answers and replies of the stand-in are left out of every figure.

One query reads the answers of a period, and each measure is worked out from those rows, so the tiles, the chart, the alerts
and the running cost cannot disagree. Without live answers every value is None and never zero.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from engine.db import Connection, owner_connection
from engine.operations.access import Plain
from engine.operations.runs import CostEstimate
from engine.settings import model_settings
from engine.standin import MODEL as STAND_IN
from evals.judges import JudgeError, Material, judge, scorer_name
from evals.runner.checks import split_notice
from evals.runner.estimate import ENOUGH, JUDGE_PRIOR, PRIOR_NOTE
from evals.runner.run import stand_in_requested
from evals.runner.stats import p95
from evals.runner.store import read_replies
from evals.runner.targets import TARGETS

HOUR = timedelta(hours=1)
SAMPLE_SHARE = 0.05  # docs/evaluation-plan.md, section 5
JUDGE_GUESS = Decimal("0.02")  # held back for each judge call, so that the ceiling is not passed

# A question that no model answered is stored with the model that was asked for. So an outage of a real model counts here, and
# trouble while the stand-in was on does not.
LIVE = f"""
  FROM answer a JOIN question q ON q.id = a.question_id JOIN conversation c ON c.id = q.conversation_id
  WHERE c.surface <> 'eval' AND a.model_served IS DISTINCT FROM '{STAND_IN}'
"""


@dataclass(frozen=True)
class Goal:
    target: float
    at_least: bool
    source: Literal["plan", "starting value"]


# The plan sets the first three. It sets none for feedback and referrals, so an alert on them needs a starting value, which
# the pilot replaces with one measured from its own baseline.
GOALS = {
    "p95_seconds": Goal(TARGETS["latency"].value, False, "plan"),
    "cost_per_question_usd": Goal(TARGETS["cost"].value, False, "plan"),
    "groundedness": Goal(TARGETS["groundedness"].value, True, "plan"),
    "positive_feedback": Goal(0.80, True, "starting value"),
    "referrals": Goal(0.10, False, "starting value"),
}
MeasureName = Literal["questions", "p95_seconds", "positive_feedback", "referrals", "cost_per_question_usd", "groundedness"]
LABELS: dict[MeasureName, tuple[str, str]] = {
    "questions": ("questions", "count"),
    "p95_seconds": ("P95 response time", "seconds"),
    "positive_feedback": ("positive feedback", "share"),
    "referrals": ("sent to a person", "share"),
    "cost_per_question_usd": ("cost per question", "dollars"),
    "groundedness": ("claims supported, live sample", "share"),
}


@dataclass(frozen=True)
class Row:
    question: int
    at: datetime
    seconds: float | None  # None after a service error, which has no answer to wait for
    cost: float | None
    cost_unknown: bool
    helpful: bool | None
    referred: bool
    claims: int
    supported: int


class LiveMeasure(BaseModel):
    name: MeasureName
    label: Plain
    unit: Literal["count", "seconds", "share", "dollars"]
    value: float | None  # None when nothing was measured
    sample: int  # how many questions, ratings or claims stand behind the value
    target: float | None
    at_least: bool | None
    target_source: Literal["plan", "starting value"] | None
    met: bool | None


class Hour(BaseModel):
    start: datetime
    answers: int
    p95_seconds: float | None
    over_target: bool
    complete: bool  # the present hour is not over yet


class Monitoring(BaseModel):
    days: int
    since: datetime
    live: bool  # False until the first live answer, and then every value is None
    measures: list[LiveMeasure]
    service_errors: int
    unknown_cost: int  # answers whose price was never reported
    sampled: int  # answers drawn for the live groundedness check
    sample_share: float
    latency_target: float
    hours: list[Hour]  # the last 24, oldest first


class RunningCost(BaseModel):
    """Measured cost of live use. It is None until there is live use, and the impact model then keeps its assumption."""

    live: bool
    days: int  # the period that was looked at
    first_answer_at: datetime | None
    questions: int
    cost_usd: float | None
    cost_per_question_usd: float | None
    unknown_cost: int
    projected_month_usd: float | None  # 30 days at the pace of the measured days. None for less than one day of use
    evaluation_cost_usd: float  # evaluation in the same period, kept apart because employees did not cause it


def read_rows(db: Connection, since: datetime) -> list[Row]:
    rows = db.execute(
        f"""SELECT a.question_id AS question, a.received_at AS at, a.error_class IS NULL AS worked,
              extract(epoch FROM a.completed_at - a.received_at)::float AS seconds, a.cost_usd::float AS cost,
              a.cost_usd IS NULL AND a.generation_id IS NOT NULL AS cost_unknown,
              (SELECT f.rating = 'helpful' FROM feedback f WHERE f.answer_id = a.id ORDER BY f.id DESC LIMIT 1) AS helpful,
              EXISTS (SELECT 1 FROM escalation e WHERE e.question_id = q.id) AS referred,
              coalesce(g.claims, 0) AS claims, coalesce(g.supported, 0) AS supported
            FROM (SELECT a.*, q.id AS qid {LIVE} AND a.received_at >= %s) a JOIN question q ON q.id = a.qid
            LEFT JOIN LATERAL (
              SELECT (s.details->>'claims')::int AS claims, (s.details->>'supported')::int AS supported FROM score s
              WHERE s.answer_id = a.id AND s.dimension = 'groundedness' AND s.scorer_type = 'judge' ORDER BY s.id DESC LIMIT 1
            ) g ON true
            ORDER BY a.received_at""",  # noqa: S608 - only constants are inserted
        (since,),
    )
    return [
        Row(
            r["question"],
            r["at"],
            r["seconds"] if r["worked"] else None,
            r["cost"],
            r["cost_unknown"],
            r["helpful"],
            r["referred"],
            r["claims"],
            r["supported"],
        )
        for r in rows
    ]


def value_of(name: str, rows: list[Row]) -> tuple[float | None, int]:
    """(value, sample size) of one measure over some answers."""
    if name == "questions":
        count = len({r.question for r in rows})
        return (count or None), count
    if name == "p95_seconds":
        times = [r.seconds for r in rows if r.seconds is not None]
        return (p95(times) if times else None), len(times)
    if name == "cost_per_question_usd":
        costs = [r.cost for r in rows if r.cost is not None]
        questions = len({r.question for r in rows if r.cost is not None})
        return (sum(costs) / questions if questions else None), questions
    if name == "positive_feedback":
        rated = [r.helpful for r in rows if r.helpful is not None]
        return (sum(rated) / len(rated) if rated else None), len(rated)
    if name == "referrals":
        questions = {r.question: r.referred for r in rows}
        return (sum(questions.values()) / len(questions) if questions else None), len(questions)
    claims = sum(r.claims for r in rows)
    return (sum(r.supported for r in rows) / claims if claims else None), claims


def misses(name: str, value: float | None) -> bool:
    goal = GOALS.get(name)
    return bool(goal) and value is not None and (value < goal.target if goal.at_least else value > goal.target)


def _measure(name: MeasureName, rows: list[Row]) -> LiveMeasure:
    value, sample = value_of(name, rows)
    goal, (label, unit) = GOALS.get(name), LABELS[name]
    return LiveMeasure(
        name=name,
        label=label,
        unit=unit,
        value=value,
        sample=sample,
        target=goal and goal.target,
        at_least=goal and goal.at_least,
        target_source=goal and goal.source,
        met=None if goal is None or value is None else not misses(name, value),
    )


def hour_of(moment: datetime) -> datetime:
    return moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)


def monitoring(days: int = 7, now: datetime | None = None) -> Monitoring:
    now = now or datetime.now(UTC)
    since, first = now - timedelta(days=days), hour_of(now) - 23 * HOUR
    with owner_connection() as db:
        everything = read_rows(db, min(since, first))
        extra = db.execute(
            f"""SELECT count(*) FILTER (WHERE a.error_class IS NOT NULL) AS errors,
                  count(*) FILTER (WHERE a.sampled_at IS NOT NULL) AS sampled {LIVE} AND a.received_at >= %s""",
            (since,),
        ).fetchone()
    rows = [r for r in everything if since <= r.at <= now]
    hours = []
    for start in (first + n * HOUR for n in range(24)):
        value, count = value_of("p95_seconds", [r for r in everything if start <= r.at < start + HOUR])
        hours.append(
            Hour(
                start=start,
                answers=count,
                p95_seconds=value,
                over_target=misses("p95_seconds", value),
                complete=start + HOUR <= now,
            )
        )
    return Monitoring(
        days=days,
        since=since,
        live=bool(rows),
        measures=[_measure(name, rows) for name in LABELS],
        service_errors=extra["errors"],
        unknown_cost=sum(r.cost_unknown for r in rows),
        sampled=extra["sampled"],
        sample_share=SAMPLE_SHARE,
        latency_target=GOALS["p95_seconds"].target,
        hours=hours,
    )


def running_cost(days: int = 30, now: datetime | None = None) -> RunningCost:
    now = now or datetime.now(UTC)
    since = now - timedelta(days=days)
    with owner_connection() as db:
        rows = read_rows(db, since)
        spent = db.execute(
            """SELECT coalesce(sum(a.cost_usd), 0)::float + coalesce(sum((
                 SELECT sum((s.details->>'cost_usd')::numeric) FROM score s WHERE s.answer_id = a.id AND s.scorer_type = 'judge'
               )), 0)::float AS cost
               FROM eval_result e JOIN answer a ON a.id = e.answer_id WHERE a.received_at >= %s""",
            (since,),
        ).fetchone()["cost"]
    each, _ = value_of("cost_per_question_usd", rows)
    costs = [r.cost for r in rows if r.cost is not None]
    used = (now - rows[0].at) / timedelta(days=1) if rows else 0
    return RunningCost(
        live=bool(rows),
        days=days,
        first_answer_at=rows[0].at if rows else None,
        questions=len({r.question for r in rows}),
        cost_usd=sum(costs) if costs else None,
        cost_per_question_usd=each,
        unknown_cost=sum(r.cost_unknown for r in rows),
        projected_month_usd=sum(costs) / used * 30 if costs and used >= 1 else None,
        evaluation_cost_usd=spent,
    )


# The live groundedness sample ----------------------------------------------------------------------------------------


def _drawn(answer_id: int) -> bool:
    return random.Random(f"live sample:{answer_id}").random() < SAMPLE_SHARE  # noqa: S311 - a repeatable sample, not a secret


def draw_sample(now: datetime | None = None) -> list[int]:
    """Mark 5% of the live answers of the last week. Returns every marked answer that has no verdict yet. Calls no model."""
    now = now or datetime.now(UTC)
    with owner_connection() as db:
        rows = db.execute(
            f"SELECT a.id {LIVE} AND a.error_class IS NULL AND a.sampled_at IS NULL AND a.received_at >= %s "
            "AND a.completed_at <= %s FOR UPDATE OF a SKIP LOCKED",
            (now - timedelta(days=7), now),
        ).fetchall()
        chosen = [r["id"] for r in rows if _drawn(r["id"])]
        db.execute("UPDATE answer SET sampled_at = %s WHERE id = ANY (%s)", (now, chosen))
        open_ones = db.execute(
            f"""SELECT a.id {LIVE} AND a.sampled_at IS NOT NULL AND NOT EXISTS (
                  SELECT 1 FROM score s WHERE s.answer_id = a.id AND s.dimension = 'groundedness' AND s.scorer_type = 'judge')
                ORDER BY a.id"""  # noqa: S608
        ).fetchall()
    return [r["id"] for r in open_ones]


def estimate_sample(now: datetime | None = None) -> CostEstimate:
    """What draw_sample() and judge_sample() would cost now. Marks nothing and calls no model."""
    now = now or datetime.now(UTC)
    scorer = scorer_name(model_settings().judge)
    with owner_connection() as db:
        rows = db.execute(
            f"""SELECT a.id, a.sampled_at IS NOT NULL AS marked {LIVE} AND a.error_class IS NULL
                  AND (a.sampled_at IS NOT NULL OR a.received_at >= %s) AND NOT EXISTS (
                  SELECT 1 FROM score s WHERE s.answer_id = a.id AND s.dimension = 'groundedness' AND s.scorer_type = 'judge')""",  # noqa: S608
            (now - timedelta(days=7),),
        ).fetchall()
        measured = db.execute(
            """SELECT count(*) AS n, avg((details->>'cost_usd')::numeric) AS mean FROM score
               WHERE scorer_type = 'judge' AND scorer = %s AND dimension = 'groundedness'
                 AND (details->>'cost_usd')::numeric > 0""",
            (scorer,),
        ).fetchone()
    count = sum(r["marked"] or _drawn(r["id"]) for r in rows)
    known = measured["n"] >= ENOUGH
    total = count * (measured["mean"] if known else JUDGE_PRIOR["groundedness"])
    return CostEstimate(
        answers=count,
        judge_calls=count,
        total_usd=total,
        assistant_usd=0,
        judge_usd=total,
        basis=f"{measured['n']} stored verdicts" if known else PRIOR_NOTE,
        stand_in=stand_in_requested(),
    )


def judge_sample(answers: list[int], max_cost: Decimal) -> int:
    """Ask the judge about each sampled answer until the ceiling is near. Costs money. Returns how many got a verdict."""
    if stand_in_requested():
        raise ValueError("the stand-in is on, so there is no judge to ask")
    model, spent, count = model_settings().judge, Decimal(0), 0
    for answer in answers:
        if spent + JUDGE_GUESS > max_cost:
            break
        with owner_connection() as db:
            reply = read_replies(db, [answer])[answer]
            question = db.execute(
                "SELECT q.redacted_text FROM question q JOIN answer a ON a.question_id = q.id WHERE a.id = %s", (answer,)
            ).fetchone()["redacted_text"]
        notice, body, _ = split_notice(reply.text)
        if not body:
            continue
        sections = {c.ref: c.text for c in reply.citations} | ({"safety-notice": notice} if notice else {})
        try:
            verdict = judge(
                "groundedness",
                Material(
                    question=question,
                    reply=body,
                    reference="",
                    expected="",
                    country=reply.country,
                    persona="",
                    notice=notice,
                    citations=tuple((c.ref, c.quote) for c in reply.citations),
                    sections=sections,
                    is_answer=reply.outcome == "answer",
                ),
                model,
            )
        except JudgeError as error:
            spent += error.cost + JUDGE_GUESS * error.unknown
            continue
        spent += Decimal(verdict.details["cost_usd"])
        with owner_connection() as db:
            db.execute(
                """INSERT INTO score (answer_id, dimension, scorer_type, scorer, value, explanation, details)
                   VALUES (%s, 'groundedness', 'judge', %s, %s, %s, %s) ON CONFLICT DO NOTHING""",
                (answer, scorer_name(model), verdict.value, verdict.explanation, Jsonb(verdict.details)),
            )
        count += 1
    return count
