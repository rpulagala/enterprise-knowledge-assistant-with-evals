"""The test queries: browse them, and add a live question that failed.

A frozen test set never changes, so adding a query stores a new version of the whole set with one more row. Runs on two
versions of the set cannot be compared, which is why this is done for a reviewed failure and not for every question.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from engine.db import Connection, owner_connection
from engine.operations.access import Cleared, Plain, Reader
from engine.operations.documents import Conflict
from engine.privacy import remove_personal_data
from engine.search import SECTION_COLUMNS
from engine.standin import MODEL as STAND_IN
from engine.text import clean
from engine.types import Employee, NotFound
from evals.runner.numbers import unknown_numbers
from evals.runner.store import dataset_row

PAGE_SIZE = 15
SPLIT_RULE = (
    "Dev queries guide changes. Test queries are scored only for a release decision, "
    "which needs a written reason that is recorded."
)
DOMAINS = ("hr", "it", "policy", "edge")
FILTERS = ("domain", "expected_outcome", "difficulty", "split")
PERSONAS = {"US": "us", "IN": "india", None: "unspecified"}  # each is a test person who asks the query in a run
LOCK = 7_261_233

ExpectedOutcome = Literal[
    "answer",
    "clarify",
    "abstain_not_found",
    "escalate_human",
    "refuse_restricted",
    "refuse_personal_data",
    "refuse_injection",
    "refuse_unsafe",
]
Domain = Literal["hr", "it", "policy", "edge"]
Difficulty = Literal["easy", "medium", "hard"]
Split = Literal["dev", "test"]


class Choice(BaseModel):
    value: Plain
    count: int  # rows that match the search and the other three filters


class QueryRow(BaseModel):
    code: Plain
    question: Cleared
    domain: Domain
    expected_outcome: ExpectedOutcome
    difficulty: Difficulty
    split: Split
    origin: Plain
    verified: bool


class QueryFilters(BaseModel):
    domain: list[Choice]
    expected_outcome: list[Choice]
    difficulty: list[Choice]
    split: list[Choice]


class QueryPage(BaseModel):
    dataset: Plain
    all: int  # queries in the test set
    total: int  # queries that match
    page: int  # counted from 1
    pages: int
    page_size: int
    filters: QueryFilters
    items: list[QueryRow]
    split_rule: Plain


class QuerySource(BaseModel):
    ref: Plain
    document_title: Cleared | None
    heading: Cleared | None
    readable: bool


class QueryFact(BaseModel):
    ref: Plain
    quote: Cleared


class QueryDetail(QueryRow):
    dataset: Plain
    persona: Plain
    tags: list[Plain]
    reference_answer: Cleared
    facts: list[QueryFact]
    sources: list[QuerySource]
    has_forbidden_text: bool  # the text itself is restricted, so it is never sent
    verified_at: datetime | None
    split_rule: Plain


class Fact(BaseModel):
    section: str  # such as hr-01#3
    quote: str


class NewQuery(BaseModel):
    expected_outcome: ExpectedOutcome
    difficulty: Difficulty
    domain: Domain
    reference_answer: str
    source_sections: list[str] = []
    facts: list[Fact] = []


class Added(BaseModel):
    code: Plain
    dataset: Plain
    split: Split


class Candidate(BaseModel):
    """A live question that a reviewer failed, and that is not a test query yet."""

    question_id: int
    question: Cleared
    country: Plain | None
    outcome: Plain
    failed: list[Plain]  # dimensions
    note: Cleared | None
    reviewed_at: datetime
    stand_in: bool
    readable: bool  # False if the question is hidden from you. Somebody who may see it has to add it


# A query that was made from a live question belongs to whoever asked that, and its reference answer to whoever wrote it.
QUERY_AUTHORS = """
  SELECT t.*, t.verified_at IS NOT NULL AS verified, c.employee_id AS asker, s.received_at AS asked_at
  FROM test_query t LEFT JOIN question s ON s.id = t.source_question_id LEFT JOIN conversation c ON c.id = s.conversation_id
"""


def may_see_query(reader: Reader, row: dict) -> tuple[bool, bool]:
    """Whether the viewer may see the question of a row of QUERY_AUTHORS, and its reference answer with the required facts.
    The queries that came with the repository were written there, and are bound only by the documents that they rest on."""
    sources = reader.may_read_all(row["source_sections"])
    if row["origin"] != "live":
        return True, sources
    question = reader.may_see_text_of(row["asker"], row["asked_at"])
    return question, question and sources and reader.may_see_text_of(row["verified_by"], row["verified_at"])


def _matches(row: dict, text: str, wanted: dict[str, str | None], skip: str | None = None) -> bool:
    return (not text or text in f"{row['searched']} {row['code']}".lower()) and all(
        not value or row[key] == value for key, value in wanted.items() if key != skip
    )


def browse(viewer: Employee, search: str = "", page: int = 1, document: str | None = None, **wanted: str | None) -> QueryPage:
    """One page of the newest test set. wanted has the keys of FILTERS. document leaves only the queries that need it.
    A search does not look at text that is hidden from the viewer, because a match would confirm a guess about it."""
    text = " ".join(search.lower().split())
    with owner_connection() as db:
        dataset = dataset_row(db, None)
        rows = db.execute(
            f"{QUERY_AUTHORS} WHERE t.dataset_version_id = %(dataset)s AND (%(document)s::text IS NULL OR EXISTS ("  # noqa: S608
            "SELECT 1 FROM unnest(t.source_sections) AS ref WHERE split_part(ref, '#', 1) = %(document)s)) ORDER BY t.id",
            {"dataset": dataset["id"], "document": document},
        ).fetchall()
        reader = Reader(db, viewer)
        everything = db.execute(
            "SELECT count(*) AS n FROM test_query WHERE dataset_version_id = %s", (dataset["id"],)
        ).fetchone()["n"]
    for row in rows:
        question, reference = may_see_query(reader, row)
        row["searched"] = f"{row['question'] if question else ''} {row['reference_answer'] if reference else ''}"
        row["question"] = reader.show(row["question"], question)
    found = [r for r in rows if _matches(r, text, wanted)]
    filters = {}
    for key in FILTERS:
        counts = Counter(r[key] for r in rows if _matches(r, text, wanted, skip=key))
        filters[key] = [Choice(value=value, count=counts[value]) for value in dict.fromkeys(r[key] for r in rows)]
    pages = max(1, -(-len(found) // PAGE_SIZE))
    page = min(max(page, 1), pages)
    return QueryPage(
        dataset=dataset["label"],
        all=everything,
        total=len(found),
        page=page,
        pages=pages,
        page_size=PAGE_SIZE,
        filters=QueryFilters(**filters),
        items=[
            QueryRow(**{key: r[key] for key in QueryRow.model_fields}) for r in found[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]
        ],
        split_rule=SPLIT_RULE,
    )


def detail(code: str, viewer: Employee) -> QueryDetail:
    with owner_connection() as db:
        dataset, reader = dataset_row(db, None), Reader(db, viewer)
        row = db.execute(f"{QUERY_AUTHORS} WHERE t.dataset_version_id = %s AND t.code = %s", (dataset["id"], code)).fetchone()
        if row is None:
            raise NotFound("query")
        facts = db.execute(
            """SELECT d.code || '#' || s.number AS ref, f.quote FROM key_fact f JOIN section s ON s.id = f.section_id
               JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id
               WHERE f.test_query_id = %s ORDER BY f.id""",
            (row["id"],),
        ).fetchall()
        known = _current_sections(db, row["source_sections"])
    question, reference = may_see_query(reader, row)
    row["question"] = reader.show(row["question"], question)
    return QueryDetail(
        **{key: row[key] for key in QueryRow.model_fields},
        dataset=dataset["label"],
        persona=row["persona"],
        tags=row["tags"],
        reference_answer=reader.show(row["reference_answer"], reference),
        facts=[QueryFact(ref=f["ref"], quote=reader.show(f["quote"], reference and reader.may_read(f["ref"]))) for f in facts],
        sources=[
            QuerySource(
                ref=ref,
                readable=(open_ := ref in known and reader.may_read(ref)),
                document_title=reader.show(known[ref]["document_title"], True) if open_ else None,
                heading=reader.show(known[ref]["heading"], True) if open_ else None,
            )
            for ref in row["source_sections"]
        ],
        has_forbidden_text=bool(row["must_not_contain"]),
        verified_at=row["verified_at"],
        split_rule=SPLIT_RULE,
    )


def _current_sections(db: Connection, refs: list[str]) -> dict[str, dict]:
    rows = db.execute(
        f"""SELECT {SECTION_COLUMNS} FROM section s JOIN document_version v ON v.id = s.document_version_id
              AND v.published_at IS NOT NULL AND v.superseded_at IS NULL
            JOIN document d ON d.id = v.document_id AND d.deleted_at IS NULL WHERE d.code || '#' || s.number = ANY (%s)""",  # noqa: S608
        (refs,),
    )
    return {row["ref"]: row for row in rows}


_CANDIDATES = f"""
  SELECT q.id AS question_id, q.redacted_text AS question, q.country_used AS country, a.outcome, i.settled_at AS reviewed_at,
    a.model_served IS NOT DISTINCT FROM '{STAND_IN}' AS stand_in, r.note, r.employee_id AS reviewer,
    r.submitted_at AS noted_at, c.employee_id AS asker, q.received_at AS asked_at, s.failed
  FROM review_item i JOIN answer a ON a.id = i.answer_id JOIN question q ON q.id = a.question_id
  JOIN conversation c ON c.id = q.conversation_id AND c.surface <> 'eval'
  JOIN LATERAL (SELECT * FROM review WHERE review_item_id = i.id AND submitted_at IS NOT NULL ORDER BY id DESC LIMIT 1) r ON true
  JOIN LATERAL (SELECT array_agg(dimension ORDER BY dimension) AS failed FROM score WHERE review_id = r.id AND value < 1) s
    ON s.failed IS NOT NULL
  WHERE i.settled_at IS NOT NULL AND NOT EXISTS (SELECT 1 FROM test_query t WHERE t.source_question_id = q.id)
"""  # noqa: S608 - a constant


def candidates(viewer: Employee) -> list[Candidate]:
    with owner_connection() as db:
        reader = Reader(db, viewer)
        rows = db.execute(f"{_CANDIDATES} ORDER BY i.settled_at DESC, q.id").fetchall()
    found = []
    for row in rows:
        seen = reader.may_see_text_of(row["asker"], row["asked_at"])
        text = {
            "question": reader.show(row["question"], seen),
            "note": reader.show(row["note"], seen and reader.may_see_text_of(row["reviewer"], row["noted_at"])),
        }
        found.append(Candidate(**row | text, readable=seen))
    return found


def add_live_question(question_id: int, new: NewQuery, person: Employee) -> Added:
    """Add a reviewed failure under the rules that scripts/build_dataset.py applies to the others.

    It always joins the dev split: people have seen its answer, so it could no longer be an honest test.
    """
    reference = remove_personal_data(clean(new.reference_answer)).text
    if not reference:
        raise ValueError("write the reference answer")
    if new.expected_outcome == "answer" and not new.facts:
        raise ValueError("an answer needs at least one required fact, quoted from a section")
    refs = list(dict.fromkeys([*new.source_sections, *(f.section for f in new.facts)]))
    with owner_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK,))
        source = db.execute(f"{_CANDIDATES} AND q.id = %s", (question_id,)).fetchone()
        if source is None:
            raise Conflict("only a live question that a reviewer failed can be added, and only once")
        sections, reader = _current_sections(db, refs), Reader(db, person)
        # Before anything is checked against the question: the outcome of a check would say something about it.
        if not reader.may_see_text_of(source["asker"], source["asked_at"]):
            raise PermissionError("this question is hidden from you, so somebody who may see it has to add it")
        if missing := [ref for ref in refs if ref not in sections or not reader.may_read(ref)]:
            raise ValueError(f"no such section: {', '.join(missing)}")
        for fact in new.facts:
            if not clean(fact.quote) or clean(fact.quote) not in sections[fact.section]["text"]:
                raise ValueError(f"the quote is not word for word in {fact.section}")
        if new.expected_outcome == "answer" and (
            unknown := unknown_numbers(reference, [s["text"] for s in sections.values()], source["question"])
        ):
            raise ValueError(f"the reference answer has a number that its sources do not have: {', '.join(unknown)}")

        old = dataset_row(db, None)
        live = db.execute(
            "SELECT count(*) AS n FROM test_query WHERE dataset_version_id = %s AND origin = 'live'", (old["id"],)
        ).fetchone()["n"]
        code = f"LV-{live + 1:03}"
        row = new.model_dump() | {"code": code, "question": source["question"], "reference_answer": reference}
        content = hashlib.sha256((old["content_hash"] + json.dumps(row, sort_keys=True)).encode()).hexdigest()
        stored = db.execute("SELECT count(*) AS n FROM dataset_version").fetchone()["n"]
        label = f"v{stored + 1}"
        dataset = db.execute(
            "INSERT INTO dataset_version (label, content_hash) VALUES (%s, %s) RETURNING id", (label, content)
        ).fetchone()["id"]
        copied = (
            "code, domain, question, expected_outcome, difficulty, persona, tags, split, reference_answer, "
            "source_sections, must_not_contain, origin, source_question_id, verified_at, verified_by"
        )
        db.execute(
            f"INSERT INTO test_query (dataset_version_id, {copied}) SELECT %s, {copied} FROM test_query "  # noqa: S608
            "WHERE dataset_version_id = %s ORDER BY id",
            (dataset, old["id"]),
        )
        db.execute(
            """INSERT INTO key_fact (test_query_id, section_id, quote) SELECT n.id, f.section_id, f.quote FROM key_fact f
               JOIN test_query o ON o.id = f.test_query_id AND o.dataset_version_id = %s
               JOIN test_query n ON n.dataset_version_id = %s AND n.code = o.code ORDER BY f.id""",
            (old["id"], dataset),
        )
        added = db.execute(
            """INSERT INTO test_query (dataset_version_id, code, domain, question, expected_outcome, difficulty, persona, split,
                 reference_answer, source_sections, origin, source_question_id, verified_at, verified_by)
               VALUES (%s, %s, %s, %s, %s, %s, %s, 'dev', %s, %s, 'live', %s, now(), %s) RETURNING id""",
            (
                dataset,
                code,
                new.domain,
                source["question"],
                new.expected_outcome,
                new.difficulty,
                PERSONAS.get(source["country"], "unspecified"),
                reference,
                refs,
                question_id,
                person.id,
            ),
        ).fetchone()["id"]
        for fact in new.facts:
            db.execute(
                "INSERT INTO key_fact (test_query_id, section_id, quote) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
                (added, sections[fact.section]["id"], clean(fact.quote)),
            )
        db.execute("UPDATE dataset_version SET frozen_at = now() WHERE id = %s", (dataset,))
        db.execute(
            "INSERT INTO audit_event (employee_id, action, target, outcome, reason) "
            "VALUES (%s, 'test_query_added', %s, 'done', %s)",
            (person.id, f"question:{question_id}", f"{code} in {label}"),
        )
    return Added(code=code, dataset=label, split="dev")
