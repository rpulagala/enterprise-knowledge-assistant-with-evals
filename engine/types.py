"""The shapes every surface receives. These are the published contract of Phase 1."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict

Outcome = Literal[
    "answer", "clarify", "abstain_not_found", "escalate_human", "refuse_restricted",
    "refuse_personal_data", "refuse_injection", "refuse_unsafe", "service_error",
]
Surface = Literal["web", "mcp", "eval"]
Urgency = Literal["emergency", "distress"]
Rating = Literal["helpful", "not_helpful"]
Reason = Literal["incorrect", "incomplete", "not_what_i_asked", "skipped"]


class Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, protected_namespaces=())


class Employee(Frozen):
    id: int
    subject: str
    country: str | None
    role: Literal["employee", "reviewer", "project_team"]


class Section(Frozen):
    """A readable section of the published version of a document."""
    id: int
    ref: str  # such as "hr-01#3"
    document_code: str
    document_title: str
    version: str
    number: int
    heading: str
    text: str
    effective_date: date
    trust: Literal["internal", "third_party"]


class Citation(Frozen):
    position: int
    section_id: int
    ref: str
    document_title: str
    version: str
    heading: str
    effective_date: date
    trust: Literal["internal", "third_party"]
    quote: str  # word for word from the section. A citation whose quote was not found there is dropped


class Retrieved(Frozen):
    """One section that search considered, with its rank at each stage."""
    section: Section
    keyword_rank: int | None
    keyword_score: float | None
    vector_rank: int | None
    vector_score: float | None
    fused_rank: int
    fused_score: float
    sent_to_model: bool


class Usage(Frozen):
    input_tokens: int | None = None
    cached_tokens: int | None = None
    output_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd: Decimal | None = None  # None if it is unknown, never zero for that


class Answer(Frozen):
    id: int | None  # None only if the database could not store the answer
    question_id: int | None
    conversation_id: int | None
    outcome: Outcome
    text: str  # when urgent is set, this begins with the phone numbers
    citations: list[Citation]  # any outcome may have them, so only an empty list means that no source was used
    urgent: Urgency | None = None
    error_class: str | None = None  # set exactly when outcome is "service_error"
    output_check: str | None = None
    country_used: str | None
    config_label: str
    stand_in: bool = False  # True when no real model was called
    gateway_used: str | None = None
    model_served: str | None = None
    provider_served: str | None = None
    generation_id: str | None = None
    stop_reason: str | None = None
    usage: Usage = Usage()
    received_at: datetime
    retrieved_at: datetime | None = None
    reranked_at: datetime | None = None
    first_token_at: datetime | None = None
    completed_at: datetime
    retrieved: list[Retrieved] = []  # for evaluation and debugging, the HTTP API leaves it out


class AssistantConfig(Frozen):
    id: int
    label: str
    parent_id: int | None
    change_summary: str
    prompt: str
    prompt_hash: str
    gateway: Literal["openrouter", "claude"]
    model: str
    routing: dict
    effort: str | None
    search: dict
    reranker: str | None
    index_build_id: int
    embedding_model: str
    decision: str | None
    released_at: datetime | None  # of its latest release, see release_history() for all of them
    retired_at: datetime | None


class Release(Frozen):
    """One period during which a version was live. A version that came back has several."""
    id: int
    config_id: int
    config_label: str
    released_at: datetime
    retired_at: datetime | None  # None for the version that is live now


class Feedback(Frozen):
    id: int
    answer_id: int
    config_label: str  # the version that gave the answer
    rating: Rating
    reason: Reason | None
    note: str | None
    created_at: datetime  # when the answer was first rated
    updated_at: datetime


class Escalation(Frozen):
    id: int
    question_id: int
    answer_id: int | None
    team: str
    question: str  # as stored, with personal data removed
    sources: list[Citation]
    opened_at: datetime


class NotAllowed(Exception):
    """The employee is unknown or deactivated."""


class NotFound(Exception):
    """The row does not exist, or it is not this employee's. The caller is never told which."""
