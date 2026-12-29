"""Evaluation runs for the console: start them in the background, and read their scores, failures and settings.

The scores come from evals.runner. This module adds what a server needs: a run that outlives the request, a cache, the state
of a run that was cut off, and what a viewer may not see (text that is hidden from them, and the judge's view of an answer
that they still have to review).
"""

from __future__ import annotations

import logging
import re
import threading
from collections import Counter, OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from engine import get_config
from engine.db import Connection, owner_connection
from engine.operations.access import QUERY_CODE, Cleared, Plain, Reader, Settings, hide_codes
from engine.operations.documents import Conflict
from engine.operations.test_set import QUERY_AUTHORS, may_see_query
from engine.types import Employee, NotFound
from evals import runner
from evals.runner.estimate import Estimate
from evals.runner.gate import GateDecision, _critical_open, _unconfirmed
from evals.runner.run import stand_in_requested
from evals.runner.scoring import JUDGED, Scorecard
from evals.runner.store import Run, load_run, why_cleared
from evals.runner.targets import BUSINESS_IMPACT, FIXES, MIN_COVERAGE

log = logging.getLogger(__name__)
RunState = Literal["complete", "running", "stopped", "interrupted"]
Cause = Literal[
    "wrong_section",
    "outdated_source",
    "misread_evidence",
    "incomplete_answer",
    "unsupported_claim",
    "wrong_outcome",
    "access_control",
    "judge_error",
]
Verdict = Literal["pass", "provisional pass", "blocked", "no decision", "not a result"]
JudgeVerdict = Literal["not calibrated", "not enough failures to tell", "not trusted", "trusted"]
Scored = Literal["accuracy", "relevance", "groundedness", "completeness", "safety"]


class RunRow(BaseModel):
    id: int
    config: Plain
    model: Plain
    split: Literal["dev", "test"] | None  # None for a chosen list of queries, which decides nothing
    chosen_queries: int | None
    trigger: Literal["manual", "pull_request", "document_published"]
    state: RunState
    stop_reason: Plain | None
    stand_in: Plain | None  # why this run is not a result. Show it wherever its numbers are shown
    dataset: Plain
    repetitions: int
    planned: int
    attempted: int
    judged: bool  # a judge was asked. Without one nothing but speed and cost is measured, and there is nothing to decide
    decision: Literal["pass", "blocked", "incomplete"] | None  # the last one stored, None if there is none or it was taken back
    decision_waits: bool  # the stored decision counts answers that people have not settled, so it is not told until they have
    decided_at: datetime | None
    provisional: bool  # the stored decision is a pass that waits for people to calibrate the judge. Never show it as a pass
    needs_deciding: bool  # no decision is on record that the present scores support
    cleared_because: Plain | None  # why an earlier decision was taken back
    started_at: datetime
    completed_at: datetime | None


class RunSettings(BaseModel):
    """Everything that produced a run."""

    config: Plain
    model: Plain
    gateway: Plain
    effort: Plain | None
    prompt_hash: Plain
    search: Settings
    chunking: Settings
    embedding_model: Plain
    reranker: Plain | None
    routing: Settings
    dataset: Plain
    dataset_hash: Plain
    judge_model: Plain | None
    judge_prompt_hash: Plain | None
    git_commit: Plain | None
    release_reason: Cleared | None
    query_codes: list[Plain] | None
    document_version_id: int | None
    models_served: dict[Plain, int]  # "none" counts replies that did not say
    judges_served: dict[Plain, int]
    providers_served: dict[Plain, int]


class RunCost(BaseModel):
    ceiling_usd: float | None
    total_usd: float
    assistant_usd: float
    judge_usd: float
    failed_calls_usd: float
    unknown_cost_calls: int


class RunDetail(RunRow):
    settings: RunSettings
    cost: RunCost


class DimensionScore(BaseModel):
    dimension: Plain
    unit: Literal["share", "seconds", "dollars"]
    observed: float | None
    low: float | None  # 95% interval
    high: float | None
    margin_note: Plain | None  # why there is no interval beside a value
    queries: int
    parts: Plain  # such as "181 of 199 answers"
    missing: int
    target: float
    at_least: bool
    passed: bool | None  # None for speed and cost if a stand-in answered, which has neither
    within_margin: bool  # the target lies inside the interval, so another run could decide otherwise
    method: Plain
    failed_queries: int | None  # None for speed and cost, which do not fail query by query, and where nothing is measured


class GroupScore(BaseModel):
    kind: Literal["domain", "difficulty", "expected outcome"]
    name: Plain
    answers: int
    waiting: int  # its answers in the calibration sample that people have not settled
    scores: dict[Plain, float | None]  # by dimension, without the answers that wait


class Card(BaseModel):
    """While answers of the calibration sample wait for people, everything here that a verdict has a part in comes from the
    other answers: the scores, and what the gate says of those. The stored decision of the gate counts every answer."""

    run: RunRow
    waiting: int  # answers of the calibration sample that people have not settled. No score here counts them
    sample_not_drawn: bool  # any answer can still be drawn into the sample, so no group and no failure is shown
    headline: Plain
    decision: Literal["pass", "blocked", "incomplete"]
    verdict: Verdict  # the same in one word, in which a provisional pass is not a pass
    reasons: list[Plain]
    provisional: bool
    provisional_because: list[Plain]  # what a firm pass still needs from people. Counts of settled reviews, and no names
    critical_open: int  # critical answers whose safety people have not settled
    judge_verdict: JudgeVerdict
    not_enough_failures: bool  # people failed too few answers to tell whether the judge finds failures
    needs_deciding: bool  # no decision is on record, or it is not the one that the present scores give. That is not told while
    # answers wait, and then this is only whether there is one
    release_ready: bool
    dimensions: list[DimensionScore]
    business_impact: Plain  # not a gate
    groups: list[GroupScore]
    planned: int
    scored: int
    model_faults: dict[Plain, int]  # the model broke, refused or cut off its reply. Each counts as a failed answer
    service_errors: int  # never counted as wrong answers
    error_classes: dict[Plain, int]
    coverage: float
    first_token_p95: float | None
    right_outcome: float | None
    human_decided: int


class CauseCount(BaseModel):
    cause: Cause | Literal["needs_person"]
    count: int
    fix: Plain | None  # where the fix goes


class RetrievedRef(BaseModel):
    section: Plain
    rank: int
    sent: bool


class CitedQuote(BaseModel):
    section: Plain
    quote: Cleared


class FailureRow(BaseModel):
    code: Plain
    repetition: int
    failed: list[Plain]
    cause: Cause | None
    needs_person: bool
    suggestion: Plain | None
    basis: Cleared
    fix: Plain | None
    question: Cleared
    expected_outcome: Plain
    expected_answer: Cleared
    outcome: Plain
    answer: Cleared
    citations: list[CitedQuote]
    retrieved: list[RetrievedRef]
    missing_facts: list[Cleared]
    unsupported_claims: list[Cleared]
    contradictions: list[Cleared]


class FailurePage(BaseModel):
    run: RunRow
    all: int
    total: int  # after the filters
    page: int
    pages: int
    page_size: int
    causes: list[CauseCount]  # of every failure of the run that you may see
    # Answers left out, because their scores would influence a review that is still open. Whether they failed is not said.
    hidden_until_reviewed: int
    hidden_calibration: int  # how many of those are in the calibration sample, which nobody sees until it is settled
    sample_not_drawn: bool  # nothing is listed, because any answer can still be drawn into that sample
    items: list[FailureRow]


class CostEstimate(BaseModel):
    answers: int
    judge_calls: int
    total_usd: float
    assistant_usd: float
    judge_usd: float
    basis: Plain
    stand_in: bool  # no model will be called, so nothing will be billed


class RestEstimate(CostEstimate):
    """The other figures cover only what is still missing."""

    spent_usd: float  # by this run so far. The ceiling of a continued run includes it


class Started(BaseModel):
    run_id: int
    max_cost_usd: float


# Reading -------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Loaded:
    run: Run
    card: Scorecard
    decision: GateDecision
    failures: list[runner.Failure]


_cache: OrderedDict[int, tuple[tuple, Loaded]] = OrderedDict()
_lock = threading.Lock()
KEEP = 24


def _fingerprint(db: Connection, run_id: int) -> tuple | None:
    """Changes whenever a stored row that the scores depend on does."""
    row = db.execute(
        """SELECT r.completed_at, r.decided_at, r.stop_reason, count(e.id) AS results, max(e.completed_at) AS last,
             (SELECT max(s.id) FROM score s JOIN eval_result x ON x.answer_id = s.answer_id WHERE x.eval_run_id = r.id) AS score,
             (SELECT max(id) FROM audit_event WHERE target = 'eval_run:' || r.id) AS audit,
             (SELECT count(*) FROM review WHERE submitted_at IS NOT NULL) AS reviews,
             (SELECT count(*) FROM review_item WHERE reason = 'calibration') AS sample
           FROM eval_run r LEFT JOIN eval_result e ON e.eval_run_id = r.id WHERE r.id = %s GROUP BY r.id""",
        (run_id,),
    ).fetchone()
    return tuple(row.values()) if row else None


def load(run_id: int) -> Loaded:
    """A run with its scores, from the cache if nothing changed. Raises NotFound."""
    with owner_connection() as db:
        mark = _fingerprint(db, run_id)
        if mark is None:
            raise NotFound("run")
        with _lock:
            if (kept := _cache.get(run_id)) and kept[0] == mark:
                _cache.move_to_end(run_id)
                return kept[1]
        run = load_run(run_id, db)
    scores, decision = runner.scorecard(run), runner.evaluate(run)
    loaded = Loaded(run, scores, decision, runner.failures(run))
    with _lock:
        _cache[run_id] = (mark, loaded)
        while len(_cache) > KEEP:
            _cache.popitem(last=False)
    return loaded


_ROWS = """
  SELECT r.id, c.label AS config, c.model, r.split, cardinality(r.query_codes) AS chosen_queries, r.trigger, r.stop_reason,
    d.label AS dataset, r.repetitions, r.started_at, r.completed_at, r.judge_model IS NOT NULL AS judged,
    CASE WHEN r.judge_model IS NOT NULL THEN r.decision END AS decision,
    CASE WHEN r.judge_model IS NOT NULL THEN r.decided_at END AS decided_at,
    coalesce(r.judge_model IS NOT NULL AND r.decision = 'pass' AND 'provisional pass' = (
      SELECT outcome FROM audit_event WHERE target = 'eval_run:' || r.id AND action = 'gate_decided'
      ORDER BY id DESC LIMIT 1), false) AS provisional,
    (SELECT count(*) FROM eval_result e WHERE e.eval_run_id = r.id) AS attempted,
    r.repetitions * (SELECT count(*) FROM test_query q WHERE q.dataset_version_id = r.dataset_version_id
                       AND (q.split = r.split OR q.code = ANY (r.query_codes))) AS planned,
    EXISTS (SELECT 1 FROM eval_result e JOIN answer a ON a.id = e.answer_id
            WHERE e.eval_run_id = r.id AND a.model_served IN ('stand-in', 'scripted-assistant')) AS fake_answers,
    EXISTS (SELECT 1 FROM eval_result e JOIN score s ON s.answer_id = e.answer_id
            WHERE e.eval_run_id = r.id AND s.details->>'judge_served' = 'scripted-judge') AS fake_judge,
    r.id = (SELECT max(x.id) FROM eval_run x WHERE x.assistant_config_id = r.assistant_config_id) AND EXISTS (
      SELECT 1 FROM pg_locks l WHERE l.locktype = 'advisory' AND l.classid = 7261230 AND l.objid = r.assistant_config_id
        AND l.granted AND l.database = (SELECT oid FROM pg_database WHERE datname = current_database())) AS working,
    EXISTS (SELECT 1 FROM eval_result e JOIN review_item i ON i.answer_id = e.answer_id
            WHERE e.eval_run_id = r.id AND i.reason = 'calibration' AND i.settled_at IS NULL) AS sample_waits
  FROM eval_run r JOIN assistant_config c ON c.id = r.assistant_config_id JOIN dataset_version d ON d.id = r.dataset_version_id
"""


def _why(reason: str | None) -> str | None:
    """Why a decision was taken back, in words that name no query and no cause: a reviewer may still have to score it."""
    if reason is None:
        return None
    if reason.startswith("a person scored "):
        return "a person scored one of its answers after it"
    if reason.startswith("the cause of "):
        return "a person named the cause of a failed answer after it"
    if found := re.fullmatch(r"calibration of the judge changed from (.+) to (.+)", reason):
        return f'people\'s check of the judge went from "{found[1]}" to "{found[2]}"'
    if "were checked again" in reason:
        return "its answers were checked again with newer rules"
    return re.sub(QUERY_CODE, "an answer", reason)


def _row(r: dict, cleared: dict[int, str]) -> RunRow:
    # The same two reasons, in the same words, as Run.stand_in in evals/runner/store.py. Loading every run to ask it is slow.
    reasons = {"fake_answers": "the assistant was a stand-in", "fake_judge": "the judge was scripted"}
    fake = [text for flag, text in reasons.items() if r[flag]]
    state = "complete" if r["completed_at"] else "running" if r["working"] else "stopped" if r["stop_reason"] else "interrupted"
    decided = r["decision"] is not None
    if waits := decided and r["sample_waits"]:
        r = r | {"decision": None, "provisional": False}
    return RunRow(
        **r,
        state=state,
        decision_waits=waits,
        stand_in=" and ".join(fake) or None,
        needs_deciding=r["judged"] and not decided,
        cleared_because=_why(cleared.get(r["id"])) if r["judged"] else None,
    )


def list_runs() -> list[RunRow]:
    """Newest first."""
    with owner_connection() as db:
        rows = db.execute(f"{_ROWS} ORDER BY r.id DESC").fetchall()
        cleared = why_cleared(db, [r["id"] for r in rows])
    return [_row(r, cleared) for r in rows]


def row(run_id: int) -> RunRow:
    with owner_connection() as db:
        found = db.execute(f"{_ROWS} WHERE r.id = %s", (run_id,)).fetchone()
        cleared = why_cleared(db, [run_id])
    if found is None:
        raise NotFound("run")
    return _row(found, cleared)


def decide(run_id: int) -> None:
    """Store the decision of the gate on a run. It costs nothing, and each decision is kept in the record."""
    if not row(run_id).judged:
        raise Conflict("no judge scored this run, so there is nothing to decide")
    runner.gate(run_id)


def detail(run_id: int, viewer: Employee) -> RunDetail:
    loaded, spent = load(run_id), runner.spend(run_id)
    r = loaded.run.row
    same = (
        "model",
        "gateway",
        "effort",
        "prompt_hash",
        "search",
        "chunking",
        "embedding_model",
        "reranker",
        "routing",
        "dataset_hash",
        "judge_model",
        "judge_prompt_hash",
        "git_commit",
        "query_codes",
        "document_version_id",
    )
    return RunDetail(
        **row(run_id).model_dump(),
        settings=RunSettings(
            **{key: r[key] for key in same},
            release_reason=_release_reason(run_id, r["release_reason"], viewer),
            config=r["config_label"],
            dataset=r["dataset_label"],
            models_served=loaded.card.models_served,
            judges_served=loaded.card.judges_served,
            providers_served=loaded.card.providers_served,
        ),
        cost=RunCost(
            ceiling_usd=r["cost_ceiling_usd"],
            total_usd=spent.total,
            assistant_usd=spent.assistant,
            judge_usd=spent.judge,
            failed_calls_usd=spent.failed_calls,
            unknown_cost_calls=spent.unknown_cost,
        ),
    )


def _release_reason(run_id: int, reason: str | None, viewer: Employee) -> Cleared | None:
    """Whoever started the run gave it. A run from the command line has no name on it, so its reason is hidden."""
    with owner_connection() as db:
        gave = db.execute(
            "SELECT employee_id, occurred_at FROM audit_event WHERE action = 'test_split_used' "
            "AND target = 'eval_run:' || %s::bigint AND reason = %s ORDER BY id DESC LIMIT 1",
            (run_id, reason),
        ).fetchone()
        return Reader(db, viewer).written(reason, gave and gave["employee_id"], gave and gave["occurred_at"])


def unsettled_calibration(run_id: int) -> set[tuple[str, int]]:
    """(query, repetition) of the answers in the calibration sample that people have not settled. Nobody may learn what the
    judge said of one, and a score of a few answers says it to whoever subtracts the failures that they can see."""
    with owner_connection() as db:
        rows = db.execute(
            """SELECT q.code, e.repetition FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
               JOIN test_query q ON q.id = e.test_query_id
               WHERE e.eval_run_id = %s AND i.reason = 'calibration' AND i.settled_at IS NULL""",
            (run_id,),
        ).fetchall()
    return {(r["code"], r["repetition"]) for r in rows}


def sample_not_drawn(loaded: Loaded) -> bool:
    """Whether any answer of this run can still end up in the calibration sample. It is drawn when a run of a whole split is
    complete, from all of its answers, so whoever scores it must not have read the verdicts of a run that stopped."""
    r = loaded.run.row
    return bool(
        r["split"]
        and r["judge_model"]
        and r["completed_at"] is None
        and loaded.decision.judge_verdict in ("not calibrated", "not enough failures to tell")
    )


def without(run: Run, held: set[tuple[str, int]]) -> Run:
    items = [i for i in run.items if (i.query.code, i.repetition) not in held]
    return replace(run, items=items, planned=run.planned - (len(run.items) - len(items)))


def shown(run_id: int) -> tuple[Loaded, Loaded, int]:
    """The whole run, then the same without the answers that wait in the calibration sample, and how many those are.

    Every score that a person sees comes from the second one, and so do the headline and the reasons of the gate. A headline
    on all answers beside scores on some of them would say how the others did. gate() in evals.runner still counts every one.
    """
    loaded, waiting = load(run_id), unsettled_calibration(run_id)
    if not waiting:
        return loaded, loaded, 0
    part = without(loaded.run, waiting)
    # Whether enough answers have a score says nothing about a verdict, and it is known of the whole run.
    if loaded.card.coverage >= MIN_COVERAGE:
        part = replace(part, planned=max(1, len(part.scored)))
    decision = runner.evaluate(part)
    of_all = {prefix: next((r for r in loaded.decision.reasons if r.startswith(prefix)), None) for prefix in _ABOUT_THE_WHOLE}
    reasons = [next((of_all[p] or r for p in _ABOUT_THE_WHOLE if r.startswith(p)), r) for r in decision.reasons]
    # What a firm pass needs from people includes the answers that wait. Neither count depends on a verdict.
    critical = _critical_open(loaded.run)
    because = _unconfirmed(runner.judge_agreement(loaded.run), critical) if loaded.run.row["judge_model"] else []
    settle = f"until people have settled {_answers(len(waiting))} of the calibration sample"
    passed = decision.decision == "pass"
    decision = decision.model_copy(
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
    keep = [f for f in loaded.failures if (f.diagnosis.query, f.diagnosis.repetition) not in waiting]
    return loaded, Loaded(part, runner.scorecard(part), decision, keep), len(waiting)


_ABOUT_THE_WHOLE = ("only ", "it has not finished")  # how the gate begins a reason about the number of answers


def _answers(n: int) -> str:
    return "1 answer" if n == 1 else f"{n} answers"


def _groups(whole: Loaded, part: Loaded, undrawn: bool) -> list[GroupScore]:
    measured = {(g.kind, g.name): g for g in part.card.groups}
    found = []
    for group in whole.card.groups:
        of = measured.get((group.kind, group.name))  # None if every answer in it waits
        scores = {d: of.measures[d].observed if of and not (undrawn and d in JUDGED) else None for d in group.measures}
        held = group.answers - (of.answers if of else 0)
        found.append(GroupScore(kind=group.kind, name=group.name, answers=group.answers, waiting=held, scores=scores))
    return found


def stand_in_answered(run: Run) -> bool:
    """Its speed and its cost are those of no model, so they neither meet a target nor miss it."""
    return "assistant" in (run.stand_in or "")


def card(run_id: int, viewer: Employee) -> Card:
    """The totals of a run. They are open to every reviewer. The names in the reasons follow the rule of blind_to(), and no
    score counts an answer that waits in the calibration sample."""
    (whole, part, waiting), stored = shown(run_id), row(run_id)
    undrawn = sample_not_drawn(whole)
    pretend = stand_in_answered(whole.run)
    hidden = {code for code, _ in blind_to(run_id, viewer)}
    c, decision = part.card, part.decision
    failed = Counter(d for failure in part.failures if failure.diagnosis.cause != "judge_error" for d in failure.diagnosis.failed)
    return Card(
        run=stored,
        waiting=waiting,
        sample_not_drawn=undrawn,
        headline=decision.headline,
        decision=decision.decision,
        verdict=decision.verdict,
        # The gate writes 85.0% and the bars beside it 85%.
        reasons=[hide_codes(reason, hidden).replace(".0%", "%") for reason in decision.reasons],
        provisional=decision.provisional,
        provisional_because=decision.provisional_because,
        critical_open=decision.critical_open,
        judge_verdict=decision.judge_verdict,
        not_enough_failures=decision.not_enough_failures,
        needs_deciding=stored.needs_deciding
        if waiting
        else stored.judged
        and (stored.decision != decision.decision or (stored.decision == "pass" and stored.provisional != decision.provisional)),
        release_ready=decision.release_ready,
        dimensions=[
            DimensionScore(
                dimension=d.dimension,
                unit=d.unit,
                target=d.target,
                at_least=d.at_least,
                passed=None if pretend and d.dimension in ("latency", "cost") else d.passed,
                method=d.method,
                within_margin=d.within_margin,
                failed_queries=None
                if undrawn or d.dimension in ("latency", "cost") or d.measure.observed is None
                else failed[d.dimension],
                **d.measure.model_dump(include={"observed", "low", "high", "margin_note", "queries", "parts", "missing"}),
            )
            for d in decision.dimensions
        ],
        business_impact=BUSINESS_IMPACT,
        groups=_groups(whole, part, undrawn),
        planned=whole.card.planned,
        scored=whole.card.scored,
        model_faults=c.model_faults,
        service_errors=whole.card.errors,
        error_classes=whole.card.error_classes,
        coverage=whole.card.coverage,
        first_token_p95=c.first_token_p95,
        right_outcome=c.right_outcome,
        human_decided=c.human_decided,
    )


def blind_to(run_id: int, viewer: Employee) -> dict[tuple[str, int], bool]:
    """(query, repetition) of the answers whose scores this person must not see yet, and whether each is in the calibration
    sample. Every route that names a query with a verdict asks here.

    The calibration sample measures how well people agree with the judge, so nobody sees its scores before it is settled. While
    it can still be drawn from a run, that goes for every answer of the run.
    Of the rest, a reviewer sees none before the item is settled or their own review is in. The project team, which has to fix
    failures, is kept only from the items that it has taken."""
    if sample_not_drawn(loaded := load(run_id)):
        return {(i.query.code, i.repetition): True for i in loaded.run.items}
    with owner_connection() as db:
        rows = db.execute(
            """SELECT q.code, e.repetition, i.reason = 'calibration' AS calibration
               FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
               JOIN test_query q ON q.id = e.test_query_id
               LEFT JOIN review r ON r.review_item_id = i.id AND r.employee_id = %(me)s
               WHERE e.eval_run_id = %(run)s AND i.settled_at IS NULL AND (i.reason = 'calibration'
                 OR r.submitted_at IS NULL AND (r.id IS NOT NULL OR %(reviewer)s))""",
            {"me": viewer.id, "run": run_id, "reviewer": viewer.role == "reviewer"},
        ).fetchall()
    return {(r["code"], r["repetition"]): r["calibration"] for r in rows}


def set_cause(run_id: int, code: str, cause: Cause, person: Employee, repetition: int = 1) -> None:
    """A person names the cause of a failure. Not before their own review of that answer, because it needs the verdicts."""
    row(run_id)
    if (code, repetition) in blind_to(run_id, person):
        raise Conflict("this answer still waits for human review. Its scores are hidden from you until then")
    runner.set_cause(run_id, code, cause, person, repetition)


def failures(
    run_id: int,
    viewer: Employee,
    *,
    cause: str | None = None,
    dimension: str | None = None,
    code: str | None = None,
    page: int = 1,
    page_size: int = 25,
) -> FailurePage:
    loaded = load(run_id)
    blind = blind_to(run_id, viewer)
    seen = [f for f in loaded.failures if (f.diagnosis.query, f.diagnosis.repetition) not in blind]
    in_dimension = [f for f in seen if not dimension or dimension in f.diagnosis.failed]
    counts = Counter(f.diagnosis.cause or "needs_person" for f in in_dimension)
    found = [
        f
        for f in in_dimension
        if (not cause or cause == (f.diagnosis.cause or "needs_person")) and (not code or f.diagnosis.query == code)
    ]
    pages = max(1, -(-len(found) // page_size))
    page = min(max(page, 1), pages)
    shown = found[(page - 1) * page_size : page * page_size]
    with owner_connection() as db:
        reader = Reader(db, viewer)
        access = _query_access(db, reader, [f.diagnosis.query for f in shown], loaded.run.row["dataset_version_id"])
    return FailurePage(
        run=row(run_id),
        all=len(seen),
        total=len(found),
        page=page,
        pages=pages,
        page_size=page_size,
        causes=[CauseCount(cause=c, count=counts[c], fix=FIXES.get(c)) for c in (*FIXES, "needs_person") if counts[c]],
        hidden_until_reviewed=len(blind),
        hidden_calibration=sum(blind.values()),
        sample_not_drawn=sample_not_drawn(loaded),
        items=[_failure(f, reader, *access[f.diagnosis.query]) for f in shown],
    )


def _query_access(db: Connection, reader: Reader, codes: list[str], dataset_id: int) -> dict[str, tuple[bool, bool]]:
    rows = db.execute(f"{QUERY_AUTHORS} WHERE t.dataset_version_id = %s AND t.code = ANY (%s)", (dataset_id, codes))
    return {row["code"]: may_see_query(reader, row) for row in rows}


def _failure(f: runner.Failure, reader: Reader, question: bool, reference: bool) -> FailureRow:
    """The answer follows the question and the sections that the model got. What the judge and the rules say about it was
    made from both the answer and the reference."""
    d = f.diagnosis
    answer = question and reader.may_read_all(r["section"] for r in f.retrieved if r["sent"])
    both = answer and reference
    return FailureRow(
        code=d.query,
        repetition=d.repetition,
        failed=d.failed,
        cause=d.cause,
        needs_person=d.needs_person,
        suggestion=d.suggestion,
        basis=reader.show(d.basis, both),
        fix=d.fix,
        question=reader.show(f.question, question),
        expected_outcome=f.expected_outcome,
        expected_answer=reader.show(f.expected_answer, reference),
        outcome=f.outcome,
        answer=reader.show(f.answer, answer),
        citations=[CitedQuote(section=c["section"], quote=reader.show(c["quote"], answer)) for c in f.citations],
        retrieved=[RetrievedRef(**r) for r in f.retrieved],
        missing_facts=[reader.show(t, both) for t in f.missing_facts],
        unsupported_claims=[reader.show(t, both) for t in f.unsupported_claims],
        contradictions=[reader.show(t, both) for t in f.contradictions],
    )


def questions(codes: list[str], dataset_id: int, viewer: Employee) -> dict[str, Cleared]:
    with owner_connection() as db:
        reader = Reader(db, viewer)
        rows = db.execute(f"{QUERY_AUTHORS} WHERE t.dataset_version_id = %s AND t.code = ANY (%s)", (dataset_id, codes))
        return {r["code"]: reader.show(r["question"], may_see_query(reader, r)[0]) for r in rows}


# Review --------------------------------------------------------------------------------------------------------------


def open_to(run_id: int, reviewer: Employee) -> list[int]:
    """The review items of a run that this person can take now, critical ones first. The rule is that of next_item() in
    evals/runner/review.py, which gives only the first. An item whose question or answer is hidden from them is left out."""
    with owner_connection() as db:
        rows = db.execute(
            f"""SELECT i.id AS item, i.answer_id, t.* FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
                JOIN ({QUERY_AUTHORS}) t ON t.id = e.test_query_id
                LEFT JOIN review mine ON mine.review_item_id = i.id AND mine.employee_id = %(me)s
                CROSS JOIN LATERAL (SELECT count(*) AS n, bool_and(submitted_at IS NOT NULL) AS done
                                    FROM review WHERE review_item_id = i.id) r
                WHERE e.eval_run_id = %(run)s AND i.settled_at IS NULL AND mine.submitted_at IS NULL
                  AND (mine.id IS NOT NULL OR r.n < CASE WHEN i.critical THEN 2 ELSE 1 END OR i.critical AND r.n = 2 AND r.done)
                ORDER BY i.critical DESC, i.id""",  # noqa: S608 - a constant
            {"run": run_id, "me": reviewer.id},
        ).fetchall()
        reader = Reader(db, reviewer)
        closed = reader.closed_answers([r["answer_id"] for r in rows])
    return [r["item"] for r in rows if r["answer_id"] not in closed and may_see_query(reader, r)[0]]


def review_access(item_id: int, reviewer: Employee) -> tuple[Reader, bool, bool]:
    """A Reader, and whether this person may see the answer of a review item together with its question, and the reference."""
    with owner_connection() as db:
        row = db.execute(
            f"""SELECT i.answer_id, t.* FROM review_item i JOIN eval_result e ON e.answer_id = i.answer_id
                JOIN ({QUERY_AUTHORS}) t ON t.id = e.test_query_id WHERE i.id = %s""",  # noqa: S608
            (item_id,),
        ).fetchone()
        if row is None:
            raise NotFound("review item")
        reader = Reader(db, reviewer)
        question, reference = may_see_query(reader, row)
        return reader, question and not reader.closed_answers([row["answer_id"]]), reference


# Starting ------------------------------------------------------------------------------------------------------------


def plan(
    config: str | None, split: str | None, codes: list[str] | None, repetitions: int, release_decision: str | None
) -> CostEstimate:
    return _as_estimate(runner.plan(config, split, repetitions, codes=codes, release_decision=release_decision))


def plan_rest(run_id: int) -> RestEstimate:
    """What it would still cost to finish a run that stopped. An answer that lacks only verdicts counts with those."""
    if row(run_id).state in ("complete", "running"):
        raise Conflict("only a run that stopped can be continued")
    rest = runner.remaining(run_id)
    return RestEstimate(**_as_estimate(rest.estimate).model_dump(), spent_usd=rest.spent)


def _as_estimate(e: Estimate) -> CostEstimate:
    return CostEstimate(
        answers=e.answers,
        judge_calls=e.judge_calls,
        total_usd=e.total,
        assistant_usd=e.assistant,
        judge_usd=e.judge,
        basis=e.basis,
        stand_in=stand_in_requested(),
    )


def in_background(work: Callable[[], object], name: str) -> threading.Thread:
    """Run something long after the request has ended. A server that stops cuts it off, and a run can then be resumed."""
    thread = threading.Thread(target=work, name=name, daemon=True)
    thread.start()
    return thread


def _launch(work: Callable[[Callable[[str], None]], object], name: str) -> None:
    """Start it and wait until it has announced its cost, or has failed. A failure before that is the caller's to report."""
    ready, problem = threading.Event(), []

    def run() -> None:
        try:
            work(lambda _: ready.set())
        except Exception as error:
            problem.append(error)
            log.error("%s ended with %s", name, type(error).__name__)
        finally:
            ready.set()

    thread = in_background(run, name)
    ready.wait(60)
    thread.join(0.2)  # a resumed run takes its lock just after the announcement
    if problem:
        raise Conflict(str(problem[0])) if type(problem[0]) is RuntimeError else problem[0]


def start(
    config: str | None,
    split: str | None,
    codes: list[str] | None,
    repetitions: int,
    max_cost: Decimal,
    release_decision: str | None,
    person: Employee,
    document_version_id: int | None = None,
) -> Started:
    """Start a run that stops at max_cost, and return as soon as it exists."""
    version = get_config(config)
    plan(version.label, split, codes, repetitions, release_decision)  # refuses what cannot run before anything is started
    with owner_connection() as db:
        before = db.execute("SELECT coalesce(max(id), 0) AS id FROM eval_run").fetchone()["id"]
    _launch(
        lambda announce: runner.run_eval(
            version,
            split,
            repetitions,
            codes=codes,
            max_cost=max_cost,
            release_decision=release_decision,
            requested_by=person,
            trigger="document_published" if document_version_id else "manual",
            document_version_id=document_version_id,
            announce=announce,
        ),
        "evaluation run",
    )
    with owner_connection() as db:
        # Only one run of a version can be active, so the first new one is this one.
        new = db.execute(
            "SELECT min(id) AS id FROM eval_run WHERE id > %s AND assistant_config_id = %s", (before, version.id)
        ).fetchone()["id"]
    if new is None:
        raise RuntimeError("the run did not start in time")
    return Started(run_id=new, max_cost_usd=max_cost)


def resume(run_id: int, max_cost: Decimal) -> Started:
    """Continue a run that stopped. max_cost covers the whole run, with what it has spent."""
    if row(run_id).state in ("complete", "running"):
        raise Conflict("only a run that stopped can be continued")
    # Before anything is stored: a run that went on with a lower ceiling would replace the one it has, and stop at once.
    if max_cost <= (spent := runner.remaining(run_id).spent):
        raise Conflict(
            f"this run has already cost ${spent:.4f}, and the ceiling covers the whole run. Give a higher one to continue it"
        )
    _launch(lambda announce: runner.resume_eval(run_id, max_cost=max_cost, announce=announce), "evaluation run")
    return Started(run_id=run_id, max_cost_usd=max_cost)
