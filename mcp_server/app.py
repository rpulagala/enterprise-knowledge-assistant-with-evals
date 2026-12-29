"""The HTTP side: which hosts and web pages may connect, and who the caller is.

Every request carries the person's own token, and there is no session that could outlive it. The token is checked by the
Authenticator of api/auth.py, which Microsoft Entra replaces in Phase 6. Until then production accepts nobody.

An unsigned caller gets status 401, as the MCP authorization specification asks. There are two exceptions, both for
ask_policy and both without any policy text. An urgent question gets a normal tool result with the phone numbers, because
a client may show nothing of a 401. So does any question while the sign-in cannot be checked, for example without a database.
NumbersAlways does the same for whatever else can go wrong, also in the library and before a tool is reached.
"""
from __future__ import annotations

import json
import logging
from contextlib import suppress

import anyio.to_thread
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.auth import Authenticator, DevelopmentSignIn, NoSignIn, development_sign_in_enabled
from engine import get_employee, notice_without_answer, safety
from engine.settings import worker_threads
from engine.standin import enable_if_requested
from mcp_server.tools import ASK, SIGN_IN, UNAVAILABLE, build, question_in

log = logging.getLogger(__name__)
PATH = "/mcp"
MAX_BODY = 1024 * 1024
LOCAL = ("127.0.0.1", "localhost")
UNAUTHORIZED = -32001  # JSON-RPC leaves this range to servers


class SignedInOnly:
    """Puts the employee in the state of each request, or refuses it."""

    def __init__(self, app: ASGIApp, authenticator: Authenticator, security: TransportSecuritySettings, threads: int) -> None:
        self.app, self.authenticator, self.threads = app, authenticator, threads
        self.security = TransportSecurityMiddleware(security)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":  # the first thing that a server sends, in the event loop that it will use
            anyio.to_thread.current_default_thread_limiter().total_tokens = self.threads
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
        # For every path. The development sign-in gives out tokens, so a web page must not reach that either.
        if refused := await self.security.validate_request(request):
            return await refused(scope, receive, send)
        if scope["path"].rstrip("/") != PATH:
            return await self.app(scope, receive, send)

        state = {}
        try:
            state["employee"] = await anyio.to_thread.run_sync(self._employee, request.headers.get("authorization", ""))
        except Exception as error:
            log.error("the sign-in could not be checked: %s", type(error).__name__)
            state["refusal"] = "unavailable"
        if state.get("employee") is None:
            state.setdefault("refusal", "sign_in")
            body = await request.body()
            if response := _refusal(body, state["refusal"], "authorization" in request.headers):
                return await response(scope, receive, send)
            receive = _replay(body, receive)
        await self.app({**scope, "state": {**scope.get("state", {}), **state}}, receive, send)

    def _employee(self, header: str):
        """Looked up again on every request, so a deactivated account stops working at once."""
        scheme, _, token = header.partition(" ")
        subject = self.authenticator.subject(token.strip()) if scheme.lower() == "bearer" and token.strip() else None
        return get_employee(subject) if subject else None


def _refusal(body: bytes, why: str, had_token: bool) -> Response | None:
    """The reply to a caller who is not signed in. None lets a question reach ask_policy, which then gives the notice only."""
    try:
        sent = json.loads(body)
    except (ValueError, RecursionError):
        sent = None
    sent = sent if isinstance(sent, dict) else {}
    params = sent.get("params")
    asking = sent.get("method") == "tools/call" and isinstance(params, dict) and params.get("name") == ASK
    question = question_in(params.get("arguments")) if asking else ""
    if asking and (why == "unavailable" or safety.check(question)):
        return None
    message = UNAVAILABLE if why == "unavailable" else SIGN_IN
    if asking:
        message = f"{notice_without_answer(question)}\n\n{message}"
    id = sent.get("id")
    content = {"jsonrpc": "2.0", "id": id if isinstance(id, int | str) else None,
               "error": {"code": UNAUTHORIZED, "message": message}}
    if why == "unavailable":
        return JSONResponse(content, 503)
    challenge = 'Bearer error="invalid_token"' if had_token else "Bearer"
    return JSONResponse(content, 401, {"WWW-Authenticate": challenge})


class NumbersAlways:
    """No failure leaves a person in danger without the phone numbers.

    It stands around everything else. If a call of ask_policy ends in an error of any kind, such as a crash, a body that is too
    large or one that the library cannot read, an urgent question still gets a normal tool result with the numbers. A crash never
    gives a bare 500, and to a question that did not sound urgent it adds the numbers as well. A refused host or web page stays
    refused.
    """

    def __init__(self, app: ASGIApp, most: int) -> None:
        self.app, self.most = app, most

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        body = b""
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return  # the caller has gone
            body += message.get("body", b"")
            if len(body) > self.most or not message.get("more_body", False):
                break
        id, question = _asked(body) if scope["path"].rstrip("/") == PATH else (None, None)
        if len(body) > self.most:
            too_large = Response("Request body too large", 413)
            instead = question is not None and _numbers(id, question, "The request is too large.")
            return await (instead or too_large)(scope, receive, send)

        started, held = False, []

        async def watch(message: Message) -> None:
            nonlocal started
            if question is None:
                started = True
                return await send(message)
            held.append(message)  # there is one reply, and no stream, because of json_response

        try:
            await self.app(scope, _replay(body, receive), watch)
        except Exception as error:
            log.error("the request failed: %s", type(error).__name__)
            if started:
                raise
            held = []
        if held or started:
            instead = _failed(held) and _numbers(id, question, "The question could not be answered. Try again soon.")
            if instead:
                return await instead(scope, receive, send)
            for message in held:
                await send(message)
            return
        said = UNAVAILABLE if question is None else f"{notice_without_answer(question)}\n\n{UNAVAILABLE}"
        instead = question is not None and _numbers(id, question, UNAVAILABLE)
        await (instead or JSONResponse(
            {"jsonrpc": "2.0", "id": id, "error": {"code": UNAUTHORIZED, "message": said}}, 503))(scope, receive, send)


def _asked(body: bytes) -> tuple[str | int | None, str | None]:
    """The id of a call of ask_policy, and its question. The question is None for any other request. A body that cannot be read
    counts as a call if it names the tool, and then all of it is the question."""
    try:
        sent = json.loads(body)
    except (ValueError, RecursionError):
        sent = None
    if isinstance(sent, dict):
        params = sent.get("params")
        if sent.get("method") != "tools/call" or not isinstance(params, dict) or params.get("name") != ASK:
            return None, None
        id = sent.get("id")
        usable = (isinstance(id, str) and id.isprintable()) or type(id) is int  # half of a surrogate pair cannot be sent back
        return id if usable else None, question_in(params.get("arguments"))
    return None, body.decode("utf-8", "replace") if ASK.encode() in body else None


def _failed(reply: list[Message]) -> bool:
    status = reply[0]["status"] if reply else 0
    if status in (403, 421):  # a web page or a host that may not connect
        return False
    try:
        content = json.loads(b"".join(m.get("body", b"") for m in reply))
    except ValueError:
        content = None
    return status >= 400 or not isinstance(content, dict) or "error" in content


def _numbers(id: str | int | None, question: str, why: str) -> Response | None:
    """A normal tool result with the phone numbers, or None if the words signal no danger."""
    with suppress(Exception):  # if the words cannot be checked, the numbers are shown
        if safety.check(question) is None:
            return None
    text = f"{notice_without_answer(question)}\n\n{why}"
    result = {"content": [{"type": "text", "text": text}], "isError": True}
    return JSONResponse({"jsonrpc": "2.0", "id": id, "result": result})


def _replay(body: bytes, receive: Receive) -> Receive:
    sent = False

    async def replay() -> Message:
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}
    return replay


def create_app(authenticator: Authenticator | None = None, hosts: tuple[str, ...] = LOCAL) -> ASGIApp:
    """hosts are the names this server answers to, on any port. No web page may connect, so there is no allowed origin."""
    try:
        threads = worker_threads()  # now, because a server goes on without what fails while it starts
    except ValueError as error:
        log.critical("The Claude Code server does not start: %s", error)
        raise
    development = development_sign_in_enabled()
    authenticator = authenticator or (DevelopmentSignIn() if development else NoSignIn())
    stand_in = enable_if_requested()
    if stand_in:
        log.warning("The stand-in is on. No model is used, and answers say nothing about quality.")
    server = build(stand_in)

    if isinstance(authenticator, DevelopmentSignIn):
        log.warning("The development sign-in is on. Anyone who can reach this server can act as a test person.")

        @server.custom_route("/auth/dev-sign-in", methods=["POST"])
        async def dev_sign_in(request: Request) -> Response:
            """DEVELOPMENT ONLY. The same sign-in as in api/main.py. Its tokens work on this server and nowhere else."""
            try:
                subject = json.loads(await request.body())["subject"]
                token = authenticator.issue(subject)
            except (ValueError, TypeError, KeyError, AttributeError, ValidationError):
                return JSONResponse({"detail": "only test people can use the development sign-in"}, 403)
            try:
                if await anyio.to_thread.run_sync(get_employee, subject) is None:
                    return JSONResponse({"detail": "no such test person"}, 404)
            except Exception as error:
                log.error("the test person could not be looked up: %s", type(error).__name__)
                return JSONResponse({"detail": UNAVAILABLE}, 503)
            return JSONResponse({"token": token, "warning": "Development sign-in. Not for production."})

    security = TransportSecuritySettings(allowed_hosts=[*hosts, *(f"{host}:*" for host in hosts)], allowed_origins=[])
    # Stateless, so each request stands on its own token and nobody can continue the session of another person.
    app = server.streamable_http_app(streamable_http_path=PATH, stateless_http=True, json_response=True,
                                     max_request_body_size=MAX_BODY, transport_security=security)
    return NumbersAlways(SignedInOnly(app, authenticator, security, threads), MAX_BODY)
