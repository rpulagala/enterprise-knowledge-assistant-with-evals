"""Routes of the project and operations screens: overview, documents, monitoring, alerts, content gaps and running cost.

Everybody who is signed in may read the overview. A reviewer or the project team may read the rest, and only the project
team changes anything. The one exception is an approval, which a reviewer can give as well, because whoever uploads a version
may not approve it.
"""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from api.auth import SignedIn
from api.common import Body, Ceiling, ConsoleRoute, Id, ProjectTeam, Staff
from engine import Employee
from engine.operations import alerts, documents, gaps, monitoring, overview, runs
from engine.operations.access import Plain

router = APIRouter(prefix="/operations", tags=["operations"], route_class=ConsoleRoute)
Days = Annotated[int, Query(ge=1, le=90)]


@router.get("/overview")
def read_overview(person: SignedIn) -> overview.Overview:
    return overview.overview()


# Documents -----------------------------------------------------------------------------------------------------------


@router.get("/documents")
def list_documents(person: Staff) -> documents.Documents:
    return documents.list_documents(person)


class UploadBody(Body):
    content: str = Field(min_length=1, max_length=documents.MAX_UPLOAD, description="A Markdown file in the format of corpus/")
    trust: documents.Trust | None = Field(default=None, description="Overrides the mark in the file")


@router.post("/documents/versions", status_code=201)
def upload_version(body: UploadBody, person: ProjectTeam) -> documents.Uploaded:
    """Store a draft. The `id` in the file names the document. Nothing changes for employees until it is published.

    403 if you may not read the document, and 409 if this version number was already approved or published."""
    return documents.upload(body.content, person, body.trust)


@router.get("/documents/versions/{id}")
def read_version(id: Id, person: Staff) -> documents.VersionText:
    """The text, to check before approval. 404 if you may not read the document."""
    return documents.read_version(id, person)


@router.post("/documents/versions/{id}/approve")
def approve_version(id: Id, person: Staff) -> documents.Version:
    """403 if you may not read the document, or if you uploaded this version. It takes a second person."""
    return documents.approve(id, person)


class TrustBody(Body):
    trust: documents.Trust


@router.put("/documents/versions/{id}/trust")
def mark_version(id: Id, body: TrustBody, person: ProjectTeam) -> documents.Version:
    """Mark a file from outside the company. Only before it is published, and an approval is needed again."""
    return documents.set_trust(id, body.trust, person)


class Published(BaseModel):
    version: documents.Version
    rerun: documents.Rerun | None  # queued, not started


@router.post("/documents/versions/{id}/publish")
def publish_version(id: Id, person: ProjectTeam) -> Published:
    """Replace the current version. Dependent test queries are queued, and never started by this."""
    version, rerun = documents.publish(id, person)
    return Published(version=version, rerun=rerun)


class AccessBody(Body):
    groups: list[str] = Field(max_length=50, description="Exactly these groups may read it. An empty list means nobody")


class Access(BaseModel):
    code: Plain
    groups: list[Plain]


@router.put("/documents/{code}/access")
def change_access(code: str, body: AccessBody, person: ProjectTeam) -> Access:
    return Access(code=code, groups=documents.change_access(code, body.groups, person))


@router.get("/reruns")
def list_reruns(person: Staff) -> list[documents.Rerun]:
    return documents.waiting_reruns(person)


class RerunBody(Body):
    max_cost_usd: Ceiling


def _rerun(version_id: int, person: Employee) -> documents.Rerun:
    found = next((r for r in documents.waiting_reruns(person) if r.version_id == version_id), None)
    if found is None:
        raise documents.Conflict("no rerun is waiting for this version")
    if not found.dev_queries:
        raise documents.Conflict("only test queries depend on it, and those are scored at a release decision")
    return found


@router.get("/reruns/{version_id}/estimate")
def estimate_rerun(version_id: Id, person: ProjectTeam) -> runs.CostEstimate:
    return runs.plan(None, None, _rerun(version_id, person).dev_queries, 1, None)


@router.post("/reruns/{version_id}/start", status_code=202)
def start_rerun(version_id: Id, body: RerunBody, person: ProjectTeam) -> runs.Started:
    """COSTS MONEY, up to the ceiling. Runs the dev queries that depend on the version, with the live assistant."""
    return runs.start(
        None, None, _rerun(version_id, person).dev_queries, 1, body.max_cost_usd, None, person, document_version_id=version_id
    )


# Monitoring ----------------------------------------------------------------------------------------------------------


@router.get("/monitoring")
def read_monitoring(person: Staff, days: Days = 7) -> monitoring.Monitoring:
    """Six measures over the period, and the P95 of each of the last 24 hours. Without live answers every value is null."""
    return monitoring.monitoring(days)


@router.get("/alerts")
def list_alerts(person: Staff) -> list[alerts.Alert]:
    """Open ones first. Looks at the hours that ended since the last check before it answers."""
    alerts.check_alerts()
    return alerts.list_alerts()


@router.get("/gaps")
def list_gaps(person: Staff) -> gaps.Gaps:
    """Topics that the documents do not cover, most asked first. Groups new questions before it answers."""
    return gaps.list_gaps(person)


class DraftBody(Body):
    owner: str | None = Field(default=None, max_length=100)
    topic: str | None = Field(default=None, max_length=200)
    text: str | None = Field(default=None, max_length=4_000)


@router.post("/gaps/{id}/draft")
def draft_request(id: Id, body: DraftBody, person: ProjectTeam) -> gaps.Gap:
    """Write the request to the document owner. Whatever is left out is suggested. 403 if the topic is hidden from you."""
    return gaps.draft_request(id, person, body.owner, body.topic, body.text)


@router.post("/gaps/{id}/{step}")
def move_gap(id: Id, step: Literal["sent", "resolved"], person: ProjectTeam) -> gaps.Gap:
    """Record that the request was passed on, or that the topic is covered now. It delivers no message."""
    return gaps.mark(id, person, step)


class SampleBody(Body):
    max_cost_usd: Ceiling


class Sampling(BaseModel):
    waiting: int  # sampled answers that the judge is now asked about, one after the other


@router.get("/monitoring/sample/estimate")
def estimate_sample(person: ProjectTeam) -> runs.CostEstimate:
    """What the check below would cost now. Calls no model and marks no answer."""
    return monitoring.estimate_sample()


@router.post("/monitoring/sample", status_code=202)
def check_sample(body: SampleBody, person: ProjectTeam) -> Sampling:
    """COSTS MONEY, up to the ceiling. Draws 5% of last week's live answers and has the judge check their groundedness."""
    if monitoring.stand_in_requested():
        raise documents.Conflict("the stand-in is on, so there is no judge to ask")
    waiting = monitoring.draw_sample()
    if waiting:
        runs.in_background(lambda: monitoring.judge_sample(waiting, body.max_cost_usd), "live groundedness sample")
    return Sampling(waiting=len(waiting))


@router.get("/running-cost")
def read_running_cost(person: Staff, days: Days = 30) -> monitoring.RunningCost:
    """What live use really cost. `live` is false until there is some, and the impact model then keeps its assumption."""
    return monitoring.running_cost(days)
