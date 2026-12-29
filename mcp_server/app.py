"""The HTTP side: which hosts and web pages may connect, and who the caller is.

Every request carries the person's own token, and there is no session that could outlive it. The token is checked by the
Authenticator of api/auth.py, which Microsoft Entra replaces in Phase 6. Until then production accepts nobody.

An unsigned caller gets status 401, as the MCP authorization specification asks. There are two exceptions, both for
ask_policy and both without any policy text. An urgent question gets a normal tool result with the phone numbers, because
a client may show nothing of a 401. So does any question while the sign-in cannot be checked, for example without a database.
NumbersAlways does the same for whatever else can go wrong, also in the library and before a tool is reached. It is the only part
that sends anything, and it sends one reply to a request.
"""
from __future__ import annotations

import json
import logging

import anyio.to_thread
from mcp.server.transport_security import TransportSecurityMiddleware, TransportSecuritySettings
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from api.auth import Authenticator, DevelopmentSignIn, NoSignIn, development_sign_in_enabled
from api.urgent import in_time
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

    def __init__(self, app: ASGIApp, authenticator: Authenticator, threads: int) -> None:
        self.app, self.authenticator, self.threads = app, authenticator, threads

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":  # the first thing that a server sends, in the event loop that it will use
            anyio.to_thread.current_default_thread_limiter().total_tokens = self.threads
        if scope["type"] != "http" or scope["path"].rstrip("/") != PATH:
            return await self.app(scope, receive, send)
        request = Request(scope, receive)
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
    id = id if isinstance(id, int | str) else None
    if why == "unavailable":
        return _error(id, message, 503)
    return _error(id, message, 401, {"WWW-Authenticate": 'Bearer error="invalid_token"' if had_token else "Bearer"})


class NumbersAlways:
    """No failure leaves a person in danger without the phone numbers.

    It stands around everything else, right behind the check of the host and the web page. The app inside never gets the real
    `send`. What it says is collected, and __call__ sends one reply: that one, or another in its place. So no request can get two.
    A reply is never a stream, because of stateless_http and json_response.

    If a call of ask_policy ends in an error of any kind, such as a crash or a body that the library cannot read, an urgent
    question still gets a normal tool result with the numbers. A crash never gives a bare 500, and a request that is too large
    always gets the numbers, because nobody has read the rest of it.
    """

    def __init__(self, app: ASGIApp, security: TransportSecuritySettings, most: int) -> None:
        self.app, self.security, self.most = app, TransportSecurityMiddleware(security), most

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        # For every path. The development sign-in gives out tokens, so a web page must not reach that either.
        reply = await self.security.validate_request(Request(scope))
        if reply is None:
            body = b""
            while True:
                message = await receive()
                if message["type"] != "http.request":
                    return  # the caller has gone
                body += message.get("body", b"")
                if len(body) > self.most or not message.get("more_body", False):
                    break
            reply = await self._reply(scope, body, receive)
        await reply(scope, receive, send)

    async def _reply(self, scope: Scope, body: bytes, receive: Receive) -> Response:
        id, question = _asked(body) if scope["path"].rstrip("/") == PATH else (None, None)
        if len(body) > self.most:
            why = "The request is too large."
            return _error(None, f"{safety.standing()}\n\n{why}", 413) if question is None else _numbers(id, question, why)

        async def work() -> Response | None:
            return await _collect(self.app, scope, _replay(body, receive))

        urgent = question is not None and _urgent(question)
        try:
            reply = await (in_time(work) if urgent else work())
        except Exception as error:
            log.error("the request failed: %s", type(error).__name__)
            reply = None
        if urgent and (reply is None or _failed(reply)):
            return _numbers(id, question, UNAVAILABLE if reply is None else "The question could not be answered. Try again soon.")
        if reply is None:
            return _error(id, UNAVAILABLE if question is None else f"{notice_without_answer(question)}\n\n{UNAVAILABLE}", 503)
        return reply


async def _collect(app: ASGIApp, scope: Scope, receive: Receive) -> Response | None:
    """The whole reply of the app, or None if it gave none."""
    sent: list[Message] = []

    async def keep(message: Message) -> None:
        sent.append(message)

    await app(scope, receive, keep)
    if not sent:
        return None
    reply = Response(b"".join(m.get("body", b"") for m in sent[1:]), sent[0]["status"])
    reply.raw_headers = list(sent[0].get("headers", []))
    return reply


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


def _failed(reply: Response) -> bool:
    try:
        content = json.loads(reply.body)
    except ValueError:
        content = None
    return reply.status_code >= 400 or not isinstance(content, dict) or "error" in content


def _urgent(question: str) -> bool:
    try:
        return safety.check(question) is not None
    except Exception:  # if the words cannot be checked, the numbers are shown
        return True


def _numbers(id: str | int | None, question: str, why: str) -> Response:
    """A normal tool result that begins with the phone numbers."""
    text = f"{notice_without_answer(question)}\n\n{why}"
    result = {"content": [{"type": "text", "text": text}], "isError": True}
    return JSONResponse({"jsonrpc": "2.0", "id": id, "result": result})


def _error(id: str | int | None, message: str, status: int, headers: dict[str, str] | None = None) -> Response:
    return JSONResponse({"jsonrpc": "2.0", "id": id, "error": {"code": UNAUTHORIZED, "message": message}}, status, headers)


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
    return NumbersAlways(SignedInOnly(app, authenticator, threads), security, MAX_BODY)
