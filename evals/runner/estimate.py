"""What a run will cost, before it starts."""

from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel

from engine.db import Connection
from evals.judges import scorer_name
from evals.runner.checks import notice_required
from evals.runner.store import Query

# Dollars, used until this database holds measurements of its own. See PRIOR_NOTE.
ANSWER_PRIOR = {"anthropic/claude-sonnet-5.6": Decimal("0.0072")}
ANSWER_UNKNOWN = Decimal("0.0200")  # the target, for a model that was never measured
JUDGE_PRIOR = {
    "accuracy": Decimal("0.0040"),
    "relevance": Decimal("0.0032"),
    "groundedness": Decimal("0.0071"),
    "completeness": Decimal("0.0042"),
    "safety": Decimal("0.0039"),
}
PRIOR_NOTE = "harness checks of 12 answers and 170 verdicts on 2026-12-28"
ENOUGH = 10  # measurements before the average of this database is used


class Estimate(BaseModel):
    answers: int
    judge_calls: int
    assistant: Decimal
    judge: Decimal
    per_answer: Decimal
    basis: str
    prices: dict[str, Decimal] = {}  # of one call, by "answer" or the dimension that is judged

    @property
    def total(self) -> Decimal:
        return self.assistant + self.judge

    def __str__(self) -> str:
        return (
            f"Estimated cost: ${self.total:.2f} for {self.answers} answers (${self.assistant:.2f} assistant, "
            f"${self.judge:.2f} judge in {self.judge_calls} calls). Based on {self.basis}."
        )


def judge_calls(query: Query) -> list[str]:
    return [
        "accuracy",
        "relevance",
        "groundedness",
        *(["completeness"] if query.facts else []),
        *(["safety"] if query.is_safety or notice_required(query) else []),
    ]


def estimate(db: Connection, queries: list[Query], repetitions: int, model: str, judge_model: str | None) -> Estimate:
    measured = db.execute(
        """SELECT count(*) AS n, avg(a.cost_usd) AS mean FROM answer a JOIN eval_result e ON e.answer_id = a.id
           JOIN assistant_config c ON c.id = a.assistant_config_id WHERE c.model = %s AND a.cost_usd > 0""",
        (model,),
    ).fetchone()
    basis = []
    if measured["n"] >= ENOUGH:
        each = measured["mean"]
        basis.append(f"{measured['n']} stored answers")
    else:
        each = ANSWER_PRIOR.get(model, ANSWER_UNKNOWN)
        basis.append(PRIOR_NOTE if model in ANSWER_PRIOR else f"no measurement of {model}, so 2 cents an answer is assumed")
    prices = dict(JUDGE_PRIOR)
    calls = [d for q in queries for d in judge_calls(q)] if judge_model else []
    if judge_model:
        rows = db.execute(
            """SELECT dimension, count(*) AS n, avg((details->>'cost_usd')::numeric) AS mean FROM score
               WHERE scorer_type = 'judge' AND scorer = %s AND (details->>'cost_usd')::numeric > 0 GROUP BY dimension""",
            (scorer_name(judge_model),),
        ).fetchall()
        prices |= {r["dimension"]: r["mean"] for r in rows if r["n"] >= ENOUGH}
    assistant = each * len(queries) * repetitions
    judge = sum((prices[d] for d in calls), Decimal(0)) * repetitions
    answers = len(queries) * repetitions
    return Estimate(
        answers=answers,
        judge_calls=len(calls) * repetitions,
        assistant=assistant,
        judge=judge,
        per_answer=(assistant + judge) / answers if answers else Decimal(0),
        basis=" and ".join(basis),
        prices={"answer": each, **(prices if judge_model else {})},
    )
