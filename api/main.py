"""The HTTP API. Each route signs the caller in, calls the engine and returns what it gives back.

Start it as ops/server.py says, so that the off switch works and the log holds nothing that a person typed.

Every error from /ask also carries `safety_notice`. A person in danger must see the phone numbers even when they are not
signed in, the message is too long, the database is down or something fails that nobody thought of. It is fixed text and never
policy content.

POST /safety-notice shows that text before /ask has answered. It needs neither a sign-in nor the database.
The console routes are in api/evaluation.py and api/operations.py.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Annotated

import anyio.to_thread
import psycopg
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.routing import APIRoute
from psycopg_pool import PoolTimeout
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from api import evaluation, operations
from api.auth import DevelopmentSignIn, NoSignIn, SignedIn, development_sign_in_enabled
from api.urgent import in_time
from engine import (
    Answer,
    Employee,
    Escalation,
    Feedback,
    NotAllowed,
    NotFound,
    Section,
    ask,
    get_employee,
    notice_without_answer,
    open_escalation,
    open_section,
    record_feedback,
    safety,
)
from engine.answer import MAX_QUESTION
from engine.db import ask_connection
from engine.operations.alerts import check_alerts
from engine.settings import env, worker_threads
from engine.standin import enable_if_requested
from engine.types import Rating, Reason, Urgency

log = logging.getLogger(__name__)
ALERT_CHECK = 300  # seconds

Id = Annotated[int, Field(gt=0, lt=2**63)]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SignInBody(Body):
    subject: str


class Token(BaseModel):
    token: str
    warning: str = "Development sign-in. Not for production."


class AskBody(Body):
    question: str = Field(min_length=1, max_length=MAX_QUESTION)
    conversation_id: Id | None = None
    question_id: Id | None = None  # to try a question again that ended as "service_error". It takes the same words


class NoticeBody(BaseModel):
    """Lenient on purpose: whatever arrives, the reply has the phone numbers."""

    question: str = ""
    country: str | None = None  # of the signed-in person. Without it, the text has the crisis line of each country


class SafetyNotice(BaseModel):
    urgent: Urgency | None
    notice: str | None  # show it at once, above everything. None if the words signal no danger
    standing: str  # goes under every message that says the service is not working


class Status(BaseModel):
    development_sign_in: bool
    stand_in: bool  # no real model answers, so nothing on any screen says anything about quality
    sample_data: bool  # a test program made up scores or employee questions in this database. Say so on every screen


class FeedbackBody(Body):
    answer_id: Id
    rating: Rating
    reason: Reason | None = None
    note: str | None = Field(default=None, max_length=2_000)


class EscalationBody(Body):
    question_id: Id
    answer_id: Id | None = None


def _question_in(body: bytes) -> str:
    """The question in a request that may be malformed in any way."""
    try:
        sent = json.loads(body)
    except (ValueError, RecursionError):
        return body.decode("utf-8", "replace")
    question = sent.get("question") if isinstance(sent, dict) else None
    return question if isinstance(question, str) else json.dumps(sent, ensure_ascii=False)


class AskRoute(APIRoute):
    """Works out the safety notice before anything that can fail or wait: sign-in, validation, a worker thread, the database."""

    def get_route_handler(self) -> Callable:
        answer = super().get_route_handler()

        async def handle(request: Request) -> Response:
            notice = request.state.safety_notice = notice_without_answer(_question_in(await request.body()))
            try:
                if notice == safety.standing():
                    return await answer(request)
                return await in_time(lambda: answer(request)) or _error(request, "the service is busy, try again soon", 503)
            except (StarletteHTTPException, RequestValidationError, NotFound, NotAllowed, ValueError, psycopg.Error, PoolTimeout):
                raise  # each has a handler below, which adds the notice
            except Exception as error:
                log.error("ask failed: %s", type(error).__name__)
                return _error(request, "the service is not available, try again soon", 503)
        return handle


def _error(request: Request, detail: object, status: int, headers: dict[str, str] | None = None) -> JSONResponse:
    content = {"detail": detail}
    if notice := getattr(request.state, "safety_notice", None):
        content["safety_notice"] = notice
    return JSONResponse(content, status, headers)


@asynccontextmanager
async def _watch(app: FastAPI) -> AsyncIterator[None]:
    """Set the number of worker threads, and look for alerts every five minutes, so that one opens although nobody has the
    screen open."""
    try:
        threads = worker_threads()
    except ValueError as error:  # in our own words, because the log leaves out the message of an exception
        log.critical("The API does not start: %s", error)
        raise
    anyio.to_thread.current_default_thread_limiter().total_tokens = threads

    async def loop() -> None:
        while True:
            try:
                await asyncio.to_thread(check_alerts)
            except Exception as error:
                log.error("the alert check failed: %s", type(error).__name__)
            await asyncio.sleep(ALERT_CHECK)

    task = asyncio.create_task(loop()) if env("ASSISTANT_ALERT_CHECK", "1") == "1" else None
    yield
    if task:
        task.cancel()


def _has_sample_data(app: FastAPI) -> bool:
    """Asked once, because the data is made before the API starts. Without a database there is nothing to label."""
    if getattr(app.state, "sample_data", None) is None:
        try:
            with ask_connection() as db:
                app.state.sample_data = db.execute(
                    "SELECT EXISTS (SELECT 1 FROM answer "
                    "WHERE model_served IN ('synthetic-traffic', 'scripted-assistant')) AS found"
                ).fetchone()["found"]
        except (psycopg.Error, PoolTimeout):
            return False
    return app.state.sample_data


def create_app() -> FastAPI:
    development = development_sign_in_enabled()
    app = FastAPI(
        title="Fernhollow Knowledge Assistant", lifespan=_watch,
        docs_url="/docs" if development else None, redoc_url=None, openapi_url="/openapi.json" if development else None,
    )
    app.state.authenticator = DevelopmentSignIn() if development else NoSignIn()
    if stand_in := enable_if_requested():
        log.warning("The stand-in is on. No model is used, and answers say nothing about quality.")

    if development:
        log.warning("The development sign-in is on. Anyone who can reach this server can act as a test person.")

        @app.post("/auth/dev-sign-in")
        def dev_sign_in(body: SignInBody) -> Token:
            """DEVELOPMENT ONLY. Act as one of the test people, such as test-us or test-hr-partner."""
            try:
                token = app.state.authenticator.issue(body.subject)
            except ValueError as error:
                raise HTTPException(403, str(error)) from None
            if get_employee(body.subject) is None:
                raise HTTPException(404, "no such test person")
            return Token(token=token)

    @app.get("/health")
    async def health() -> dict[str, str]:  # async, so it needs no worker thread and answers while all of them are busy
        return {"status": "ok"}

    @app.get("/status")
    def status() -> Status:
        return Status(development_sign_in=development, stand_in=stand_in, sample_data=_has_sample_data(app))

    @app.post("/safety-notice", openapi_extra={"requestBody": {"required": True, "content": {"application/json": {
        "schema": {"type": "object", "required": ["question"], "properties": {
            "question": {"type": "string"}, "country": {"type": "string", "nullable": True}}}}}}})
    async def safety_notice(request: Request) -> SafetyNotice:
        """For a question that is being typed or was just sent. Stores nothing, logs nothing and needs no database."""
        raw = await request.body()
        try:
            body = NoticeBody.model_validate_json(raw)
        except ValueError:
            body = NoticeBody(question=_question_in(raw))
        country = body.country if body.country in safety.CRISIS_LINES else None
        try:
            urgent = safety.check(body.question)
        except Exception as error:
            log.error("the words of a question could not be checked for danger: %s", type(error).__name__)
            urgent = None  # the reply still has the standing text with the numbers
        return SafetyNotice(urgent=urgent, notice=urgent and safety.notice(urgent, country), standing=safety.standing(country))

    @app.get("/me")
    def me(employee: SignedIn) -> Employee:
        return employee

    asking = APIRouter(route_class=AskRoute)

    @asking.post("/ask", response_model_exclude={"retrieved"})
    def ask_question(body: AskBody, employee: SignedIn) -> Answer:
        """Status 200 also when outcome is "service_error", because the question was received and stored."""
        return ask(body.question, employee, conversation_id=body.conversation_id, question_id=body.question_id)

    app.include_router(asking)

    @app.get("/sections/{id}")
    def read_section(id: str, employee: SignedIn) -> Section:
        """By number, or by a reference with its # encoded: /sections/hr-01%233"""
        section = open_section(id, employee)
        if section is None:
            raise HTTPException(404, "not available")
        return section

    @app.post("/feedback")
    def give_feedback(body: FeedbackBody, employee: SignedIn) -> Feedback:
        return record_feedback(body.answer_id, employee, body.rating, body.reason, body.note)

    @app.post("/escalations")
    def send_to_person(body: EscalationBody, employee: SignedIn) -> Escalation:
        return open_escalation(body.question_id, employee, body.answer_id)

    # The handlers are async, so that a refusal needs no worker thread.
    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, error: StarletteHTTPException) -> JSONResponse:
        return _error(request, error.detail, error.status_code, error.headers)

    @app.exception_handler(NotFound)
    async def not_found(request: Request, error: NotFound) -> JSONResponse:
        return _error(request, "not available", 404)

    @app.exception_handler(NotAllowed)
    async def not_allowed(request: Request, error: NotAllowed) -> JSONResponse:
        return _error(request, "not allowed", 403)

    @app.exception_handler(ValueError)
    async def bad_value(request: Request, error: ValueError) -> JSONResponse:
        return _error(request, "the request is not valid", 422)

    @app.exception_handler(RequestValidationError)
    async def invalid_body(request: Request, error: RequestValidationError) -> JSONResponse:
        # The usual reply repeats what was sent, which could be a question with personal data in it.
        problems = [{"field": ".".join(map(str, e["loc"])), "problem": e["msg"]} for e in error.errors()]
        return _error(request, problems, 422)

    @app.exception_handler(psycopg.Error)
    @app.exception_handler(PoolTimeout)
    async def database_down(request: Request, error: Exception) -> JSONResponse:
        log.error("database unavailable: %s", type(error).__name__)
        return _error(request, "the service is not available, try again soon", 503)

    @app.exception_handler(Exception)
    async def anything_else(request: Request, error: Exception) -> JSONResponse:
        """Also for a failure in one of the handlers above. The server logs its type, see ops/logs.py."""
        if request.url.path.rstrip("/") == "/ask" and not getattr(request.state, "safety_notice", None):
            request.state.safety_notice = safety.standing()
        return _error(request, "the service is not available, try again soon", 503)

    app.include_router(evaluation.router)
    app.include_router(operations.router)
    return app


app = create_app()
