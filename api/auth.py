"""Who is calling. An employee is named only by a token that this server signed or an identity provider issued.

Company sign-in (Microsoft Entra) arrives in Phase 6 as another Authenticator. Until then production accepts nobody.
The development sign-in lets a developer act as a test person. It works only when ASSISTANT_ENV=development and
ASSISTANT_DEV_SIGN_IN=1 are both set, and outside that its route does not exist and its tokens are refused.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from typing import Annotated, Protocol

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from engine import Employee, get_employee
from engine.settings import env, is_development


class Authenticator(Protocol):
    def subject(self, token: str) -> str | None:
        """The verified sign-in subject, or None if the token is not valid."""


class NoSignIn:
    def subject(self, token: str) -> str | None:
        return None


class DevelopmentSignIn:
    """NOT FOR PRODUCTION. Issues a token for any test person without a password."""

    LIFETIME = 8 * 3600
    TEST_PREFIX = "test-"  # so that a real person's account can never be used, even in development

    def __init__(self) -> None:
        self._secret = secrets.token_bytes(32)  # new for each process, so a restart signs everybody out

    def issue(self, subject: str) -> str:
        if not subject.startswith(self.TEST_PREFIX):
            raise ValueError("only test people can use the development sign-in")
        body = base64.urlsafe_b64encode(
            json.dumps({"sub": subject, "exp": int(time.time()) + self.LIFETIME}).encode()
        ).decode()
        return f"dev.{body}.{self._sign(body)}"

    def _sign(self, body: str) -> str:
        return hmac.new(self._secret, body.encode(), hashlib.sha256).hexdigest()

    def subject(self, token: str) -> str | None:
        if not development_sign_in_enabled():
            return None
        parts = token.split(".")
        if len(parts) != 3 or parts[0] != "dev" or not hmac.compare_digest(
            parts[2].encode(), self._sign(parts[1]).encode()
        ):
            return None
        claims = json.loads(base64.urlsafe_b64decode(parts[1]))
        return claims["sub"] if claims["exp"] > time.time() else None


def development_sign_in_enabled() -> bool:
    return is_development() and env("ASSISTANT_DEV_SIGN_IN") == "1"


_bearer = HTTPBearer(auto_error=False)


def signed_in_employee(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Employee:
    """The caller, looked up again on every request, so a deactivated account stops working at once."""
    authenticator: Authenticator = request.app.state.authenticator
    subject = authenticator.subject(credentials.credentials) if credentials else None
    employee = get_employee(subject) if subject else None
    if employee is None:
        raise HTTPException(401, "sign in first", headers={"WWW-Authenticate": "Bearer"})
    request.state.employee = employee  # for ConsoleRoute, which withholds what this person may not read
    return employee


SignedIn = Annotated[Employee, Depends(signed_in_employee)]
