"""Load policies, the test people and the test queries into Postgres. Running it again changes nothing.

The files fill an empty database, and after that the database is the record (docs/data-model.md, "Files and the database").
A load never changes a document that a person has changed in the app. The audit log tells the two apart, because every
change in the app writes an event with the employee who made it. What a load itself changes is written there too, without one.

Policy files are one source. A connector for another source builds the same Document objects and calls
sync_documents(), so versions, access and search indexing behave the same wherever a policy comes from.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from psycopg.types.json import Jsonb

from engine.configs import index_key, read_definitions, sync_configs
from engine.db import Connection, owner_connection
from engine.embeddings import dimensions, embed
from engine.settings import ROOT

FRONT_MATTER = {"id", "title", "domain", "owner", "version", "status", "effective", "audience"}
OPTIONAL = {"superseded_by", "trust"}

# Made-up people for development and evaluation: one for each persona in the dataset, plus the special rights.
TEST_PEOPLE = [
    # sign-in subject, country, role, groups
    ("test-us", "US", "employee", ["all_employees"]),
    ("test-india", "IN", "employee", ["all_employees"]),
    ("test-warehouse", "US", "employee", ["all_employees"]),
    ("test-manager", "US", "employee", ["all_employees"]),
    ("test-newhire", "US", "employee", ["all_employees"]),
    ("test-remote", "US", "employee", ["all_employees"]),
    ("test-unspecified", None, "employee", ["all_employees"]),
    ("test-hr-partner", "US", "employee", ["all_employees", "hr_partners"]),
    ("test-reviewer", "US", "reviewer", ["all_employees"]),
    ("test-project-team", "US", "project_team", ["all_employees", "project_team"]),
]


class CorpusError(ValueError):
    pass


@dataclass(frozen=True)
class Document:
    external_id: str  # the same for every version of one document
    code: str
    title: str
    domain: str
    owner: str
    version: str
    trust: str
    effective: date
    superseded: bool
    groups: tuple[str, ...]
    sections: tuple[tuple[int, str, str], ...]  # number, heading, text

    @property
    def content_hash(self) -> str:
        parts = [self.title, self.trust, self.effective.isoformat(), self.sections]
        return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def read_file(path: Path) -> Document:
    try:
        before, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
        meta = dict(line.split(": ", 1) for line in front.strip().splitlines())
    except ValueError:
        raise CorpusError(f"{path.name}: cannot read the front matter") from None
    if before or not FRONT_MATTER <= set(meta) <= FRONT_MATTER | OPTIONAL:
        raise CorpusError(f"{path.name}: front matter needs {sorted(FRONT_MATTER)}, and may have {sorted(OPTIONAL)}")
    if meta["status"] not in {"current", "superseded"} or (meta["status"] == "superseded") != ("superseded_by" in meta):
        raise CorpusError(f"{path.name}: status must be current, or superseded together with superseded_by")
    sections = tuple(
        (int(number), heading.strip(), text.strip())
        for number, heading, text in re.findall(r"^## (\d+)\. (.+?)\n(.*?)(?=^## |\Z)", body, re.M | re.S)
    )
    if not sections:
        raise CorpusError(f"{path.name}: no numbered sections")
    if not (version := meta["version"].strip()):
        raise CorpusError(f"{path.name}: the version is empty")
    # hr-04-v1 is superseded by hr-04, so it is an older version of the document hr-04, not a document of its own.
    code = meta.get("superseded_by", meta["id"])
    return Document(
        external_id=code, code=code, title=meta["title"], domain=meta["domain"], owner=meta["owner"],
        version=version, trust=meta.get("trust", "internal"), effective=date.fromisoformat(meta["effective"]),
        superseded=meta["status"] == "superseded", groups=tuple(meta["audience"].split(",")), sections=sections,
    )


def sync_documents(db: Connection, kind: str, location: str, documents: list[Document]) -> dict[str, int]:
    """Make the database match the full list of documents from one source. Anything not in the list is marked deleted."""
    if not documents:
        raise CorpusError(f"no documents found in {location}. Refusing to delete everything that came from there")
    source = db.execute(
        "INSERT INTO source (kind, location) VALUES (%s, %s) "
        "ON CONFLICT (kind, location) DO UPDATE SET location = excluded.location RETURNING id",
        (kind, location),
    ).fetchone()["id"]
    run = db.execute(
        "INSERT INTO sync_run (source_id, items_seen, started_at) VALUES (%s, %s, clock_timestamp()) RETURNING id",
        (source, len(documents)),
    ).fetchone()["id"]
    # Older versions first, so that the current one replaces them.
    changed, done = 0, {}
    for d in sorted(documents, key=lambda d: (d.code, not d.superseded)):
        if changes := _sync_one(db, source, d):
            changed += 1
            done.setdefault(d.code, []).extend(changes)
    gone = db.execute(
        f"SELECT id, code FROM document d WHERE source_id = %s AND deleted_at IS NULL AND NOT external_id = ANY (%s) "  # noqa: S608
        f"AND NOT {_TOUCHED} ORDER BY id FOR UPDATE",
        (source, [d.external_id for d in documents]),
    ).fetchall()
    for row in gone:
        db.execute("UPDATE document SET deleted_at = now() WHERE id = %s", (row["id"],))
        changed += 1
        done.setdefault(row["code"], []).append("removed, because its file is gone")
    for code, changes in done.items():
        db.execute(
            "INSERT INTO audit_event (action, target, outcome, reason) VALUES ('document_loaded', %s, 'done', %s)",
            (f"document:{code}", ", ".join(changes)),
        )
    db.execute(
        "UPDATE sync_run SET items_changed = %s, completed_at = clock_timestamp() WHERE id = %s", (changed, run)
    )
    return {"seen": len(documents), "changed": changed}


# Whether a person has changed this document in the app: its access, or a version that they uploaded, approved, marked or
# published. engine/operations/documents.py writes one of these events for each of those.
_TOUCHED = """EXISTS (
  SELECT 1 FROM audit_event e WHERE e.employee_id IS NOT NULL AND starts_with(e.action, 'document_')
    AND (e.target = 'document:' || d.code
         OR e.target IN (SELECT 'document_version:' || v.id FROM document_version v WHERE v.document_id = d.id)))"""


def _sync_one(db: Connection, source: int, d: Document) -> list[str]:
    """What was changed, in words. Nothing is, if people have changed this document or it came from another source."""
    row = db.execute("SELECT * FROM document WHERE code = %s FOR UPDATE", (d.code,)).fetchone()
    if row and (
        row["source_id"] != source
        or db.execute(f"SELECT {_TOUCHED} AS touched FROM document d WHERE id = %s", (row["id"],)).fetchone()["touched"]  # noqa: S608
    ):
        return []
    changes = []
    if row is None:
        row = db.execute(
            "INSERT INTO document (source_id, external_id, code, title, domain, owner) "
            "VALUES (%s, %s, %s, %s, %s, %s) RETURNING *",
            (source, d.external_id, d.code, d.title, d.domain, d.owner),
        ).fetchone()
        changes.append("added")
    document = row["id"]
    if version := _add_version(db, document, d):
        changes.append(version)
    # The current version decides the title, the owner and who has access. Access belongs to the document.
    if not d.superseded:
        if db.execute(
            """UPDATE document SET title = %(title)s, domain = %(domain)s, owner = %(owner)s, deleted_at = NULL
               WHERE id = %(id)s
                 AND (title, domain, owner, deleted_at IS NULL) IS DISTINCT FROM (%(title)s, %(domain)s, %(owner)s, true)""",
            {"id": document, "title": d.title, "domain": d.domain, "owner": d.owner},
        ).rowcount:
            changes.append("title, domain and owner set as in the file")
        if set_access(db, document, d.groups):
            changes.append(f"access: {' and '.join(d.groups)}")
    return changes


def _add_version(db: Connection, document: int, d: Document) -> str | None:
    stored = db.execute(
        "SELECT * FROM document_version WHERE document_id = %s AND version = %s", (document, d.version)
    ).fetchone()
    if stored:
        if stored["content_hash"] != d.content_hash:
            raise CorpusError(f"{d.code} version {d.version} was edited after it was published. Give it a new version")
        if d.superseded and stored["superseded_at"] is None:
            db.execute("UPDATE document_version SET superseded_at = now() WHERE id = %s", (stored["id"],))
            return f"version {d.version} superseded"
        if not d.superseded and stored["superseded_at"] is not None:
            raise CorpusError(f"{d.code} version {d.version} was superseded. Publish it again under a new version")
        return None

    version = db.execute(
        """INSERT INTO document_version (document_id, version, title, trust, content_hash, effective_date)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
        (document, d.version, d.title, d.trust, d.content_hash, d.effective),
    ).fetchone()["id"]
    for number, heading, text in d.sections:
        db.execute(
            "INSERT INTO section (document_version_id, number, heading, text) VALUES (%s, %s, %s, %s)",
            (version, number, heading, text),
        )
    if not d.superseded:
        db.execute(
            "UPDATE document_version SET superseded_at = now() "
            "WHERE document_id = %s AND published_at IS NOT NULL AND superseded_at IS NULL",
            (document,),
        )
    db.execute(
        "UPDATE document_version SET approved_at = now(), published_at = now(), "
        "superseded_at = CASE WHEN %s THEN now() END WHERE id = %s",
        (d.superseded, version),
    )
    return f"version {d.version} {'stored as superseded' if d.superseded else 'published'}"


def _group(db: Connection, name: str) -> int:
    db.execute("INSERT INTO audience_group (name) VALUES (%s) ON CONFLICT DO NOTHING", (name,))
    return db.execute("SELECT id FROM audience_group WHERE name = %s", (name,)).fetchone()["id"]


def set_access(db: Connection, document_id: int, groups: tuple[str, ...]) -> bool:
    """Give a document to exactly these groups. Old grants stay in the table with the time they ended."""
    ids = [_group(db, name.strip()) for name in groups]
    revoked = db.execute(
        "UPDATE document_access SET revoked_at = now() "
        "WHERE document_id = %s AND revoked_at IS NULL AND NOT group_id = ANY (%s)",
        (document_id, ids),
    ).rowcount
    granted = db.execute(
        "INSERT INTO document_access (document_id, group_id) SELECT %s, unnest(%s::bigint[]) "
        "ON CONFLICT (document_id, group_id) WHERE revoked_at IS NULL DO NOTHING",
        (document_id, ids),
    ).rowcount
    return bool(revoked or granted)


# Search index ------------------------------------------------------------------------------------------------------

def chunk_section(text: str, chunking: dict) -> list[str]:
    """Split a section at line ends once it passes max_words. Most sections stay whole."""
    if chunking.get("strategy") != "section" or set(chunking) != {"strategy", "max_words"}:
        raise ValueError(f"unknown chunking {chunking}")
    chunks, current = [], []
    for line in text.splitlines():
        if current and len(" ".join([*current, line]).split()) > chunking["max_words"]:
            chunks.append("\n".join(current))
            current = []
        current.append(line)
    return [*chunks, "\n".join(current)]


def ensure_index(db: Connection, chunking: dict, embedding_model: str) -> int:
    """Return the index build for these settings, after adding chunks for every section that has none yet."""
    build = db.execute(
        "SELECT id FROM index_build WHERE chunking = %s AND embedding_model = %s", (Jsonb(chunking), embedding_model)
    ).fetchone() or db.execute(
        "INSERT INTO index_build (chunking, embedding_model, dimensions, started_at) "
        "VALUES (%s, %s, %s, clock_timestamp()) RETURNING id",
        (Jsonb(chunking), embedding_model, dimensions(embedding_model)),
    ).fetchone()
    missing = db.execute(
        """SELECT s.id, v.title, s.heading, s.text
           FROM section s JOIN document_version v ON v.id = s.document_version_id
           WHERE NOT EXISTS (SELECT 1 FROM chunk c WHERE c.section_id = s.id AND c.index_build_id = %s) ORDER BY s.id""",
        (build["id"],),
    ).fetchall()
    chunks = [
        (build["id"], row["id"], position, f"{row['title']}\n{row['heading']}\n{part}")
        for row in missing for position, part in enumerate(chunk_section(row["text"], chunking))
    ]
    if chunks:
        vectors = embed((chunk[3] for chunk in chunks), embedding_model)
        with db.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO chunk (index_build_id, section_id, position, text, embedding) VALUES (%s, %s, %s, %s, %s)",
                [(*chunk, vector) for chunk, vector in zip(chunks, vectors, strict=True)],
            )
    db.execute("UPDATE index_build SET completed_at = clock_timestamp() WHERE id = %s AND completed_at IS NULL", (build["id"],))
    return build["id"]


# People and test queries -------------------------------------------------------------------------------------------

def load_test_people(db: Connection) -> None:
    for subject, country, role, groups in TEST_PEOPLE:
        db.execute(
            "INSERT INTO employee (sign_in_subject, country, role) VALUES (%s, %s, %s) ON CONFLICT DO NOTHING",
            (subject, country, role),
        )
        employee = db.execute("SELECT id FROM employee WHERE sign_in_subject = %s", (subject,)).fetchone()["id"]
        for name in groups:
            # Added once only, so that a right revoked in a test or a demonstration stays revoked.
            db.execute(
                """INSERT INTO group_membership (employee_id, group_id) SELECT %(employee)s, %(group)s
                   WHERE NOT EXISTS (
                     SELECT 1 FROM group_membership WHERE employee_id = %(employee)s AND group_id = %(group)s)""",
                {"employee": employee, "group": _group(db, name)},
            )


def load_dataset(db: Connection, path: Path) -> str:
    """Store the test queries as a frozen dataset version. The same file is stored only once."""
    raw = path.read_bytes()
    content_hash = hashlib.sha256(raw).hexdigest()
    known = db.execute("SELECT label FROM dataset_version WHERE content_hash = %s", (content_hash,)).fetchone()
    if known:
        return known["label"]
    stored = db.execute("SELECT count(*) AS n FROM dataset_version").fetchone()["n"]
    label = f"v{stored + 1}"
    dataset = db.execute(
        "INSERT INTO dataset_version (label, content_hash) VALUES (%s, %s) RETURNING id", (label, content_hash)
    ).fetchone()["id"]
    sections = {
        row["ref"]: row["id"]
        for row in db.execute(
            """SELECT d.code || '#' || s.number AS ref, s.id FROM section s
               JOIN document_version v ON v.id = s.document_version_id AND v.published_at IS NOT NULL AND v.superseded_at IS NULL
               JOIN document d ON d.id = v.document_id AND d.deleted_at IS NULL"""
        )
    }
    for query in map(json.loads, raw.decode("utf-8").splitlines()):
        if query["human_verified"]:
            raise CorpusError(f"{query['id']}: human_verified is true, but the file does not say who checked it or when")
        if unknown := set(query["source_sections"]) - set(sections):
            raise CorpusError(f"{query['id']}: no published section {sorted(unknown)}")
        row = db.execute(
            """INSERT INTO test_query (dataset_version_id, code, domain, question, expected_outcome, difficulty, persona,
                 tags, split, reference_answer, source_sections, must_not_contain, origin)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (dataset, query["id"], query["domain"], query["question"], query["expected_behavior"], query["difficulty"],
             query["persona"], query["tags"], query["split"], query["reference_answer"], query["source_sections"],
             query["must_not_contain"], query["origin"]),
        ).fetchone()
        for fact in query["key_facts"]:
            db.execute(
                "INSERT INTO key_fact (test_query_id, section_id, quote) VALUES (%s, %s, %s)",
                (row["id"], sections[fact["section"]], fact["quote"]),
            )
    db.execute("UPDATE dataset_version SET frozen_at = now() WHERE id = %s", (dataset,))
    return label


def load_corpus(root: Path = ROOT / "corpus", dataset: Path | None = ROOT / "evals/dataset/queries.jsonl") -> dict:
    """Load everything the assistant and the evaluation need, in one transaction: all of it or none of it."""
    root = Path(root).resolve()
    documents = [read_file(path) for path in sorted(root.glob("*/*.md"))]
    location = root.relative_to(ROOT).as_posix() if root.is_relative_to(ROOT) else str(root)
    with owner_connection() as db:
        db.execute("SELECT pg_advisory_xact_lock(7261229)")  # two loads at once would do the same work twice
        result: dict = sync_documents(db, "files", location, documents)
        index_for = {
            index_key(d): ensure_index(db, d["index"]["chunking"], d["index"]["embedding_model"]) for d in read_definitions()
        }
        result["configs_created"] = sync_configs(db, index_for)
        load_test_people(db)
        result["dataset"] = load_dataset(db, dataset) if dataset else None
        counts = db.execute(
            """SELECT (SELECT count(*) FROM document WHERE deleted_at IS NULL) AS documents,
                      (SELECT count(*) FROM document_version) AS versions, (SELECT count(*) FROM section) AS sections,
                      (SELECT count(*) FROM chunk) AS chunks, (SELECT count(*) FROM test_query) AS test_queries,
                      (SELECT count(*) FROM key_fact) AS key_facts"""
        ).fetchone()
    return result | counts
