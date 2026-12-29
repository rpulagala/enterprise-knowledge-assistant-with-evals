"""Who may do what in the console, and whose text a colleague may see there.

A reviewer or project member does not gain the right to read a restricted document. The console shows questions, notes,
drafts and answers of other people, and any of them can repeat something from one. Looking for the figures does not work,
because a figure can be written in many ways, and hiding a correct guess confirms it. So the rule is about access and never
about content (docs/data-model.md, "Who may see text that people write"), and Reader is the only place that applies it.

It cannot be forgotten. In a reply model, text is either Plain, which says that no colleague wrote it, or Cleared, which only
a Reader makes. ConsoleRoute in api/common.py and build() in mcp_server/tools.py refuse to start with any other text.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Iterable
from datetime import date, datetime
from types import NoneType, UnionType
from typing import Annotated, Any, Literal, Union, get_args, get_origin, get_type_hints, overload

from pydantic import BaseModel, GetCoreSchemaHandler, GetJsonSchemaHandler
from pydantic_core import CoreSchema, core_schema

from engine.db import Connection
from engine.types import Employee, NotAllowed

STAFF = ("reviewer", "project_team")
PROJECT = ("project_team",)
EVERYONE = "all_employees"
HIDDEN = "[Hidden: its author could read documents that you may not read, or its source is not known]"


def require(employee: Employee, roles: tuple[str, ...]) -> Employee:
    if employee.role not in roles:
        raise NotAllowed("this needs another role")
    return employee


def closed_documents(db: Connection, employee_id: int) -> frozenset[str]:
    """Codes of the documents that this person has no active grant for, whatever the version."""
    rows = db.execute(
        """SELECT d.code FROM document d WHERE NOT EXISTS (
             SELECT 1 FROM document_access a JOIN group_membership m ON m.group_id = a.group_id AND m.revoked_at IS NULL
             WHERE a.document_id = d.id AND a.revoked_at IS NULL AND m.employee_id = %s)""",
        (employee_id,),
    )
    return frozenset(row["code"] for row in rows)


def require_reader(db: Connection, code: str, person: Employee) -> None:
    """Nobody decides who may read a text, or whether it is right, without the right to read it."""
    if code in closed_documents(db, person.id):
        raise PermissionError("you may not read this document, so only somebody who may can change it")


QUERY_CODE = r"[A-Z]{2}-\d{3}(?: \(repetition \d+\))?"


def hide_codes(text: str, hidden: Collection[str]) -> str:
    """The text without the names of these test queries. A list of names keeps the others and says how many are missing."""

    def shorten(found: re.Match) -> str:
        names = found[0].split(", ")
        kept = [name for name in names if name.split(" ")[0] not in hidden]
        if not (missing := len(names) - len(kept)):
            return found[0]
        what = "query that still waits" if missing == 1 else "queries that still wait"
        rest = f"{missing} {what} for human review"
        return f"{', '.join(kept)} and {rest}" if kept else rest

    return re.sub(rf"\b{QUERY_CODE}(?:, {QUERY_CODE})*", shorten, text)


# Text in replies -----------------------------------------------------------------------------------------------------


class _NotFromAColleague:
    """Marks text of the system itself, or of the person who gets the reply."""


Plain = Annotated[str, _NotFromAColleague()]  # codes, labels, names of models, messages of the system
Settings = Annotated[dict[str, object], _NotFromAColleague()]  # of an assistant version, from the files of the repository


class Cleared(str):
    """Text that a Reader has decided on: the text itself, or HIDDEN. Only this module makes one."""

    __slots__ = ()

    @classmethod
    def __get_pydantic_core_schema__(cls, source: type, handler: GetCoreSchemaHandler) -> CoreSchema:
        # An instance and never a plain str. It stays one in model_dump(), and is a string in JSON.
        as_text = core_schema.plain_serializer_function_ser_schema(
            str.__str__, return_schema=core_schema.str_schema(), when_used="json"
        )
        return core_schema.is_instance_schema(cls, serialization=as_text)

    @classmethod
    def __get_pydantic_json_schema__(cls, schema: CoreSchema, handler: GetJsonSchemaHandler) -> dict[str, Any]:
        return {"type": "string"}


def undecided_text(kind: object, where: str = "reply") -> list[str]:
    """Where a type of reply can hold text that is neither Plain nor Cleared. The models of evals.runner hold none that a
    person wrote: scores, codes of queries and sentences of the program."""
    found: list[str] = []
    seen: set[type] = set()

    def look(kind: object, where: str) -> None:
        if get_origin(kind) is Annotated:
            inner, *marks = get_args(kind)
            if not any(isinstance(mark, _NotFromAColleague) for mark in marks):
                look(inner, where)
        elif get_origin(kind) is Literal or kind is Cleared or kind is None or kind is NoneType:
            pass
        elif get_origin(kind) in (list, dict, tuple, set, frozenset, Union, UnionType):
            for part in get_args(kind):
                if part is not Ellipsis:
                    look(part, where)
        elif isinstance(kind, type) and issubclass(kind, BaseModel):
            if kind in seen or kind.__module__.startswith("evals.runner"):
                return
            seen.add(kind)
            runner = [base for base in kind.__mro__ if base.__module__.startswith("evals.runner")]
            theirs = {name for base in runner for name in base.__annotations__}
            for name, part in get_type_hints(kind, include_extras=True).items():
                if name in kind.model_fields and name not in theirs:
                    look(part, f"{where}.{name}")
        elif not (isinstance(kind, type) and issubclass(kind, int | float | date)):
            found.append(where)

    look(kind, where)
    return found


def require_decided(kind: object, name: str) -> None:
    if found := undecided_text(kind):
        raise TypeError(f"{name}: say for {', '.join(found)} whether the text is Plain or Cleared (engine/operations/access.py)")


# The rule ------------------------------------------------------------------------------------------------------------


def _periods(db: Connection, documents: Iterable[str]) -> list[dict]:
    """When each employee could read each of these documents, by the times on their groups and on the grants."""
    return db.execute(
        """SELECT m.employee_id, d.code, greatest(m.granted_at, a.granted_at) AS since, least(m.revoked_at, a.revoked_at) AS until
           FROM document d JOIN document_access a ON a.document_id = d.id JOIN group_membership m ON m.group_id = a.group_id
           WHERE d.code = ANY (%s)
             AND greatest(m.granted_at, a.granted_at) <= coalesce(least(m.revoked_at, a.revoked_at), 'infinity')""",
        (list(documents),),
    ).fetchall()


def _during(period: dict, at: datetime) -> bool:
    return period["since"] <= at and (period["until"] is None or at <= period["until"])


class Reader:
    """Decides for one viewer which text of other people to pass on. What it does not know, it hides."""

    def __init__(self, db: Connection, viewer: Employee) -> None:
        self._db = db
        self._viewer = viewer.id
        self.closed = closed_documents(db, viewer.id)
        self._open = {row["code"] for row in db.execute("SELECT code FROM document")} - self.closed
        self._beyond: dict[int, list[dict]] = {}  # by author: when they could read something that the viewer may not
        for period in _periods(db, self.closed):
            self._beyond.setdefault(period["employee_id"], []).append(period)
        self._once: dict[str, list[dict]] = {}  # by closed document: when it was open to a group that the viewer is in now
        for grant in db.execute(
            """SELECT d.code, a.granted_at AS since, a.revoked_at AS until
               FROM document d JOIN document_access a ON a.document_id = d.id
               JOIN group_membership m ON m.group_id = a.group_id AND m.revoked_at IS NULL
               WHERE d.code = ANY (%s) AND m.employee_id = %s""",
            (list(self.closed), viewer.id),
        ):
            self._once.setdefault(grant["code"], []).append(grant)

    def may_read(self, ref: str) -> bool:
        """ref is the code of a document, or of a section such as hr-01#3."""
        return ref.split("#")[0] in self._open

    def may_read_all(self, refs: Iterable[str]) -> bool:
        return all(self.may_read(ref) for ref in refs)

    def may_see_text_of(self, author: int | None, at: datetime | None) -> bool:
        """Whether the viewer wrote it, or the groups of the viewer can read, or could read at that time, every document that
        its author could read then. Closing a document later therefore hides nothing that its readers could see anyway."""
        if author is None or at is None:
            return False
        if author == self._viewer:
            return True
        return all(
            any(_during(grant, at) for grant in self._once.get(period["code"], ()))
            for period in self._beyond.get(author, ())
            if _during(period, at)
        )

    @overload
    def show(self, text: str, allowed: bool) -> Cleared: ...
    @overload
    def show(self, text: None, allowed: bool) -> None: ...
    def show(self, text: str | None, allowed: bool) -> Cleared | None:
        """Text made from sources that the caller has asked this Reader about. It is hidden whole or not at all."""
        if text is None:
            return None
        return Cleared(text if allowed else HIDDEN)

    def written(self, text: str | None, author: int | None, at: datetime | None) -> Cleared | None:
        return self.show(text, self.may_see_text_of(author, at))

    def closed_answers(self, answer_ids: Collection[int]) -> set[int]:
        """Those that the model wrote with a section in front of it that the viewer may not read."""
        rows = self._db.execute(
            """SELECT DISTINCT r.answer_id AS id FROM retrieved_section r JOIN section s ON s.id = r.section_id
               JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id
               WHERE r.answer_id = ANY (%s) AND r.sent_to_model AND NOT d.code = ANY (%s)""",
            (list(answer_ids), list(self._open)),
        )
        return {row["id"] for row in rows}


def reading_rights(db: Connection) -> Callable[[int, datetime], frozenset[tuple[str, frozenset[str]]]]:
    """For an author and a time: the documents that they could read and that were not open to every employee then, each with
    the groups that could read it then. Two texts with the same answer are hidden from the same people, whatever happens to
    the access later, so only those may stand under one heading."""
    grants: dict[str, list[dict]] = {}
    for row in db.execute(
        """SELECT d.code, g.name, a.granted_at AS since, a.revoked_at AS until
           FROM document d JOIN document_access a ON a.document_id = d.id JOIN audience_group g ON g.id = a.group_id"""
    ):
        grants.setdefault(row["code"], []).append(row)
    by_author: dict[int, list[dict]] = {}
    for period in _periods(db, [code for code, given in grants.items() if any(g["name"] != EVERYONE for g in given)]):
        by_author.setdefault(period["employee_id"], []).append(period)

    def rights(author: int, at: datetime) -> frozenset[tuple[str, frozenset[str]]]:
        found = {
            p["code"]: frozenset(g["name"] for g in grants[p["code"]] if _during(g, at))
            for p in by_author.get(author, ())
            if _during(p, at)
        }
        return frozenset((code, groups) for code, groups in found.items() if EVERYONE not in groups)

    return rights
