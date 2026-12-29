"""The API and the Claude Code server with the off switch, a readiness check and logs without personal data.

  uvicorn ops.server:api --host 127.0.0.1 --port 8000 --log-config ops/logging.json
  uvicorn ops.server:claude_code --factory --host 127.0.0.1 --port 8010 --log-config ops/logging.json

GET /ready says which part is down, with status 503 if one is. It needs no sign-in, so keep it inside the network. It names parts
and kinds of failure, and never an address, a key or a question. GET /health stays the cheap sign that the process is
alive. It needs no worker thread, so if it is quick while GET /ready is slow, every thread is busy (ASSISTANT_THREADS).
"""
from __future__ import annotations

from fastapi.responses import JSONResponse

from api.auth import DevelopmentSignIn, NoSignIn, development_sign_in_enabled
from api.main import app as api
from ops import health, switch

switch.guard(api.state.authenticator)


@api.get("/ready", include_in_schema=False)
def ready() -> JSONResponse:
    found = health.check()
    return JSONResponse(found, 200 if found["status"] == "ok" else 503)


def claude_code():
    from mcp_server.app import create_app

    return create_app(switch.guard(DevelopmentSignIn() if development_sign_in_enabled() else NoSignIn()))
