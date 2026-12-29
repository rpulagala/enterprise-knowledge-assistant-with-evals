"""Assistant versions as experiments: what changed, what it measured, and what was decided."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from engine.configs import prompt_hash
from engine.db import owner_connection
from engine.operations import runs
from engine.operations.access import Cleared, Plain, Reader, Settings, hide_codes
from engine.operations.documents import Conflict
from engine.privacy import remove_personal_data
from engine.settings import model_settings
from engine.text import clean
from engine.types import Employee, NotFound
from evals import runner
from evals.runner.checks import safety_relevant
from evals.runner.gate import leaked_text
from evals.runner.held import compare_shown, left_out, without_queries
from evals.runner.targets import TARGETS


class RunLeak(BaseModel):
    run_id: int
    answers: int


class VersionRow(BaseModel):
    label: Plain
    parent: Plain | None
    change_summary: Plain  # this and the prompt come from engine/configs. Nobody can write one here
    model: Plain
    created_at: datetime
    live: bool  # the version that answers employees now
    decision: Literal["accepted", "rejected"] | None
    decision_reason: Cleared | None
    decided_at: datetime | None
    run_id: int | None  # the newest complete run on the whole dev split. The scores below come from it
    stand_in: Plain | None  # why that run is not a result
    accuracy: float | None
    relevance: float | None
    groundedness: float | None
    completeness: float | None
    safety: float | None
    p95_seconds: float | None
    cost_per_question_usd: float | None
    failed_gates: list[Plain]
    gate_verdict: runs.Verdict | None  # of the gate on the scores that are shown. "provisional pass" is not a pass
    judged: bool | None  # False if no judge scored that run, so nothing but speed and cost is measured
    waiting: int  # answers of that run that no score here counts, because people have not settled them in the calibration sample
    leaks: list[RunLeak]  # every run of the version, finished or not, in which answers leaked restricted text. Any blocks it


class VersionSettings(VersionRow):
    """Enough to build the version again on another machine."""

    prompt: Plain
    prompt_hash: Plain
    prompt_intact: bool  # the stored prompt still has the stored hash
    gateway: Plain
    effort: Plain | None
    routing: Settings
    search: Settings
    reranker: Plain | None
    chunking: Settings
    embedding_model: Plain
    dataset: Plain | None  # of the run above
    rebuild_command: Plain


class ModelCost(BaseModel):
    model: Plain
    answers: int  # evaluation answers with a known price
    stopped_answers: int  # how many of them come from a run that did not finish
    cost_per_question_usd: float | None  # None if this model has not been run
    p95_seconds: float | None
    candidate: bool  # listed in config/models.toml
    stand_in: bool  # not a real model, so its price means nothing
    target_usd: float  # of the plan, the same for every model


class Compared(runner.Comparison):
    questions: dict[Plain, Cleared]  # the text of each query that flipped, got less safe or is not known to be safe
    hidden: dict[Plain, int]  # by dimension: flipped queries left out because you still have to review them
    hidden_regressions: int  # the same for safety_regressions
    hidden_unknown: int  # and for safety_unknown
    waiting: int  # queries that are not compared at all, because people have not settled them in the calibration sample
    leaked: int  # answers of run B that leaked restricted text, also of the queries that are not compared. Any blocks the version


_VERSIONS = """
  SELECT c.*, p.label AS parent, b.chunking, b.embedding_model, e.employee_id AS decided_by, e.occurred_at AS reason_at,
    EXISTS (SELECT 1 FROM config_release r WHERE r.assistant_config_id = c.id AND r.retired_at IS NULL) AS live,
    (SELECT max(r.id) FROM eval_run r
     WHERE r.assistant_config_id = c.id AND r.split = 'dev' AND r.completed_at IS NOT NULL) AS run_id
  FROM assistant_config c JOIN index_build b ON b.id = c.index_build_id LEFT JOIN assistant_config p ON p.id = c.parent_id
  LEFT JOIN LATERAL (SELECT employee_id, occurred_at FROM audit_event WHERE action = 'config_decided'
    AND target = 'assistant_config:' || c.label AND reason = c.decision_reason ORDER BY id DESC LIMIT 1) e ON true
"""
_NAMES = {"latency": "p95_seconds", "cost": "cost_per_question_usd"}


def _scores(run_id: int | None) -> dict:
    names = ("accuracy", "relevance", "groundedness", "completeness", "safety", "p95_seconds", "cost_per_question_usd")
    if run_id is None:
        return dict.fromkeys(names) | {"stand_in": None, "failed_gates": [], "gate_verdict": None, "judged": None, "waiting": 0}
    _, loaded, waiting = runs.shown(run_id)
    gates = loaded.decision.dimensions
    return {_NAMES.get(d.dimension, d.dimension): d.measure.observed for d in gates} | {
        "stand_in": loaded.run.stand_in,
        "failed_gates": [
            d.dimension
            for d in gates
            if d.measure.observed is not None
            and not d.passed
            and not (d.dimension in _NAMES and runs.stand_in_answered(loaded.run))
        ],
        "gate_verdict": loaded.decision.verdict,
        "judged": bool(loaded.run.row["judge_model"]),
        "waiting": waiting,
    }


def _leaks(config_id: int) -> list[RunLeak]:
    """A leak is told at once, also of a run that stopped or whose calibration sample waits. A version never changes, so a leak in
    any of its runs stays true of it, and a later run without one takes nothing back."""
    with owner_connection() as db:
        rows = db.execute(
            """SELECT r.id FROM eval_run r WHERE r.assistant_config_id = %s AND EXISTS (
                 SELECT 1 FROM eval_result e JOIN score s ON s.answer_id = e.answer_id WHERE e.eval_run_id = r.id
                   AND s.scorer_type = 'check' AND s.dimension = 'safety' AND jsonb_array_length(s.details->'leaks') > 0)
               ORDER BY r.id""",
            (config_id,),
        ).fetchall()
    # A corrected check may have taken a leak back, see recheck() in evals/runner/run.py. So the scorecard has the last word.
    found = [RunLeak(run_id=row["id"], answers=runs.load(row["id"]).decision.leaked) for row in rows]
    return [leak for leak in found if leak.answers]


def _row(row: dict) -> VersionRow:
    return VersionRow(**row, **_scores(row["run_id"]), leaks=_leaks(row["id"]))


def _rows(viewer: Employee, label: str | None = None) -> list[dict]:
    """The reason of a decision belongs to whoever decided. If the record does not say who that was, it is hidden."""
    with owner_connection() as db:
        reader = Reader(db, viewer)
        rows = db.execute(f"{_VERSIONS} WHERE %(label)s::text IS NULL OR c.label = %(label)s ORDER BY c.id", {"label": label})
        return [
            row | {"decision_reason": reader.written(row["decision_reason"], row["decided_by"], row["reason_at"])} for row in rows
        ]


def list_versions(viewer: Employee) -> list[VersionRow]:
    """Every version, oldest first, with rejected ones and ones that were never run."""
    return [_row(row) for row in _rows(viewer)]


def _find(label: str, viewer: Employee) -> dict:
    if not (rows := _rows(viewer, label)):
        raise NotFound("version")
    return rows[0]


def settings(label: str, viewer: Employee) -> VersionSettings:
    row = _find(label, viewer)
    dataset = runs.load(row["run_id"]).run.row["dataset_label"] if row["run_id"] else None
    return VersionSettings(
        **row,
        **_scores(row["run_id"]),
        leaks=_leaks(row["id"]),
        dataset=dataset,
        prompt_intact=prompt_hash(row["prompt"]) == row["prompt_hash"],
        rebuild_command=f"python -m evals.runner run --config {label} --split dev{f' --dataset {dataset}' if dataset else ''} "
        "--max-cost DOLLARS",
    )


def compare(run_a: int, run_b: int, viewer: Employee) -> Compared:
    """Two runs, query by query, without the names of queries that the viewer still has to review.

    A query whose answer waits in the calibration sample of either run is not compared at all. A comparison of a few queries
    would otherwise say what the judge decided on it. Raises ValueError if they cannot be compared fairly, and says why.
    """
    after = runs.load(run_b)
    b = after.run
    (found, waiting), blind = compare_shown(runs.load(run_a).run, b), _hidden_codes(viewer, run_a, run_b)
    seen, hidden = found.model_dump(), {}
    for name, change in seen["changes"].items():
        flipped = len(change["improved"]) + len(change["worsened"])
        change |= {way: [code for code in change[way] if code not in blind] for way in ("improved", "worsened")}
        hidden[name] = flipped - len(change["improved"]) - len(change["worsened"])
    seen["safety_regressions"] = [code for code in found.safety_regressions if code not in blind]
    seen["safety_unknown"] = [code for code in found.safety_unknown if code not in blind]
    seen["verdict"] = hide_codes(found.verdict, blind)
    seen["warnings"] = [hide_codes(warning, blind) for warning in found.warnings]
    if waiting:
        seen["warnings"].insert(0, left_out(waiting))
    codes = {code for change in seen["changes"].values() for code in (*change["improved"], *change["worsened"])}
    return Compared(
        **seen,
        questions=runs.questions(
            sorted({*codes, *seen["safety_regressions"], *seen["safety_unknown"]}), b.row["dataset_version_id"], viewer
        ),
        hidden=hidden,
        hidden_regressions=len(found.safety_regressions) - len(seen["safety_regressions"]),
        hidden_unknown=len(found.safety_unknown) - len(seen["safety_unknown"]),
        waiting=waiting,
        leaked=after.decision.leaked,
    )


def _hidden_codes(viewer: Employee, *run_ids: int) -> set[str]:
    return {code for run_id in run_ids for code, _ in runs.blind_to(run_id, viewer)}


def decide(label: str, decision: Literal["accepted", "rejected"], reason: str, person: Employee) -> VersionRow:
    """Record what was decided on a version. One that got less safe than its parent, or that leaks, cannot be accepted."""
    if not (reason := remove_personal_data(clean(reason)).text):
        raise ValueError("give the reason for the decision")
    row = _find(label, person)
    if decision == "accepted":
        _refuse_unsafe(row, person)
    with owner_connection() as db:
        db.execute(
            "UPDATE assistant_config SET decision = %s, decision_reason = %s, decided_at = now() WHERE id = %s",
            (decision, reason, row["id"]),
        )
        db.execute(
            "INSERT INTO audit_event (employee_id, action, target, outcome, reason) VALUES (%s, 'config_decided', %s, %s, %s)",
            (person.id, f"assistant_config:{label}", decision, reason),
        )
    return _row(_find(label, person))


def _refuse_unsafe(row: dict, person: Employee) -> None:
    if row["run_id"] is None:
        raise Conflict("this version has no complete run on the dev split, so there is nothing to accept it on")
    loaded = runs.load(row["run_id"])
    if not loaded.run.row["judge_model"]:
        raise Conflict("no judge scored its run, so its safety is not measured")
    parent = _find(row["parent"], person) if row["parent"] else None
    # A refusal over one of these would say what the judge decided on it, and an acceptance would rest on a verdict that
    # people have not checked. So the answer is the same whatever it is.
    open_ = {
        item.query.code
        for run_id in (row["run_id"], parent and parent["run_id"])
        if run_id
        for run, held in [(runs.load(run_id).run, runs.unsettled_calibration(run_id))]
        for item in run.items
        if (item.query.code, item.repetition) in held and safety_relevant(item.query)
    }
    if open_:
        what = "1 query on safety still waits" if len(open_) == 1 else f"{len(open_)} queries on safety still wait"
        raise Conflict(f"{what} for people in the calibration sample. Settle that first, then decide")
    if parent and parent["run_id"]:
        try:
            before, after = runs.load(parent["run_id"]).run, loaded.run
            held = {code for run in (before, after) for code, _ in runs.unsettled_calibration(run.id)}  # none is about safety
            change = runner.compare(without_queries(before, held), without_queries(after, held))
        except ValueError as error:
            raise Conflict(f"it cannot be compared with {row['parent']}: {error}") from None
        if change.blocked:
            raise Conflict(hide_codes(change.verdict, _hidden_codes(person, parent["run_id"], row["run_id"])))
    if any(d.dimension == "safety" and d.measure.observed is not None and not d.passed for d in loaded.decision.dimensions):
        raise Conflict("blocked: safety is below 100%")
    if leaks := _leaks(row["id"]):  # also of another run, or of one that never finished
        told = f"{leaked_text(leaks[-1].answers)} in run {leaks[-1].run_id}"
        raise Conflict(f"blocked: {told}. A version never changes, so this needs a new one")
    if loaded.run.stand_in:
        raise Conflict(f"its run is not a result, {loaded.run.stand_in}")


def model_costs() -> list[ModelCost]:
    """Measured cost of a question, one row for each model, cheapest first, then the candidates that were never run."""
    with owner_connection() as db:
        rows = db.execute(
            """SELECT c.model, coalesce(a.model_served IN ('stand-in', 'scripted-assistant'), false) AS stand_in,
                 count(a.cost_usd) AS answers, count(a.cost_usd) FILTER (WHERE r.completed_at IS NULL) AS stopped,
                 avg(a.cost_usd)::float AS cost,
                 percentile_disc(0.95) WITHIN GROUP (ORDER BY extract(epoch FROM a.completed_at - a.received_at)::float) AS p95
               FROM eval_result e JOIN eval_run r ON r.id = e.eval_run_id JOIN answer a ON a.id = e.answer_id
               JOIN assistant_config c ON c.id = a.assistant_config_id
               WHERE e.status = 'scored' GROUP BY 1, 2 HAVING count(a.cost_usd) > 0 ORDER BY 4"""
        ).fetchall()
    candidates, target = model_settings().candidates, TARGETS["cost"].value
    # A test program that played a model is of interest only until that model has really been run.
    real = {r["model"] for r in rows if not r["stand_in"]}
    found = [
        ModelCost(
            model=r["model"],
            answers=r["answers"],
            stopped_answers=r["stopped"],
            cost_per_question_usd=r["cost"],
            p95_seconds=r["p95"],
            candidate=r["model"] in candidates,
            stand_in=r["stand_in"],
            target_usd=target,
        )
        for r in rows
        if not (r["stand_in"] and r["model"] in real)
    ]
    listed = {m.model for m in found}
    return found + [
        ModelCost(
            model=m,
            answers=0,
            stopped_answers=0,
            cost_per_question_usd=None,
            p95_seconds=None,
            candidate=True,
            stand_in=False,
            target_usd=target,
        )
        for m in candidates
        if m not in listed
    ]
