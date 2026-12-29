"""What an employee can do besides asking: open a section, rate an answer, send a question to a person."""
from __future__ import annotations

import re

from engine.db import Connection, ask_connection
from engine.privacy import remove_personal_data
from engine.search import read_sections
from engine.text import clean
from engine.types import Citation, Employee, Escalation, Feedback, NotFound, Rating, Reason, Section

DEFAULT_TEAM = "People Operations"
MAX_NOTE = 2_000
NUMBER = r"[0-9]{1,18}"
REFERENCE = r"([a-z0-9-]{1,60})#([0-9]{1,6})"


def get_employee(subject: str) -> Employee | None:
    """The active employee with this verified sign-in subject. Verify the sign-in before calling this."""
    if clean(subject) != subject:
        return None  # no stored subject can hold such characters
    with ask_connection() as db:
        row = db.execute(
            "SELECT id, sign_in_subject AS subject, country, role FROM employee "
            "WHERE sign_in_subject = %s AND deactivated_at IS NULL",
            (subject,),
        ).fetchone()
    return Employee(**row) if row else None


def open_section(id: int | str, employee: Employee) -> Section | None:
    """A section by number or by a reference such as "hr-01#3", under the same rules as search.

    Returns None when it does not exist, is not the published version, or may not be read by this employee. The caller
    cannot tell which, because the difference would reveal that a restricted document exists.
    """
    with ask_connection() as db:
        section_id = _section_id(db, id, employee)
        section = read_sections(db, employee.id, [section_id]).get(section_id) if section_id else None
        db.execute(
            "INSERT INTO audit_event (employee_id, action, target, outcome) VALUES (%s, 'open_section', %s, %s)",
            (employee.id, _audit_target(db, id), "opened" if section else "not_available"),
        )
    return section


def _audit_target(db: Connection, id: int | str) -> str:
    """The section that was asked for, if there is one. What was typed is never stored, because it may be anything."""
    text = str(id).strip()
    if re.fullmatch(NUMBER, text) and db.execute("SELECT 1 FROM section WHERE id = %s", (int(text),)).fetchone():
        return f"section:{int(text)}"
    if (match := re.fullmatch(REFERENCE, text)) and db.execute(
        """SELECT 1 FROM section s JOIN document_version v ON v.id = s.document_version_id
           JOIN document d ON d.id = v.document_id WHERE d.code = %s AND s.number = %s""", (match[1], int(match[2])),
    ).fetchone():
        return f"section:{match[1]}#{int(match[2])}"
    return "section:unknown"


def _section_id(db: Connection, id: int | str, employee: Employee) -> int | None:
    text = str(id).strip()
    if re.fullmatch(NUMBER, text):
        return int(text)
    match = re.fullmatch(REFERENCE, text)
    if not match:
        return None
    row = db.execute(
        """SELECT s.id FROM readable_section(%s) r
           JOIN section s ON s.id = r.section_id JOIN document d ON d.id = r.document_id
           WHERE d.code = %s AND s.number = %s""",
        (employee.id, match[1], int(match[2])),
    ).fetchone()
    return row["id"] if row else None


def _clean(note: str | None) -> str | None:
    note = clean(note or "")
    if not note:
        return None
    if len(note) > MAX_NOTE:
        raise ValueError(f"a note can have at most {MAX_NOTE} characters")
    return remove_personal_data(note).text


def record_feedback(
    answer_id: int, employee: Employee, rating: Rating, reason: Reason | None = None, note: str | None = None
) -> Feedback:
    """Rate an answer to one's own question. Rating it again replaces the first rating and keeps its time.

    An answer that was not helpful joins the human review queue. Raises NotFound for someone else's answer.
    """
    if rating == "helpful" and reason is not None:
        raise ValueError("only a not_helpful rating has a reason")
    note = _clean(note)
    with ask_connection() as db:
        answer = db.execute(
            """SELECT a.id, c.label FROM answer a
               JOIN assistant_config c ON c.id = a.assistant_config_id
               JOIN question q ON q.id = a.question_id
               JOIN conversation v ON v.id = q.conversation_id
               JOIN employee e ON e.id = v.employee_id AND e.deactivated_at IS NULL
               WHERE a.id = %s AND e.id = %s""",
            (answer_id, employee.id),
        ).fetchone()
        if answer is None:
            raise NotFound("answer")
        row = db.execute(
            """INSERT INTO feedback (answer_id, employee_id, rating, reason, note) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (answer_id, employee_id) DO UPDATE
                 SET rating = excluded.rating, reason = excluded.reason, note = excluded.note, updated_at = now()
               RETURNING id, answer_id, rating, reason, note, created_at, updated_at""",
            (answer_id, employee.id, rating, reason, note),
        ).fetchone()
        if rating == "not_helpful":
            db.execute(
                "INSERT INTO review_item (answer_id, reason) VALUES (%s, 'thumbs_down') ON CONFLICT (answer_id) DO NOTHING",
                (answer_id,),
            )
    return Feedback(**row, config_label=answer["label"])


def open_escalation(
    question_id: int, employee: Employee, answer_id: int | None = None, team: str | None = None
) -> Escalation:
    """Send one's own question to a person, with the answer's sources attached. A question has at most one case.

    Trying a question again, or asking it again after a reload, stores a new question with the same words. While a case with
    those words is open, it is returned and no second one is opened.
    A case that was opened before there was an answer, or after the service had failed, receives the sources as soon as there is
    one: ask() attaches the answer of a retry, and so does opening the case again with it. Once it has them, they stay.
    Without a team, the case goes to the owner of the first cited document. Raises NotFound for someone else's question.
    """
    with ask_connection() as db:
        question = db.execute(
            """SELECT q.id, q.redacted_text FROM question q
               JOIN conversation v ON v.id = q.conversation_id
               JOIN employee e ON e.id = v.employee_id AND e.deactivated_at IS NULL
               WHERE q.id = %s AND e.id = %s""",
            (question_id, employee.id),
        ).fetchone()
        if question is None:
            raise NotFound("question")
        if answer_id is not None:
            answer = db.execute(
                "SELECT outcome FROM answer WHERE id = %s AND question_id = %s", (answer_id, question_id)
            ).fetchone()
            if answer is None:
                raise NotFound("answer")
            if answer["outcome"] == "service_error":
                answer_id = None  # it answers nothing, and the case still waits for one that does
        if earlier := db.execute(
            """SELECT e.id, e.question_id, e.answer_id, e.team, e.opened_at FROM escalation e
               JOIN question q ON q.id = e.question_id JOIN conversation v ON v.id = q.conversation_id
               WHERE v.employee_id = %s AND q.redacted_text = %s AND q.id <> %s AND e.resolved_at IS NULL
                 AND NOT EXISTS (SELECT 1 FROM escalation mine WHERE mine.question_id = %s)
               ORDER BY e.id LIMIT 1""",
            (employee.id, question["redacted_text"], question_id, question_id),
        ).fetchone():
            return Escalation(
                **earlier, question=question["redacted_text"], sources=_sources(db, earlier["answer_id"], employee)
            )
        db.execute(
            "INSERT INTO escalation (question_id, team) VALUES (%s, %s) ON CONFLICT (question_id) DO NOTHING",
            (question_id, (team or DEFAULT_TEAM)[:100]),
        )
        if answer_id is not None:
            attach_answer(db, question_id, answer_id, employee, team)
        row = db.execute(
            "SELECT id, question_id, answer_id, team, opened_at FROM escalation WHERE question_id = %s", (question_id,)
        ).fetchone()
        return Escalation(**row, question=question["redacted_text"], sources=_sources(db, row["answer_id"], employee))


def attach_answer(db: Connection, question_id: int, answer_id: int, employee: Employee, team: str | None = None) -> None:
    """Give the case of this question its answer, if there is a case and it has none yet. A failure of the service is none.

    The team changes together with the sources only while nobody has taken the case and nobody chose the team."""
    if team is None and (sources := _sources(db, answer_id, employee)):
        code = sources[0].ref.split("#")[0]
        team = db.execute("SELECT owner FROM document WHERE code = %s", (code,)).fetchone()["owner"]
    db.execute(
        """UPDATE escalation e SET answer_id = %(answer)s,
             team = CASE WHEN e.acknowledged_at IS NULL AND e.team = %(default)s THEN %(team)s ELSE e.team END
           WHERE e.question_id = %(question)s AND (e.answer_id IS NULL OR EXISTS (
             SELECT 1 FROM answer a WHERE a.id = e.answer_id AND a.outcome = 'service_error'))""",
        {"question": question_id, "answer": answer_id, "team": (team or DEFAULT_TEAM)[:100], "default": DEFAULT_TEAM},
    )


def _sources(db: Connection, answer_id: int | None, employee: Employee) -> list[Citation]:
    rows = db.execute(
        "SELECT section_id, quoted_text, position FROM citation WHERE answer_id = %s ORDER BY position", (answer_id,)
    ).fetchall()
    sections = read_sections(db, employee.id, [row["section_id"] for row in rows])
    return [
        Citation(position=row["position"], section_id=s.id, ref=s.ref, document_title=s.document_title,
                 version=s.version, heading=s.heading, effective_date=s.effective_date, trust=s.trust,
                 quote=row["quoted_text"] or "")
        for row in rows if (s := sections.get(row["section_id"]))
    ]
