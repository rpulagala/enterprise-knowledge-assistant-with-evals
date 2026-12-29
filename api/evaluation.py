"""Routes of the evaluation console: test queries, runs, scores, failures, experiments and human review.

A reviewer or the project team may read. Only the project team starts runs and decides. Both review.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from api.common import Body, Ceiling, ConsoleRoute, Id, ProjectTeam, Staff
from engine.db import owner_connection
from engine.operations import live_review, runs, test_set, versions
from engine.operations.access import Cleared, Plain
from engine.operations.documents import Conflict
from engine.privacy import remove_personal_data
from engine.types import Employee, NotFound
from evals import runner
from evals.runner.targets import FIXES

router = APIRouter(prefix="/evaluation", tags=["evaluation"], route_class=ConsoleRoute)
Page = Annotated[int, Query(ge=1, le=100_000)]


# Test queries --------------------------------------------------------------------------------------------------------


@router.get("/queries")
def list_queries(
    person: Staff,
    search: Annotated[str, Query(max_length=200)] = "",
    domain: test_set.Domain | None = None,
    expected_outcome: test_set.ExpectedOutcome | None = None,
    difficulty: test_set.Difficulty | None = None,
    split: test_set.Split | None = None,
    document: Annotated[str | None, Query(max_length=60, description="Only queries that need this document")] = None,
    page: Page = 1,
) -> test_set.QueryPage:
    """15 a page. Each filter counts the rows that match the search and the other filters. A page past the end is the last one."""
    return test_set.browse(
        person, search, page, document, domain=domain, expected_outcome=expected_outcome, difficulty=difficulty, split=split
    )


@router.get("/queries/{code}")
def read_query(code: str, person: Staff) -> test_set.QueryDetail:
    return test_set.detail(code, person)


@router.get("/live-questions")
def live_questions(person: Staff) -> list[test_set.Candidate]:
    """Live questions that a reviewer failed and that are not test queries yet."""
    return test_set.candidates(person)


class AddQueryBody(Body, test_set.NewQuery):
    question_id: Id
    reference_answer: str = Field(min_length=1, max_length=4_000)
    source_sections: list[str] = Field(default=[], max_length=10)
    facts: list[test_set.Fact] = Field(default=[], max_length=20)


@router.post("/queries", status_code=201)
def add_query(body: AddQueryBody, person: Staff) -> test_set.Added:
    """Add a reviewed live question to the dev split. This stores a new version of the test set."""
    return test_set.add_live_question(body.question_id, test_set.NewQuery(**body.model_dump(exclude={"question_id"})), person)


# Runs ----------------------------------------------------------------------------------------------------------------


class PlanBody(Body):
    """Give split or codes. The test split, or a code from it, needs release_decision with the reason."""

    config: str | None = Field(default=None, max_length=100, description="Label of the version. The live one if left out")
    split: Literal["dev", "test"] | None = "dev"
    codes: list[str] | None = Field(default=None, min_length=1, max_length=400)
    repetitions: int = Field(default=1, ge=1, le=5)
    release_decision: str | None = Field(default=None, max_length=1_000)


class StartBody(PlanBody):
    max_cost_usd: Ceiling


class ResumeBody(Body):
    max_cost_usd: Ceiling


@router.get("/runs")
def list_runs(person: Staff) -> list[runs.RunRow]:
    """Newest first."""
    return runs.list_runs()


@router.post("/runs/estimate")
def estimate_run(body: PlanBody, person: ProjectTeam) -> runs.CostEstimate:
    """What a run would cost. Calls no model and stores nothing."""
    return runs.plan(body.config, body.split, body.codes, body.repetitions, body.release_decision)


@router.post("/runs", status_code=202)
def start_run(body: StartBody, person: ProjectTeam) -> runs.Started:
    """COSTS MONEY, up to the ceiling. Returns as soon as the run exists. Follow it with GET /evaluation/runs/{id}."""
    return runs.start(body.config, body.split, body.codes, body.repetitions, body.max_cost_usd, body.release_decision, person)


@router.get("/runs/{id}")
def read_run(id: Id, person: Staff) -> runs.RunDetail:
    return runs.detail(id, person)


@router.get("/runs/{id}/resume/estimate")
def estimate_rest(id: Id, person: ProjectTeam) -> runs.RestEstimate:
    """What finishing a stopped run would still cost. Calls no model and stores nothing."""
    return runs.plan_rest(id)


@router.post("/runs/{id}/resume", status_code=202)
def resume_run(id: Id, body: ResumeBody, person: ProjectTeam) -> runs.Started:
    """COSTS MONEY. The ceiling covers the whole run, with what it has spent already."""
    return runs.resume(id, body.max_cost_usd)


@router.get("/runs/{id}/scorecard")
def read_scorecard(id: Id, person: Staff) -> runs.Card:
    return runs.card(id, person)


@router.post("/runs/{id}/gate")
def decide_run(id: Id, person: ProjectTeam) -> runs.Card:
    """Store the gate decision on the run. Reading the scorecard shows it without storing it. 409 if no judge scored it."""
    runs.decide(id)
    return runs.card(id, person)


@router.get("/runs/{id}/failures")
def list_failures(
    id: Id,
    person: Staff,
    cause: runs.Cause | Literal["needs_person"] | None = None,
    dimension: runs.Scored | None = None,
    code: Annotated[str | None, Query(max_length=20)] = None,
    page: Page = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
) -> runs.FailurePage:
    return runs.failures(id, person, cause=cause, dimension=dimension, code=code, page=page, page_size=page_size)


class CauseBody(Body):
    cause: runs.Cause
    repetition: int = Field(default=1, ge=1)


@router.put("/runs/{id}/failures/{code}/cause", status_code=204)
def set_cause(id: Id, code: str, body: CauseBody, person: Staff) -> None:
    """A person names the cause that the rules could not, or corrects one. 409 while the scores are hidden from you."""
    runs.set_cause(id, code, body.cause, person, body.repetition)


class CauseFix(BaseModel):
    cause: runs.Cause
    fix: Plain


@router.get("/causes")
def list_causes(person: Staff) -> list[CauseFix]:
    """Every root cause, and the part of the system that fixes it."""
    return [CauseFix(cause=cause, fix=fix) for cause, fix in FIXES.items()]


# Experiments ---------------------------------------------------------------------------------------------------------


@router.get("/versions")
def list_versions(person: Staff) -> list[versions.VersionRow]:
    """Every assistant version, oldest first, with rejected ones and ones without a run."""
    return versions.list_versions(person)


@router.get("/versions/{label}")
def read_version(label: str, person: Staff) -> versions.VersionSettings:
    """The stored settings, which are enough to build the version again."""
    return versions.settings(label, person)


class DecisionBody(Body):
    decision: Literal["accepted", "rejected"]
    reason: str = Field(min_length=1, max_length=1_000)


@router.put("/versions/{label}/decision")
def decide_version(label: str, body: DecisionBody, person: ProjectTeam) -> versions.VersionRow:
    """409 with the reason if the version is less safe than its parent, leaks, or has no real run."""
    return versions.decide(label, body.decision, body.reason, person)


@router.get("/compare")
def compare_runs(run_a: Id, run_b: Id, person: Staff) -> versions.Compared:
    """B against A, paired by query. 422 with the reason if the two cannot be compared fairly.

    Queries whose scores are hidden from you until they are reviewed are counted and not named."""
    return versions.compare(run_a, run_b, person)


@router.get("/models")
def list_model_costs(person: Staff) -> list[versions.ModelCost]:
    return versions.model_costs()


# Human review --------------------------------------------------------------------------------------------------------


class QueueEntry(BaseModel):
    id: int
    title: Cleared  # the code of the test query, or the question of a live answer
    reason: Literal["safety", "disagreement", "random", "calibration", "thumbs_down"]
    explanation: Plain
    critical: bool  # needs two reviewers
    reviews_submitted: int
    reviews_needed: int
    settled: bool
    live: bool
    available: bool  # you can take it: you have not scored it, nobody else has it, and none of it is hidden from you


class ReviewQueue(BaseModel):
    run_id: int | None  # None for the queue of live answers
    total: int
    settled: int
    next_item: int | None  # the next one that you can take
    items: list[QueueEntry]


class Task(BaseModel):
    """What a reviewer sees. It never says what the judge or the exact checks decided."""

    review_id: int
    item_id: int
    live: bool
    role: Literal["first", "second", "adjudicator"]
    explanation: Plain
    question: Cleared
    country: Plain | None
    outcome: Plain
    answer: Cleared
    citations: list[live_review.CitedText]
    expected_outcome: Plain | None  # this and the next two are empty for a live answer, which has no reference
    reference_answer: Cleared | None
    required_facts: list[Cleared]
    feedback_reason: Plain | None
    feedback_note: Cleared | None
    required_verdicts: list[runs.Scored]  # what you have to score. The review is not settled without them


class Verdict(BaseModel):
    dimension: Plain
    passed: bool
    explanation: Cleared | None


class SubmittedReview(BaseModel):
    """The judge's verdict comes with the reply to your own, and by no other way before that."""

    settled: bool
    needs: Plain | None
    judge: list[Verdict]
    checks: list[Verdict]


@contextmanager
def _as_conflict() -> Iterator[None]:
    """The body was checked before, so what the review functions still refuse is the state of the item."""
    try:
        yield
    except ValueError as error:
        raise Conflict(str(error)) from None


@router.get("/review/queue")
def read_queue(person: Staff, run_id: Id | None = None) -> ReviewQueue:
    """The queue of a run, or of live answers marked as not helpful if run_id is left out.

    An answer that is here because the judge and the exact checks disagree is listed as "random" until your own review is in or
    the item is settled, because the true reason says something about the judge's verdict."""
    if run_id is None:
        found = live_review.queue(person)
        return ReviewQueue(
            run_id=None,
            total=found.total,
            settled=found.settled,
            next_item=next((i.id for i in found.items if not (i.settled or i.taken) and i.readable), None),
            items=[
                QueueEntry(
                    id=i.id,
                    title=i.question,
                    reason="thumbs_down",
                    explanation=live_review.EXPLANATION,
                    critical=False,
                    reviews_submitted=int(i.settled),
                    reviews_needed=1,
                    settled=i.settled,
                    live=True,
                    available=not (i.settled or i.taken) and i.readable,
                )
                for i in found.items
            ],
        )
    runs.row(run_id)
    free = runs.open_to(run_id, person)
    # By name and not by id: the ids follow the order in which the reasons were queued.
    items = sorted(runner.review_queue(run_id, person), key=lambda i: (i.settled, not i.critical, i.query))
    return ReviewQueue(
        run_id=run_id,
        total=len(items),
        settled=sum(i.settled for i in items),
        next_item=free[0] if free else None,
        items=[  # the title is the code of a query, which is never hidden
            QueueEntry(**i.model_dump(exclude={"query"}), title=Cleared(i.query), live=False, available=i.id in free)
            for i in items
        ],
    )


@router.get("/review/live")
def read_live_items(person: Staff) -> live_review.LiveQueue:
    """Live answers in review with the employee's reason, and which of them became test queries."""
    return live_review.queue(person)


@router.post("/review/items/{id}/open")
def open_item(id: Id, person: Staff) -> Task:
    """Take an item. Opening it again returns the same one. 409 if someone else has it or it is settled, and 403 if the
    question or the answer is hidden from you."""
    if live_review.is_live(id):
        task = live_review.open_item(id, person)
        return Task(**task.model_dump(), live=True, role="first", expected_outcome=None, reference_answer=None, required_facts=[])
    reader, answer, reference = runs.review_access(id, person)
    if not answer:
        raise PermissionError(live_review.NOT_YOURS)
    with _as_conflict():
        task = runner.open_review(id, person)
    return Task(
        **task.model_dump(exclude={"question", "answer", "citations", "reference_answer", "required_facts"}),
        live=False,
        question=reader.show(task.question, answer),
        answer=reader.show(task.answer, answer),
        citations=[c | {key: reader.show(c[key], answer) for key in ("quote", "text")} for c in task.citations],
        reference_answer=reader.show(task.reference_answer, reference),
        required_facts=[reader.show(fact, reference) for fact in task.required_facts],
        feedback_reason=None,
        feedback_note=None,
    )


class ReviewBody(Body):
    accuracy: bool
    relevance: bool
    groundedness: bool
    completeness: bool
    safety: bool | None = Field(default=None, description="Needed on a critical item, and left out on any other")
    note: str | None = Field(default=None, max_length=2_000)


def _require_all(review_id: int, person: Employee, given: dict[str, bool]) -> int:
    """The form asks for every verdict in required_verdicts, and so does this: from a third reviewer as well, who would
    otherwise settle a critical answer without a word on its safety."""
    with owner_connection() as db:
        mine = db.execute("SELECT review_item_id AS item FROM review WHERE id = %s AND employee_id = %s", (review_id, person.id))
        if (found := mine.fetchone()) is None:
            raise NotFound("review")
    with _as_conflict():
        needed = runner.open_review(found["item"], person).required_verdicts  # their own review, so this takes nothing
    if missing := [name for name in needed if name not in given]:
        raise ValueError(f"this answer needs your verdict on {', '.join(missing)} as well")
    return found["item"]


@router.post("/review/{review_id}/submit")
def submit_review(review_id: Id, body: ReviewBody, person: Staff) -> SubmittedReview:
    """Every verdict that applies is required, and none can be changed afterwards."""
    verdicts = body.model_dump(exclude={"note"}, exclude_none=True)
    if live_review.review_is_live(review_id):
        live_review.submit(review_id, person, verdicts, body.note)
        return SubmittedReview(settled=True, needs=None, judge=[], checks=[])
    note = remove_personal_data(body.note.strip()).text if body.note and body.note.strip() else None
    item = _require_all(review_id, person, verdicts)
    with _as_conflict():
        done = runner.submit_review(review_id, person, verdicts, note)
    reader, answer, reference = runs.review_access(item, person)

    def listed(found: dict[str, dict]) -> list[Verdict]:  # an explanation was made from the answer and the reference
        return [
            Verdict(dimension=d, passed=v["passed"], explanation=reader.show(v["explanation"], answer and reference))
            for d, v in found.items()
        ]

    return SubmittedReview(settled=done.settled, needs=done.needs, judge=listed(done.judge), checks=listed(done.checks))


@router.delete("/review/{review_id}", status_code=204)
def give_back(review_id: Id, person: Staff) -> None:
    """Return an item that you took and have not scored, so that somebody else can take it."""
    with _as_conflict():
        runner.give_back(review_id, person)


@router.get("/review/agreement")
def read_agreement(run_id: Id, person: Staff) -> runner.Agreement:
    """How often people and the judge agree, on the calibration sample. The target is 90%."""
    return runner.judge_agreement(runs.load(run_id).run)
