"""The counts and the keyword baseline on the Overview screen."""

from __future__ import annotations

import importlib
import json
import sys
from functools import cache

from pydantic import BaseModel

from engine.db import owner_connection
from engine.operations.access import Plain
from engine.settings import ROOT
from evals.runner.targets import TARGETS


class Level(BaseModel):
    difficulty: Plain  # easy, medium or hard
    queries: int
    found: float  # share of queries with every needed section in the top five


class Baseline(BaseModel):
    """Plain keyword search over the dev split. Measured by the code of scripts/audit_dataset.py, without any model."""

    queries: int
    found: float
    levels: list[Level]


class Overview(BaseModel):
    dataset: Plain | None
    test_queries: int
    required_facts: int
    current_documents: int
    superseded_versions: int
    dimensions: int
    baseline: Baseline


def overview() -> Overview:
    with owner_connection() as db:
        row = db.execute(
            """WITH d AS (SELECT id, label FROM dataset_version WHERE frozen_at IS NOT NULL ORDER BY id DESC LIMIT 1)
               SELECT (SELECT label FROM d) AS dataset,
                 (SELECT count(*) FROM test_query WHERE dataset_version_id = (SELECT id FROM d)) AS test_queries,
                 (SELECT count(*) FROM key_fact f JOIN test_query q ON q.id = f.test_query_id
                  WHERE q.dataset_version_id = (SELECT id FROM d)) AS required_facts,
                 (SELECT count(*) FROM document_version v JOIN document x ON x.id = v.document_id AND x.deleted_at IS NULL
                  WHERE v.published_at IS NOT NULL AND v.superseded_at IS NULL) AS current_documents,
                 (SELECT count(*) FROM document_version WHERE superseded_at IS NOT NULL) AS superseded_versions"""
        ).fetchone()
    return Overview(**row, dimensions=len(TARGETS) + 1, baseline=baseline())  # business impact is the eighth, and not a gate


@cache
def baseline() -> Baseline:
    """Worked out from the files in the repository once per process, so it cannot differ from what the script prints."""
    folder = str(ROOT / "scripts")
    sys.path.insert(0, folder)  # the scripts import each other by their plain names
    try:
        audit = importlib.import_module("audit_dataset")
    finally:
        sys.path.remove(folder)
    sections = [s for s in audit.load_sections().values() if s.status == "current" and s.audience == "all_employees"]
    lines = (ROOT / "evals/dataset/queries.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [r for r in map(json.loads, lines) if r["split"] == "dev" and r["expected_behavior"] == "answer"]
    index = audit.BM25(sections)
    groups = {level: [r for r in rows if r["difficulty"] == level] for level in ("easy", "medium", "hard")}
    return Baseline(
        queries=len(rows),
        found=audit.recall(rows, index, 5),
        levels=[
            Level(difficulty=level, queries=len(group), found=audit.recall(group, index, 5)) for level, group in groups.items()
        ],
    )
