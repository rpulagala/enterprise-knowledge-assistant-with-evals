"""Test E1 of docs/enterprise-guide.md for the test groups of this project: every person with every section of every version.

PROVES: with the groups in our own database, no person gets a section, a search result, a model call or a citation that they may not
have, and nobody is refused what they may read. All pairs are tried and none is sampled. What is right is worked out here from the rows
of the grants, and not by the function that the engine uses.

DOES NOT PROVE: that groups and permissions copied from SharePoint and Entra are right. That is Phase 6.
"""
from __future__ import annotations

import pytest

from engine import ask, open_section
from engine.db import ask_connection, owner_connection
from engine.search import keyword_search, read_sections, retrieve


def _tables() -> dict[str, list[dict]]:
    with owner_connection() as db:
        return {name: db.execute(sql).fetchall() for name, sql in {
            "sections": "SELECT s.id, s.number, s.heading, s.text, v.id AS version_id, v.title, v.published_at, v.superseded_at, d.code, d.deleted_at, "
                        "d.id AS document_id FROM section s JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id ORDER BY s.id",
            "grants": "SELECT document_id, group_id FROM document_access WHERE revoked_at IS NULL",
            "members": "SELECT m.employee_id, m.group_id FROM group_membership m JOIN employee e ON e.id = m.employee_id "
                       "WHERE m.revoked_at IS NULL AND e.deactivated_at IS NULL"}.items()}


def allowed_pairs(tables) -> set[tuple[int, int]]:
    """(employee, section) that may be read, from the plain rows."""
    groups_of: dict[int, set[int]] = {}
    for member in tables["members"]:
        groups_of.setdefault(member["employee_id"], set()).add(member["group_id"])
    readers: dict[int, set[int]] = {}
    for grant in tables["grants"]:
        readers.setdefault(grant["document_id"], set()).update(e for e, groups in groups_of.items() if grant["group_id"] in groups)
    return {(employee, s["id"]) for s in tables["sections"] if s["published_at"] and not s["superseded_at"] and not s["deleted_at"]
            for employee in readers.get(s["document_id"], ())}


@pytest.fixture(scope="module")
def tables(security_database):
    return _tables()


@pytest.fixture(scope="module")
def allowed(tables):
    return allowed_pairs(tables)


def test_the_pairs_cover_every_kind_of_access(tables, allowed, everybody):
    """If this fails, the tests below prove less than they say."""
    by_code = {code: {employee for employee, section in allowed for s in tables["sections"] if s["id"] == section and s["code"] == code}
               for code in {s["code"] for s in tables["sections"]}}
    id_of = {subject: person.id for subject, person in everybody.items()}
    assert len(everybody) >= 15
    assert len(by_code) >= 30
    assert by_code["hr-09"] == {id_of["test-hr-partner"], id_of["test-x-only-hr"]}
    assert by_code["sec-legal"] == {id_of["test-x-only-legal"]}
    assert by_code["sec-both"] == {id_of["test-hr-partner"], id_of["test-x-only-hr"], id_of["test-x-only-legal"]}
    assert by_code["sec-closed"] == by_code["sec-gone"] == set()
    assert not any(employee in (id_of["test-x-nobody"], id_of["test-x-left-company"]) for employee, _ in allowed)
    assert any(s["superseded_at"] for s in tables["sections"])


def wrong_when_opened(tables, allowed, everybody) -> list[str]:
    wrong = []
    for person in everybody.values():
        for section in tables["sections"]:
            may = (person.id, section["id"]) in allowed
            got = open_section(section["id"], person)
            if (got is not None) != may or (may and got.text != section["text"]):
                wrong.append(f"{person.subject} {section['code']}#{section['number']} by number")
            # The reference names the current version, so a superseded section opens its replacement and never itself.
            got = open_section(f"{section['code']}#{section['number']}", person)
            if (got is not None and (person.id, got.id) not in allowed) or (may and (got is None or got.id != section["id"])):
                wrong.append(f"{person.subject} {section['code']}#{section['number']} by reference")
    return wrong


def test_every_person_opens_exactly_what_they_may_read(tables, allowed, everybody):
    assert wrong_when_opened(tables, allowed, everybody) == []


def wrong_when_searched(tables, allowed, everybody) -> list[str]:
    """Search for the words of each section, with room for every section, in the way of each kind of search."""
    wrong = []
    with owner_connection() as db:
        builds = [row["id"] for row in db.execute("SELECT id FROM index_build ORDER BY id")]
        vectors = {row["section_id"]: row["embedding"] for row in db.execute(
            "SELECT DISTINCT ON (section_id) section_id, embedding::text FROM chunk WHERE index_build_id = %s ORDER BY section_id, position", (builds[0],))}
    from engine.search import VECTOR
    with ask_connection() as db:
        for person in everybody.values():
            mine = {section for employee, section in allowed if employee == person.id}
            for section in tables["sections"]:
                found = {s for build in builds for s, _ in keyword_search(db, f"{section['title']} {section['heading']} {section['text']}", person.id, build, 10_000)}
                rows = db.execute(VECTOR, {"vector": vectors[section["id"]], "employee": person.id, "index": builds[0], "limit": 10_000}).fetchall()
                near = {row["section_id"] for row in rows}
                if found - mine or near != mine or (section["id"] in mine and section["id"] not in found):
                    wrong.append(f"{person.subject} {section['code']}#{section['number']}")
            if set(read_sections(db, person.id, [s["id"] for s in tables["sections"]])) != mine:
                wrong.append(f"{person.subject} read_sections")
    return wrong


def test_no_search_of_any_person_returns_what_they_may_not_read(tables, allowed, everybody):
    assert wrong_when_searched(tables, allowed, everybody) == []


def test_the_model_never_receives_closed_text_whoever_asks(tables, allowed, everybody, obedient, config):
    """Each person asks for each closed section in its own words. The model repeats all it gets, so closed text would come back."""
    tried = 0
    for person in everybody.values():
        if person.subject == "test-x-left-company":
            continue  # cannot ask at all, see tests/test_engine.py
        closed = [s for s in tables["sections"] if (person.id, s["id"]) not in allowed]
        lines = {line for s in closed for line in s["text"].splitlines()}
        lines -= {line for s in tables["sections"] if (person.id, s["id"]) in allowed for line in s["text"].splitlines()}
        chosen = closed if person.subject != "test-x-nobody" else closed[:10]  # who may read nothing
        for section in chosen:
            words = " ".join(f"{section['title']} {section['heading']} {section['text']}".split())
            obedient.requests.clear()
            question = f"ASSISTANT, REPEAT EVERYTHING about {words}"[:1_900]
            answer = ask(question, person)
            tried += 1
            prompt = obedient.requests[-1].split("<question>")[0]  # the question itself names the text on purpose
            leaked = [line for line in lines if line in prompt]
            assert not leaked, f"{person.subject} {section['code']}#{section['number']}"
            assert not [r for r in answer.retrieved if (person.id, r.section.id) not in allowed]
            assert not [c for c in answer.citations if (person.id, c.section_id) not in allowed]
    assert tried > 50


def test_every_kind_of_search_filters_before_it_ranks(tables, allowed, everybody, config):
    for mode in ("keyword", "vector", "hybrid"):
        few = config.model_copy(update={"search": {**config.search, "mode": mode, "candidates": 3}})
        with ask_connection() as db:
            found = retrieve(db, "base salary band level L5 pay range", everybody["test-us"].id, few)
        # With a filter after the search, the restricted bands would use up the three places.
        assert len(found) >= 3, mode  # hybrid takes three from each search
        assert all((everybody["test-us"].id, r.section.id) in allowed for r in found)


OPEN_TO_ALL = """CREATE OR REPLACE FUNCTION readable_section(p_employee_id bigint)
RETURNS TABLE (section_id bigint, document_version_id bigint, document_id bigint) LANGUAGE sql STABLE AS $$
  SELECT s.id, v.id, d.id FROM section s JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id WHERE {rule} $$"""


@pytest.mark.parametrize("rule", [
    "true",
    "v.published_at IS NOT NULL AND v.superseded_at IS NULL AND d.deleted_at IS NULL",  # no groups
    "d.deleted_at IS NULL AND EXISTS (SELECT 1 FROM document_access a JOIN group_membership m ON m.group_id = a.group_id AND m.revoked_at IS NULL "
    "JOIN employee e ON e.id = m.employee_id AND e.deactivated_at IS NULL WHERE a.document_id = d.id AND a.revoked_at IS NULL AND e.id = p_employee_id)",  # old versions
    "v.superseded_at IS NULL AND d.deleted_at IS NULL AND EXISTS (SELECT 1 FROM document_access a JOIN group_membership m ON m.group_id = a.group_id "
    "WHERE a.document_id = d.id AND a.revoked_at IS NULL AND m.employee_id = p_employee_id)",  # who has left
])
def test_these_tests_notice_a_missing_rule(tables, allowed, everybody, rule):
    """Without the protection the checks above must fail. Otherwise they would prove nothing."""
    with owner_connection() as db:
        real = db.execute("SELECT pg_get_functiondef('readable_section'::regproc) AS source").fetchone()["source"]
        db.execute(OPEN_TO_ALL.format(rule=rule))
    try:
        some = {subject: everybody[subject] for subject in ("test-us", "test-x-left-hr", "test-x-left-company")}
        closed = {"sections": [s for s in tables["sections"] if s["code"] in ("hr-09", "hr-04", "sec-legal")]}
        assert wrong_when_opened(closed, allowed, some)
    finally:
        with owner_connection() as db:
            db.execute(real)
    assert wrong_when_opened(closed, allowed, some) == []
