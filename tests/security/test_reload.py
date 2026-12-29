"""A document that somebody closed after a leak has to stay closed (the first step after a leak in ops/RUNBOOK.md)."""
from __future__ import annotations

from engine import load_corpus
from engine.db import owner_connection

CODE = "hr-01"


def groups(code: str) -> list[str]:
    with owner_connection() as db:
        return [row["name"] for row in db.execute(
            "SELECT g.name FROM document_access a JOIN document d ON d.id = a.document_id JOIN audience_group g ON g.id = a.group_id "
            "WHERE d.code = %s AND a.revoked_at IS NULL ORDER BY g.name", (code,))]


def test_a_closed_document_stays_closed_after_a_load(client, signed):
    """Found open on 2026-12-28 and closed in the same hour by engine/corpus.py, which leaves alone what a person has changed."""
    before = groups(CODE)
    assert before == ["all_employees"]
    team = signed("test-project-team")

    def give(names: list[str]) -> None:
        reply = client.put(f"/operations/documents/{CODE}/access", json={"groups": names}, headers=team)
        assert reply.status_code == 200, reply.text
    give(["project_team"])
    try:
        load_corpus()
        assert groups(CODE) == ["project_team"]
    finally:
        give(before)
