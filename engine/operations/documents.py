"""Policies: what the assistant may use, who may read it, and which test queries depend on it.

A version moves in one direction: draft, approved, current, superseded. Publishing replaces the current version in one
transaction together with the search index, so no question ever sees two versions or none.

A rerun costs money, so publishing only queues it. The queue needs no table: a version that was published after the test
set was frozen, and that no run was started for, is waiting.
"""

from __future__ import annotations

import re
import tempfile
from dataclasses import replace
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from engine.corpus import CorpusError, Document, ensure_index, read_file, set_access
from engine.db import Connection, owner_connection
from engine.operations.access import EVERYONE, PROJECT, Cleared, Plain, Reader, require_reader
from engine.text import clean
from engine.types import Employee, NotFound

UPLOADS = "upload"  # the location of documents that were first added here. A sync of the corpus folder leaves them alone
MAX_UPLOAD = 200_000  # characters
DOMAINS = ("hr", "it", "policy")
CODE = r"^[a-z0-9][a-z0-9-]{0,59}$"
State = Literal["draft", "approved", "current", "superseded"]
Trust = Literal["internal", "third_party"]
Uploader = Literal["you", "a colleague", "not recorded"]


class Conflict(ValueError):
    """The request is well formed, and the present state of the row does not allow it."""


class Version(BaseModel):
    id: int
    version: Cleared
    title: Cleared
    state: State
    trust: Trust
    sections: int
    effective_date: date
    uploaded_at: datetime
    approved_at: datetime | None
    published_at: datetime | None
    superseded_at: datetime | None
    uploaded_by: Uploader  # whoever uploaded a version cannot approve it


class Rerun(BaseModel):
    """Queries that depend on a newly published version and have not run since. It starts only when a person starts it."""

    version_id: int
    document_code: Plain
    document_title: Cleared | None  # this and the version are None if you may not read the document
    version: Cleared | None
    published_at: datetime
    dev_queries: list[Plain]
    test_queries_held: int  # scored only at a release decision, so a rerun leaves them out


class DocumentRow(BaseModel):
    """The title, the owner and the versions come from the file, so they are left out if you may not read the document."""

    code: Plain
    title: Cleared | None
    domain: Plain
    owner: Cleared | None
    groups: list[Plain]  # who may read it. Empty means nobody
    restricted: bool  # not open to every employee
    trust: Trust | None  # of the current version
    sections: int  # in the current version
    sections_tested: int
    test_queries: int  # queries of the newest test set that need this document
    untested: bool
    current: Version | None
    versions: list[Version]  # newest first
    rerun: Rerun | None
    readable: bool  # whether you may open its text


class Documents(BaseModel):
    documents: list[DocumentRow]
    groups: list[Plain]
    dataset: Plain | None


class SectionText(BaseModel):
    number: int
    heading: Cleared
    text: Cleared


class VersionText(BaseModel):
    code: Plain
    version: Version
    content: list[SectionText]


class Uploaded(BaseModel):
    code: Plain
    version: Version
    notes: list[Plain]  # what in the file was not applied, and why


_VERSION = """
  SELECT v.id, v.document_id, d.code, v.version, v.title, v.trust, v.effective_date, v.uploaded_at, v.approved_at,
    v.published_at, v.superseded_at, (SELECT count(*) FROM section s WHERE s.document_version_id = v.id) AS sections,
    CASE WHEN v.superseded_at IS NOT NULL THEN 'superseded' WHEN v.published_at IS NOT NULL THEN 'current'
         WHEN v.approved_at IS NOT NULL THEN 'approved' ELSE 'draft' END AS state,
    (SELECT employee_id FROM audit_event WHERE action = 'document_uploaded' AND target = 'document_version:' || v.id
     ORDER BY id DESC LIMIT 1) AS uploader
  FROM document_version v JOIN document d ON d.id = v.document_id
"""
_DATASET = "(SELECT max(id) FROM dataset_version WHERE frozen_at IS NOT NULL)"


def _audit(db: Connection, person: Employee, action: str, target: str, reason: str | None = None) -> None:
    db.execute(
        "INSERT INTO audit_event (employee_id, action, target, outcome, reason) VALUES (%s, %s, %s, 'done', %s)",
        (person.id, action, target, reason),
    )


def _dependents(db: Connection) -> dict[str, dict]:
    """By document code: the queries of the newest test set that need it, and which of its sections they need."""
    rows = db.execute(
        f"""SELECT split_part(ref, '#', 1) AS code, array_agg(DISTINCT split_part(ref, '#', 2)) AS sections,
              array_agg(DISTINCT q.code) FILTER (WHERE q.split = 'dev') AS dev,
              count(DISTINCT q.code) FILTER (WHERE q.split = 'test') AS test
            FROM test_query q, unnest(q.source_sections) AS ref WHERE q.dataset_version_id = {_DATASET} GROUP BY 1"""  # noqa: S608
    )
    return {row["code"]: row | {"dev": sorted(row["dev"] or [])} for row in rows}


def _shown(row: dict, reader: Reader, viewer: Employee) -> Version:
    by = "not recorded" if row["uploader"] is None else "you" if row["uploader"] == viewer.id else "a colleague"
    readable = reader.may_read(row["code"])
    text = {key: reader.show(row[key], readable) for key in ("version", "title")}
    return Version(**row | text, uploaded_by=by)


def _waiting(db: Connection, dependents: dict[str, dict], reader: Reader) -> list[Rerun]:
    rows = db.execute(
        f"""SELECT v.id, d.code, v.title, v.version, v.published_at
            FROM document_version v JOIN document d ON d.id = v.document_id AND d.deleted_at IS NULL
            WHERE v.superseded_at IS NULL
              AND v.published_at > (SELECT created_at FROM dataset_version ORDER BY id LIMIT 1)
              AND NOT EXISTS (SELECT 1 FROM eval_run r WHERE r.document_version_id = v.id)
              AND {_DATASET} IS NOT NULL
            ORDER BY v.published_at"""  # noqa: S608
    ).fetchall()
    return [
        Rerun(
            version_id=r["id"],
            document_code=r["code"],
            document_title=reader.show(r["title"], True) if reader.may_read(r["code"]) else None,
            version=reader.show(r["version"], True) if reader.may_read(r["code"]) else None,
            published_at=r["published_at"],
            dev_queries=found["dev"],
            test_queries_held=found["test"],
        )
        for r in rows
        if (found := dependents.get(r["code"])) and (found["dev"] or found["test"])
    ]


def waiting_reruns(viewer: Employee) -> list[Rerun]:
    with owner_connection() as db:
        return _waiting(db, _dependents(db), Reader(db, viewer))


def list_documents(viewer: Employee) -> Documents:
    with owner_connection() as db:
        reader = Reader(db, viewer)
        needed = _dependents(db)
        waiting = {rerun.document_code: rerun for rerun in _waiting(db, needed, reader)}
        versions: dict[str, list[Version]] = {}
        for row in db.execute(f"{_VERSION} WHERE d.deleted_at IS NULL ORDER BY v.uploaded_at DESC, v.id DESC"):
            versions.setdefault(row["code"], []).append(_shown(row, reader, viewer))
        rows = db.execute(
            """SELECT d.code, d.title, d.domain, d.owner, coalesce((
                 SELECT array_agg(g.name ORDER BY g.name) FROM document_access a JOIN audience_group g ON g.id = a.group_id
                 WHERE a.document_id = d.id AND a.revoked_at IS NULL), '{}') AS groups
               FROM document d WHERE d.deleted_at IS NULL ORDER BY d.code"""
        ).fetchall()
        dataset = db.execute(f"SELECT label FROM dataset_version WHERE id = {_DATASET}").fetchone()  # noqa: S608
        groups = [row["name"] for row in db.execute("SELECT name FROM audience_group ORDER BY name")]
    documents = []
    for row in rows:
        own = versions.get(row["code"], [])
        current = next((v for v in own if v.state == "current"), None)
        found = needed.get(row["code"])
        uses = len(found["dev"]) + found["test"] if found else 0
        readable = reader.may_read(row["code"])
        text = {key: reader.show(row[key], True) if readable else None for key in ("title", "owner")}
        documents.append(
            DocumentRow(
                **row | text,
                restricted=EVERYONE not in row["groups"],
                trust=current and current.trust,
                sections=current.sections if current else 0,
                sections_tested=len(found["sections"]) if found else 0,
                test_queries=uses,
                untested=not uses,
                current=current if readable else None,
                versions=own if readable else [],
                rerun=waiting.get(row["code"]),
                readable=readable,
            )
        )
    return Documents(documents=documents, groups=groups, dataset=dataset and dataset["label"])


def _version(db: Connection, version_id: int, lock: bool = False) -> dict:
    if lock:  # the document first, so that two people never publish two versions of it at once
        db.execute(
            "SELECT 1 FROM document WHERE id = (SELECT document_id FROM document_version WHERE id = %s) FOR UPDATE", (version_id,)
        )
    row = db.execute(f"{_VERSION} WHERE v.id = %s AND d.deleted_at IS NULL", (version_id,)).fetchone()
    if row is None:
        raise NotFound("version")
    return row


def _content(db: Connection, version_id: int) -> list[dict]:
    return db.execute(
        "SELECT number, heading, text FROM section WHERE document_version_id = %s ORDER BY number", (version_id,)
    ).fetchall()


def read_version(version_id: int, viewer: Employee) -> VersionText:
    """The text of any version, for the person who has to approve it. A closed document is reported as not found."""
    with owner_connection() as db:
        row, reader = _version(db, version_id), Reader(db, viewer)
        if not reader.may_read(row["code"]):
            raise NotFound("version")
        content = [
            SectionText(number=s["number"], heading=reader.show(s["heading"], True), text=reader.show(s["text"], True))
            for s in _content(db, version_id)
        ]
        return VersionText(code=row["code"], version=_shown(row, reader, viewer), content=content)


def _parse(text: str) -> Document:
    text = clean(text.replace("\r\n", "\n").removeprefix("\ufeff")) + "\n"
    if len(text) > MAX_UPLOAD:
        raise CorpusError(f"the file can have at most {MAX_UPLOAD:,} characters")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "upload.md"
        path.write_text(text, encoding="utf-8")
        try:
            found = read_file(path)
        except CorpusError as error:  # it begins with the name of our temporary file, which means nothing to the person
            raise CorpusError(str(error).removeprefix(f"{path.name}: ")) from None
    if found.superseded:
        raise CorpusError("status must be current. The old version is superseded when the new one is published")
    if len({number for number, _, _ in found.sections}) != len(found.sections):
        raise CorpusError("two sections have the same number")
    return found


def upload(text: str, person: Employee, trust: Trust | None = None) -> Uploaded:
    """Store a file in the corpus format as a draft. The `id` in it names the document. Its text is data and is never obeyed.

    Only somebody who may read a document adds a version to it. An upload replaces a draft with the same version number, and
    never a version that somebody has approved, not even if that approval was taken back.
    """
    new = _parse(text)
    if not re.fullmatch(CODE, new.code):
        raise CorpusError("id may have small letters, digits and hyphens")
    trust = trust or new.trust
    if trust not in ("internal", "third_party"):
        raise CorpusError("trust must be internal or third_party")
    if new.domain not in DOMAINS:
        raise CorpusError(f"domain must be one of {', '.join(DOMAINS)}")
    notes = []
    with owner_connection() as db:
        document = db.execute("SELECT * FROM document WHERE code = %s FOR UPDATE", (new.code,)).fetchone()
        if document is None:
            unknown = set(new.groups) - {r["name"] for r in db.execute("SELECT name FROM audience_group")}
            if unknown:
                raise CorpusError(f"no such group: {', '.join(sorted(unknown))}")
            if not set(new.groups) & _groups_of(db, person):
                raise PermissionError(
                    "none of your groups is in the audience of this file, so you could not read the document. "
                    "Somebody who will be able to read it has to upload it"
                )
            source = db.execute(
                "INSERT INTO source (kind, location) VALUES ('files', %s) "
                "ON CONFLICT (kind, location) DO UPDATE SET location = excluded.location RETURNING id",
                (UPLOADS,),
            ).fetchone()["id"]
            document = db.execute(
                """INSERT INTO document (source_id, external_id, code, title, domain, owner) VALUES (%s, %s, %s, %s, %s, %s)
                   RETURNING *""",
                (source, new.code, new.code, new.title, new.domain, new.owner),
            ).fetchone()
            set_access(db, document["id"], new.groups)
        else:
            require_reader(db, new.code, person)
            if document["deleted_at"]:
                raise Conflict("this document was removed at its source")
            groups = {
                r["name"]
                for r in db.execute(
                    """SELECT g.name FROM document_access a JOIN audience_group g ON g.id = a.group_id
                   WHERE a.document_id = %s AND a.revoked_at IS NULL""",
                    (document["id"],),
                )
            }
            if groups != set(new.groups):
                notes.append("The audience in the file differs. Access stays as it is until you change it for the document.")
            if (new.owner, new.domain) != (document["owner"], document["domain"]):
                notes.append("The owner or domain in the file differs. Both stay as they are.")
        document_id = document["id"]
        same = db.execute(
            "SELECT * FROM document_version WHERE document_id = %s AND version = %s", (document_id, new.version)
        ).fetchone()
        if same and same["published_at"]:
            raise Conflict(f"version {new.version} was already published. Give the file a new version number")
        if same and same["approved_at"]:
            raise Conflict(
                f"version {new.version} is already approved, and no upload replaces that. Give the file a new version number"
            )
        # A changed mark takes an approval back, and the text that somebody approved is kept all the same.
        if (
            same
            and db.execute(
                "SELECT 1 FROM audit_event WHERE action = 'document_approved' AND target = %s",
                (f"document_version:{same['id']}",),
            ).fetchone()
        ):
            raise Conflict(
                f"version {new.version} was approved before its mark was changed, and approved text is never replaced. "
                "Give the file a new version number"
            )
        if db.execute(
            "SELECT 1 FROM document_version WHERE document_id = %s AND content_hash = %s AND superseded_at IS NULL "
            "AND published_at IS NOT NULL",
            (document_id, _hash(new, trust)),
        ).fetchone():
            raise Conflict("the file is the same as the current version")
        if same:
            db.execute(
                "DELETE FROM chunk WHERE section_id IN (SELECT id FROM section WHERE document_version_id = %s)", (same["id"],)
            )
            db.execute("DELETE FROM section WHERE document_version_id = %s", (same["id"],))
            db.execute("DELETE FROM document_version WHERE id = %s", (same["id"],))
            notes.append(f"It replaces the earlier copy of version {new.version}, which nobody had approved.")
        version = db.execute(
            """INSERT INTO document_version (document_id, version, title, trust, content_hash, effective_date)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING id""",
            (document_id, new.version, new.title, trust, _hash(new, trust), new.effective),
        ).fetchone()["id"]
        for number, heading, body in new.sections:
            db.execute(
                "INSERT INTO section (document_version_id, number, heading, text) VALUES (%s, %s, %s, %s)",
                (version, number, heading, body),
            )
        _audit(db, person, "document_uploaded", f"document_version:{version}")
        return Uploaded(code=new.code, version=_read(db, version, person), notes=notes)


def _groups_of(db: Connection, person: Employee) -> set[str]:
    rows = db.execute(
        "SELECT g.name FROM group_membership m JOIN audience_group g ON g.id = m.group_id "
        "WHERE m.employee_id = %s AND m.revoked_at IS NULL",
        (person.id,),
    )
    return {row["name"] for row in rows}


def _read(db: Connection, version_id: int, person: Employee) -> Version:
    return _shown(_version(db, version_id), Reader(db, person), person)


def _hash(document: Document, trust: Trust) -> str:
    return replace(document, trust=trust).content_hash


def approve(version_id: int, person: Employee) -> Version:
    """Confirm that the text is right. It takes somebody who may read the document and who did not upload this version, so no
    text reaches employees on the word of one person."""
    with owner_connection() as db:
        row = _version(db, version_id, lock=True)
        require_reader(db, row["code"], person)
        if (state := row["state"]) != "draft":
            raise Conflict(f"only a draft can be approved, and this version is {state}")
        if row["uploader"] is None:
            raise Conflict("it is not recorded who uploaded this version, so nobody can approve it. Upload it again")
        if row["uploader"] == person.id:
            raise PermissionError("you uploaded this version, so a colleague who may read the document has to approve it")
        db.execute("UPDATE document_version SET approved_at = now() WHERE id = %s", (version_id,))
        _audit(db, person, "document_approved", f"document_version:{version_id}")
        return _read(db, version_id, person)


def set_trust(version_id: int, trust: Trust, person: Employee) -> Version:
    """Mark a file as coming from outside the company. A published version is fixed, so upload a new version for that."""
    with owner_connection() as db:
        row = _version(db, version_id, lock=True)
        require_reader(db, row["code"], person)
        if row["state"] not in ("draft", "approved"):
            raise Conflict("a published version is never changed. Upload a new version with the right mark")
        sections = _content(db, version_id)
        content = Document(
            "",
            "",
            row["title"],
            "",
            "",
            row["version"],
            trust,
            row["effective_date"],
            False,
            (),
            tuple((s["number"], s["heading"], s["text"]) for s in sections),
        )
        # An approval was given for a file with the other mark, so it is needed again.
        db.execute(
            "UPDATE document_version SET trust = %s, content_hash = %s, approved_at = CASE WHEN trust = %s THEN approved_at END "
            "WHERE id = %s",
            (trust, content.content_hash, trust, version_id),
        )
        _audit(db, person, "document_trust_set", f"document_version:{version_id}", trust)
        return _read(db, version_id, person)


def publish(version_id: int, person: Employee) -> tuple[Version, Rerun | None]:
    """Make an approved version the one that answers use. The old one is kept and never used again. Runs no query."""
    with owner_connection() as db:
        row = _version(db, version_id, lock=True)
        require_reader(db, row["code"], person)
        if row["state"] != "approved":
            state = row["state"]
            raise Conflict("a draft needs approval first" if state == "draft" else f"this version is already {state}")
        if row["effective_date"] > datetime.now(UTC).date():
            raise Conflict(f"it takes effect on {row['effective_date']}, and answers would say that it already has")
        for build in db.execute("SELECT chunking, embedding_model FROM index_build ORDER BY id").fetchall():
            ensure_index(db, build["chunking"], build["embedding_model"])
        db.execute(
            "UPDATE document_version SET superseded_at = now() "
            "WHERE document_id = %s AND published_at IS NOT NULL AND superseded_at IS NULL",
            (row["document_id"],),
        )
        db.execute("UPDATE document_version SET published_at = now() WHERE id = %s", (version_id,))
        db.execute("UPDATE document SET title = %s WHERE id = %s", (row["title"], row["document_id"]))
        _audit(db, person, "document_published", f"document_version:{version_id}")
        waiting = _waiting(db, _dependents(db), Reader(db, person))
        return _read(db, version_id, person), next((r for r in waiting if r.version_id == version_id), None)


def change_access(code: str, groups: list[str], person: Employee) -> list[str]:
    """Give a document to exactly these groups. Search reads the grants inside its query, so the next question obeys it.

    Only somebody who may read it can do this, or anyone on the project team could open it to themselves. So somebody on the
    project team has to be able to read it afterwards as well, because nobody else could give it back.
    """
    groups = sorted(set(groups))
    with owner_connection() as db:
        document = db.execute("SELECT id FROM document WHERE code = %s AND deleted_at IS NULL FOR UPDATE", (code,)).fetchone()
        if document is None:
            raise NotFound("document")
        require_reader(db, code, person)
        known = {r["name"] for r in db.execute("SELECT name FROM audience_group")}
        if unknown := set(groups) - known:
            raise ValueError(f"no such group: {', '.join(sorted(unknown))}")
        if not db.execute(
            """SELECT 1 FROM employee e JOIN group_membership m ON m.employee_id = e.id AND m.revoked_at IS NULL
               JOIN audience_group g ON g.id = m.group_id
               WHERE e.role = ANY (%s) AND e.deactivated_at IS NULL AND g.name = ANY (%s)""",
            (list(PROJECT), groups),
        ).fetchone():
            raise Conflict(
                "after this change nobody on the project team could read it, so nobody could undo this. "
                "Keep a group with a member of the project team in it"
            )
        if set_access(db, document["id"], tuple(groups)):
            _audit(db, person, "document_access_changed", f"document:{code}", ", ".join(groups) or "nobody")
    return groups


__all__ = [
    "Conflict",
    "CorpusError",
    "approve",
    "change_access",
    "list_documents",
    "publish",
    "read_version",
    "set_trust",
    "upload",
    "waiting_reruns",
]
