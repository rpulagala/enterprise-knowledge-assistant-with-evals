"""Questions that the documents cannot answer, grouped into topics for the owner of the nearest document.

Grouping uses the local embedding model, so no text leaves the machine and it costs nothing. A topic is named by the first
question about it, with personal data already removed, and a person can rename it. Nothing is delivered yet: "sent" records
that a person passed the request on.

Questions share a topic only if they are hidden from the same people. Otherwise the place of a question that somebody may read
would tell them what a hidden one is about.
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from engine.db import Connection, owner_connection
from engine.embeddings import embed
from engine.operations.access import Cleared, Reader, reading_rights
from engine.operations.documents import Conflict
from engine.operations.monitoring import LIVE
from engine.privacy import remove_personal_data
from engine.text import clean
from engine.types import Employee, NotFound

ALIKE = 0.80  # cosine similarity. Two wordings of one question reach it, and two subjects of the same department do not
BATCH = 200
LOCK = 7_261_232
EXAMPLES = 3
# The database wants each topic to differ from the others. A name can be taken by a topic that the person may not see, and
# saying so would reveal it, so every stored name ends with this sign and a number. Neither is ever shown.
END = "\u2063"


class Gap(BaseModel):
    id: int
    topic: Cleared
    owner: Cleared | None  # a suggestion. None as well if the topic is hidden, or you may read no document of this owner
    asked: int
    last_asked_at: datetime | None
    examples: list[Cleared]  # up to three questions, with personal data removed
    state: Literal["open", "drafted", "sent", "resolved"]
    drafted_request: Cleared | None
    first_seen_at: datetime
    drafted_at: datetime | None
    sent_at: datetime | None
    resolved_at: datetime | None
    readable: bool  # False if the topic is hidden from you. Somebody who may see it has to write the request


class Gaps(BaseModel):
    gaps: list[Gap]
    owners: list[Cleared]  # of the documents that you may read


def _similar(a: list[float], b: list[float]) -> float:
    size = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b))
    return sum(x * y for x, y in zip(a, b, strict=True)) / size if size else 0.0


_ASKED = """SELECT q.id, q.content_gap_id, q.redacted_text, q.received_at, c.employee_id
            FROM question q JOIN conversation c ON c.id = q.conversation_id"""


def group_unanswered() -> int:
    """Give each live question that ended as "not found" a topic. Returns how many were grouped. Safe to repeat."""
    with owner_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        questions = db.execute(
            f"""SELECT q.id, q.redacted_text, q.received_at, max(a.id) AS answer_id,
                  (SELECT employee_id FROM conversation WHERE id = q.conversation_id) AS employee_id {LIVE}
                  AND a.outcome = 'abstain_not_found' AND a.urgent IS NULL AND q.content_gap_id IS NULL
                GROUP BY q.id ORDER BY q.received_at, q.id LIMIT {BATCH}"""  # noqa: S608
        ).fetchall()
        if not questions:
            return 0
        rights = reading_rights(db)
        # By its first question and not by the name that a person gave it later, which can be hidden from others.
        topics = db.execute(
            f"SELECT DISTINCT ON (q.content_gap_id) * FROM ({_ASKED}) q WHERE q.content_gap_id IS NOT NULL "  # noqa: S608
            "ORDER BY q.content_gap_id, q.received_at, q.id"
        ).fetchall()
        vectors = [json.loads(v) for v in embed([q["redacted_text"] for q in (*topics, *questions)])]
        known = [
            (t["content_gap_id"], v, rights(t["employee_id"], t["received_at"])) for t, v in zip(topics, vectors, strict=False)
        ]
        for question, vector in zip(questions, vectors[len(topics) :], strict=True):
            limit = rights(question["employee_id"], question["received_at"])
            best = max((k for k in known if k[2] == limit), key=lambda k: _similar(k[1], vector), default=None)
            if best is None or _similar(best[1], vector) < ALIKE:
                row = db.execute(
                    "INSERT INTO content_gap (topic, owner, first_seen_at) VALUES (%s, %s, %s) RETURNING id",
                    (
                        f"{question['redacted_text'][:200]}{END}q{question['id']}",
                        _nearest_owner(db, question["answer_id"]),
                        question["received_at"],
                    ),
                ).fetchone()
                best = (row["id"], vector, limit)
                known.append(best)
            db.execute("UPDATE question SET content_gap_id = %s WHERE id = %s", (best[0], question["id"]))
    return len(questions)


def _nearest_owner(db: Connection, answer_id: int) -> str | None:
    """The owner of the document that search ranked first. A suggestion, because nothing answered the question."""
    row = db.execute(
        """SELECT d.owner FROM retrieved_section r JOIN section s ON s.id = r.section_id
           JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id
           WHERE r.answer_id = %s ORDER BY r.fused_rank LIMIT 1""",
        (answer_id,),
    ).fetchone()
    return row and row["owner"]


def _name(stored: str) -> str:
    return stored.rpartition(END)[0] if END in stored else stored


def _read(db: Connection, viewer: Employee, gap_id: int | None = None) -> Gaps:
    """The topics as this person may see them, most asked first and settled ones last."""
    reader = Reader(db, viewer)
    only = {"id": gap_id}
    rows = db.execute("SELECT * FROM content_gap g WHERE %(id)s::bigint IS NULL OR g.id = %(id)s ORDER BY g.id", only).fetchall()
    asked: dict[int, list[dict]] = {}
    for question in db.execute(
        f"{_ASKED} WHERE q.content_gap_id IS NOT NULL AND (%(id)s::bigint IS NULL OR q.content_gap_id = %(id)s) "
        "ORDER BY q.received_at, q.id",
        only,
    ):
        asked.setdefault(question["content_gap_id"], []).append(question)
    wrote = {
        (r["target"], r["action"]): r
        for r in db.execute(
            "SELECT DISTINCT ON (target, action) target, action, employee_id, occurred_at FROM audit_event "
            "WHERE action IN ('content_gap_drafted', 'content_gap_renamed') ORDER BY target, action, id DESC"
        )
    }
    owners = [
        reader.show(r["owner"], True)
        for r in db.execute("SELECT code, owner FROM document WHERE deleted_at IS NULL ORDER BY owner")
        if reader.may_read(r["code"])
    ]
    owners = list(dict.fromkeys(owners))

    def allowed(gap: dict, action: str) -> bool:
        event = wrote.get((f"content_gap:{gap['id']}", action))
        return event is not None and reader.may_see_text_of(event["employee_id"], event["occurred_at"])

    found = []
    for row in rows:
        questions, name = asked.get(row["id"], []), _name(row["topic"])
        source = next((q for q in questions if q["redacted_text"][:200] == name), None)
        first = source or (questions[0] if questions else None)
        seen = first is not None and reader.may_see_text_of(first["employee_id"], first["received_at"])
        if source is None:  # somebody gave it another name
            seen = seen and allowed(row, "content_gap_renamed")
        latest = questions[: -EXAMPLES - 1 : -1]
        found.append(
            Gap(
                **{key: row[key] for key in ("id", "first_seen_at", "drafted_at", "sent_at", "resolved_at")},
                topic=reader.show(name, seen),
                owner=next((o for o in owners if seen and o == row["owner"]), None),
                asked=len(questions),
                last_asked_at=questions[-1]["received_at"] if questions else None,
                examples=[reader.written(q["redacted_text"], q["employee_id"], q["received_at"]) for q in latest],
                state=next((s for s in ("resolved", "sent", "drafted") if row[f"{s}_at"]), "open"),
                drafted_request=reader.show(row["drafted_request"], seen and allowed(row, "content_gap_drafted")),
                readable=seen,
            )
        )
    found.sort(key=lambda g: (g.resolved_at is not None, -g.asked, g.id))
    return Gaps(gaps=found, owners=owners)


def list_gaps(viewer: Employee) -> Gaps:
    group_unanswered()
    with owner_connection() as db:
        return _read(db, viewer)


def _change(db: Connection, gap_id: int, person: Employee) -> tuple[Gap, list[Cleared]]:
    """The topic, locked. Nobody writes or passes on a request about something that they may not see."""
    db.execute("SELECT 1 FROM content_gap WHERE id = %s FOR UPDATE", (gap_id,))
    found = _read(db, person, gap_id)
    if not found.gaps:
        raise NotFound("topic")
    if not found.gaps[0].readable:
        raise PermissionError("this topic is hidden from you, so somebody who may see it has to deal with it")
    return found.gaps[0], found.owners


def draft_request(
    gap_id: int, person: Employee, owner: str | None = None, topic: str | None = None, text: str | None = None
) -> Gap:
    """Write the request to the owner, or store the wording that a person gave it."""
    owner, topic, text = (clean(value or "").replace(END, "").strip() for value in (owner, topic, text))
    topic, text = remove_personal_data(topic).text, remove_personal_data(text).text  # the owner has to be one from the list
    with owner_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))  # so that two people never give two topics one name
        gap, owners = _change(db, gap_id, person)
        if gap.state in ("sent", "resolved"):
            raise Conflict(f"this request was already {gap.state}")
        owner, name = owner or gap.owner, topic or gap.topic
        if not owner:
            raise ValueError("choose who should get the request")
        if owner not in owners:
            raise ValueError("no document that you may read has this owner. Choose one from the list")
        # Only from what this person may see, and the request is hidden from whoever may read less than they do.
        times = "once" if gap.asked == 1 else f"{gap.asked} times"
        text = text or (
            f'To: {owner}\n\nEmployees asked about "{name}" {times} since {gap.first_seen_at:%B %-d, %Y}, '
            "and no document answers it.\n"
            "Please publish a policy on it, or tell us who can.\n\nWhat they asked:\n" + "\n".join(f"- {q}" for q in gap.examples)
        )
        if name != gap.topic:
            if any(other.readable and other.topic == name for other in _read(db, person).gaps):
                raise Conflict("another topic has this name")
            db.execute("UPDATE content_gap SET topic = %s WHERE id = %s", (f"{name}{END}t{gap_id}", gap_id))
            _audit(db, person, "content_gap_renamed", gap_id)
        db.execute(
            "UPDATE content_gap SET owner = %s, drafted_request = %s, drafted_at = coalesce(drafted_at, now()) WHERE id = %s",
            (owner, text, gap_id),
        )
        _audit(db, person, "content_gap_drafted", gap_id)
        return _read(db, person, gap_id).gaps[0]


def mark(gap_id: int, person: Employee, step: Literal["sent", "resolved"]) -> Gap:
    with owner_connection() as db:
        gap, _ = _change(db, gap_id, person)
        if step == "sent" and gap.state != "drafted":
            raise Conflict("draft the request first" if gap.state == "open" else f"this request was already {gap.state}")
        if step == "resolved" and gap.state == "resolved":
            raise Conflict("this topic was already resolved")
        db.execute(f"UPDATE content_gap SET {step}_at = now() WHERE id = %s", (gap_id,))  # noqa: S608 - one of two words
        _audit(db, person, f"content_gap_{step}", gap_id)
        return _read(db, person, gap_id).gaps[0]


def _audit(db: Connection, person: Employee, action: str, gap_id: int) -> None:
    db.execute(
        "INSERT INTO audit_event (employee_id, action, target, outcome) VALUES (%s, %s, %s, 'done')",
        (person.id, action, f"content_gap:{gap_id}"),
    )
