"""Review of live answers that an employee marked as not helpful.

evals.runner.review covers evaluation answers, which come with a reference answer and a judge's verdict. A live answer has
neither, so the reviewer decides against the policy text. The rows are the same (review_item, review, score), so nothing
downstream has to tell the two apart. One reviewer settles an item.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from engine.db import Connection, owner_connection
from engine.operations.access import Cleared, Plain, Reader
from engine.operations.documents import Conflict
from engine.privacy import remove_personal_data
from engine.standin import MODEL as STAND_IN
from engine.text import clean
from engine.types import Employee, NotFound
from evals.runner.store import read_replies
from evals.runner.targets import MEANING

EXPLANATION = "An employee marked this answer as not helpful"
NOT_YOURS = "part of this answer is hidden from you, so somebody who may see all of it has to review it"


class LiveItem(BaseModel):
    id: int
    question: Cleared
    feedback_reason: Plain | None
    feedback_note: Cleared | None
    config_label: Plain
    queued_at: datetime
    settled: bool
    failed: bool | None  # None until it is settled
    test_query: Plain | None  # the code of the test query made from it
    stand_in: bool
    taken: bool  # somebody else is on it
    readable: bool  # False if the question or the answer is hidden from you, so you cannot review it


class LiveQueue(BaseModel):
    items: list[LiveItem]
    settled: int
    total: int


class CitedText(BaseModel):
    section: Plain
    quote: Cleared
    text: Cleared


class LiveTask(BaseModel):
    review_id: int
    item_id: int
    explanation: str
    question: Cleared
    country: str | None
    outcome: str
    answer: Cleared
    citations: list[CitedText]
    feedback_reason: str | None
    feedback_note: Cleared | None
    config_label: str
    required_verdicts: list[str] = list(MEANING)


_ITEMS = f"""
  SELECT i.id, i.answer_id, i.queued_at, i.settled_at IS NOT NULL AS settled, q.id AS question_id, q.redacted_text AS question,
    q.country_used, q.received_at AS asked_at, c.employee_id AS asker, f.reason AS feedback_reason, f.note AS feedback_note,
    f.employee_id AS rater, f.updated_at AS rated_at, k.label AS config_label,
    a.model_served IS NOT DISTINCT FROM '{STAND_IN}' AS stand_in,
    EXISTS (SELECT 1 FROM review r WHERE r.review_item_id = i.id AND r.submitted_at IS NULL AND r.employee_id <> %(me)s) AS taken,
    CASE WHEN i.settled_at IS NOT NULL THEN coalesce(
      (SELECT bool_or(s.value < 1) FROM score s JOIN review r ON r.id = s.review_id WHERE r.review_item_id = i.id), false)
      END AS failed,
    (SELECT t.code FROM test_query t WHERE t.source_question_id = q.id ORDER BY t.id DESC LIMIT 1) AS test_query
  FROM review_item i JOIN answer a ON a.id = i.answer_id JOIN question q ON q.id = a.question_id
  JOIN conversation c ON c.id = q.conversation_id AND c.surface <> 'eval' JOIN assistant_config k ON k.id = a.assistant_config_id
  LEFT JOIN LATERAL (
    SELECT reason, note, employee_id, updated_at FROM feedback WHERE answer_id = a.id ORDER BY id DESC LIMIT 1) f ON true
"""  # noqa: S608 - a constant


def queue(viewer: Employee) -> LiveQueue:
    with owner_connection() as db:
        rows = db.execute(f"{_ITEMS} ORDER BY i.settled_at IS NOT NULL, i.id", {"me": viewer.id}).fetchall()
        rows = _seen(db, rows, viewer)
    items = [LiveItem(**row) for row in rows]
    return LiveQueue(items=items, settled=sum(i.settled for i in items), total=len(items))


def _seen(db: Connection, rows: list[dict], viewer: Employee) -> list[dict]:
    """The rows of _ITEMS with only the text that this person may see. The model wrote the answer with the question in front
    of it, so whoever may not see the one may not see the other."""
    reader = Reader(db, viewer)
    closed = reader.closed_answers([row["answer_id"] for row in rows])
    return [
        row
        | {
            "question": reader.written(row["question"], row["asker"], row["asked_at"]),
            "feedback_note": reader.written(row["feedback_note"], row["rater"], row["rated_at"]),
            "readable": row["answer_id"] not in closed and reader.may_see_text_of(row["asker"], row["asked_at"]),
        }
        for row in rows
    ]


def is_live(item_id: int) -> bool:
    with owner_connection() as db:
        return db.execute(f"{_ITEMS} WHERE i.id = %(id)s", {"me": 0, "id": item_id}).fetchone() is not None


def open_item(item_id: int, reviewer: Employee) -> LiveTask:
    with owner_connection() as db:
        db.execute("SELECT 1 FROM review_item WHERE id = %s FOR UPDATE", (item_id,))
        item = db.execute(f"{_ITEMS} WHERE i.id = %(id)s", {"me": reviewer.id, "id": item_id}).fetchone()
        if item is None:
            raise NotFound("review item")
        if item["settled"]:
            raise Conflict("this answer is settled")
        [item] = _seen(db, [item], reviewer)
        if not item["readable"]:
            raise PermissionError(NOT_YOURS)
        if item["taken"]:
            raise Conflict("another reviewer is working on this answer")
        reader, reply = Reader(db, reviewer), read_replies(db, [item["answer_id"]])[item["answer_id"]]
        review = db.execute(
            "INSERT INTO review (review_item_id, employee_id, role) VALUES (%s, %s, 'first') "
            "ON CONFLICT (review_item_id, employee_id) DO UPDATE SET role = excluded.role RETURNING id",
            (item_id, reviewer.id),
        ).fetchone()
        return LiveTask(
            review_id=review["id"],
            item_id=item_id,
            explanation=EXPLANATION,
            question=item["question"],
            country=item["country_used"],
            outcome=reply.outcome,
            answer=reader.show(reply.text, True),
            citations=[
                CitedText(section=c.ref, quote=reader.show(c.quote, True), text=reader.show(c.text, True))
                for c in reply.citations
            ],
            feedback_reason=item["feedback_reason"],
            feedback_note=item["feedback_note"],
            config_label=item["config_label"],
        )


def submit(review_id: int, reviewer: Employee, verdicts: dict[str, bool], note: str | None) -> None:
    """Store the four verdicts and settle the item. It cannot be changed afterwards."""
    if set(verdicts) != set(MEANING):
        raise ValueError("a review needs a pass or a fail for accuracy, relevance, groundedness and completeness")
    note = remove_personal_data(clean(note or "")).text or None
    with owner_connection() as db:
        review = db.execute(
            "SELECT r.*, i.answer_id FROM review r JOIN review_item i ON i.id = r.review_item_id "
            "WHERE r.id = %s AND r.employee_id = %s FOR UPDATE",
            (review_id, reviewer.id),
        ).fetchone()
        if review is None:
            raise NotFound("review")
        if review["submitted_at"]:
            raise Conflict("this review was already submitted")
        for dimension, passed in verdicts.items():
            db.execute(
                """INSERT INTO score (answer_id, dimension, scorer_type, scorer, value, explanation, review_id, assigned_at)
                   VALUES (%s, %s, 'human', %s, %s, %s, %s, %s)""",
                (
                    review["answer_id"],
                    dimension,
                    f"employee:{reviewer.id}",
                    float(passed),
                    note,
                    review_id,
                    review["assigned_at"],
                ),
            )
        db.execute("UPDATE review SET submitted_at = now(), note = %s WHERE id = %s", (note, review_id))
        db.execute("UPDATE review_item SET settled_at = now() WHERE id = %s", (review["review_item_id"],))


def review_is_live(review_id: int) -> bool:
    with owner_connection() as db:
        row = db.execute("SELECT review_item_id FROM review WHERE id = %s", (review_id,)).fetchone()
    if row is None:
        raise NotFound("review")
    return is_live(row["review_item_id"])
