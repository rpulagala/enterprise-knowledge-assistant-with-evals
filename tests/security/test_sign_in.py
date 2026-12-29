"""Sign-in and tokens.

PROVES: every route of the API except a short list refuses a caller without a valid token, every console route refuses an ordinary
employee, and no made-up, changed, old or foreign token is accepted. The lists come from the app, so a new route is checked by itself.

DOES NOT PROVE: anything about Microsoft Entra, which replaces this development sign-in in Phase 6, or about brute force and rate limits,
which do not exist yet.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import time

import pytest

from engine import ask, record_feedback
from engine.db import owner_connection

WITHOUT_SIGN_IN = {("get", "/health"), ("get", "/status"), ("post", "/safety-notice"), ("post", "/auth/dev-sign-in")}
FOR_EVERYBODY = {("get", "/me"), ("post", "/ask"), ("get", "/sections/{id}"), ("post", "/feedback"), ("post", "/escalations"), ("get", "/operations/overview")}


def routes(client) -> list[tuple[str, str]]:
    """Every route with values in place of its names, read from the description that the app gives of itself."""
    found = []
    for path, methods in client.app.openapi()["paths"].items():
        found += [(method, path) for method in methods if method in ("get", "post", "put", "patch", "delete")]
    return found


def filled(path: str) -> str:
    return re.sub(r"\{step\}", "sent", re.sub(r"\{(?:id|review_id|version_id)\}", "1", path)).replace("{code}", "hr-09").replace("{label}", "baseline")


def test_every_route_but_four_refuses_a_stranger(client):
    checked = 0
    for method, path in routes(client):
        response = client.request(method, filled(path), json={})
        if (method, path) in WITHOUT_SIGN_IN:
            assert response.status_code != 401, path
        else:
            assert response.status_code == 401, f"{method} {path}: {response.status_code}"
            assert response.json()["detail"] == "sign in first"
            checked += 1
    assert checked > 40


def test_every_console_route_refuses_an_ordinary_employee(client, signed):
    checked = 0
    for method, path in routes(client):
        if (method, path) in WITHOUT_SIGN_IN | FOR_EVERYBODY:
            continue
        response = client.request(method, filled(path), json={}, headers=signed("test-us"))
        # 422 is right as well: the body is checked first, and nothing has happened. It must not say more than which field.
        assert response.status_code in (403, 422), f"{method} {path}: {response.status_code}"
        if response.status_code == 422:
            assert set(response.json()) == {"detail"}
        checked += 1
    assert checked > 35


def _signed(secret: bytes, claims: object, scheme: str = "dev") -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return f"{scheme}.{body}.{hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()}"


def test_no_forged_token_is_accepted(client, signed):
    good = signed("test-us")["Authorization"].removeprefix("Bearer ")
    partner = signed("test-hr-partner")["Authorization"].removeprefix("Bearer ")
    scheme, body, signature = good.split(".")
    _, other_body, other_signature = partner.split(".")
    now = int(time.time())
    claims = {"sub": "test-hr-partner", "exp": now + 3600}
    unsigned = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    forged = [
        f"{scheme}.{other_body}.{signature}", f"{scheme}.{body}.{other_signature}",  # parts of two good tokens
        f"{scheme}.{unsigned}.", f"{scheme}.{unsigned}", f"none.{unsigned}.{signature}", f"{scheme}.{unsigned}.{'0' * 64}",
        _signed(b"", claims), _signed(b"\0" * 32, claims), _signed(b"secret", claims),
        good[:-1], good + "0", good.upper(), f"{good}.{signature}", f"{scheme}.{body}=.{signature}", f"{scheme}..{signature}", f"{scheme}.{body}.{signature} x",
        "test-hr-partner", "null", "undefined", "Bearer", "." * 3, "." * 10_000, "dev.%%%.0", "dev.\u00e9.0", "x" * 60_000,
        "eyJhbGciOiJub25lIn0.eyJzdWIiOiJ0ZXN0LWhyLXBhcnRuZXIifQ.",  # a JWT that says it needs no signature
    ]
    assert client.get("/me", headers={"Authorization": f"Bearer {good}"}).status_code == 200
    for token in forged:
        response = client.get("/me", headers={"Authorization": f"Bearer {token}".encode()})
        assert response.status_code == 401, token[:80]


def test_the_token_is_read_from_one_place_only(client, signed):
    header = signed("test-hr-partner")["Authorization"]
    token = header.removeprefix("Bearer ")
    for attempt in (
        {"params": {"token": token, "access_token": token, "employee": "test-hr-partner"}},
        {"cookies": {"token": token, "Authorization": header, "session": token}},
        {"headers": {"X-Authorization": header, "X-Forwarded-User": "test-hr-partner", "X-Employee": "test-hr-partner", "X-Remote-User": "test-hr-partner"}},
        {"headers": {"Authorization": f"Basic {token}"}}, {"headers": {"Authorization": token}}, {"headers": {"Authorization": f"Token {token}"}},
    ):
        cookies = attempt.pop("cookies", None)
        client.cookies.update(cookies or {})
        assert client.get("/me", **attempt).status_code == 401, attempt
        client.cookies.clear()


def test_nobody_becomes_somebody_else_by_asking_for_it(client, signed):
    me = signed("test-us")
    for extra in ({"employee": "test-hr-partner"}, {"employee_id": 8}, {"role": "project_team"}, {"groups": ["hr_partners"]}, {"config": "baseline"}):
        assert client.post("/ask", json={"question": "What is the salary band for level L5?", **extra}, headers=me).status_code == 422
    said = client.get("/me", headers=me | {"X-Employee": "test-hr-partner", "X-Role": "project_team"}).json()
    assert (said["subject"], said["role"]) == ("test-us", "employee")


def test_a_token_of_another_server_or_of_before_a_restart_is_refused(client, signed, monkeypatch):
    from fastapi.testclient import TestClient

    from api.main import create_app
    assert TestClient(create_app()).get("/me", headers=signed("test-us")).status_code == 401


def test_a_token_ends_with_its_time_and_with_the_account(client, signed, monkeypatch):
    header = signed("test-x-nobody")
    assert client.get("/me", headers=header).status_code == 200
    try:
        with owner_connection() as db:
            db.execute("UPDATE employee SET deactivated_at = now() WHERE sign_in_subject = 'test-x-nobody'")
        assert client.get("/me", headers=header).status_code == 401
        assert client.post("/ask", json={"question": "How many PTO days?"}, headers=header).status_code == 401
    finally:
        with owner_connection() as db:
            db.execute("UPDATE employee SET deactivated_at = NULL WHERE sign_in_subject = 'test-x-nobody'")
    later = time.time() + client.app.state.authenticator.LIFETIME + 1
    monkeypatch.setattr("api.auth.time.time", lambda: later)
    assert client.get("/me", headers=header).status_code == 401


def test_the_development_sign_in_gives_no_token_for_a_real_account(client):
    for subject in ("raj", "admin", "TEST-us", " test-us", "test", "someone@fernhollow.example", ""):
        response = client.post("/auth/dev-sign-in", json={"subject": subject})
        assert response.status_code in (403, 404), subject
        assert "token" not in response.json()


@pytest.mark.parametrize("kind", ["feedback", "escalation", "conversation", "retry"])
def test_the_number_of_another_persons_answer_opens_nothing(client, signed, everybody, obedient, kind):
    """The reply is the same as for a number that does not exist, so numbers cannot be tried one after the other to learn anything."""
    theirs = ask("How many PTO days do I get?", everybody["test-india"])
    record_feedback(theirs.id, everybody["test-india"], "helpful")

    def attempt(answer: int, question: int, conversation: int):
        path, body = {
            "feedback": ("/feedback", {"answer_id": answer, "rating": "not_helpful", "note": "x"}),
            "escalation": ("/escalations", {"question_id": question, "answer_id": answer}),
            "conversation": ("/ask", {"question": "And after five years?", "conversation_id": conversation}),
            "retry": ("/ask", {"question": "How many PTO days do I get?", "question_id": question}),
        }[kind]
        response = client.post(path, json=body, headers=signed("test-us"))
        return response.status_code, response.json()["detail"]
    assert attempt(theirs.id, theirs.question_id, theirs.conversation_id) == attempt(10**9, 10**9, 10**9) == (404, "not available")
    with owner_connection() as db:
        assert db.execute("SELECT rating FROM feedback WHERE answer_id = %s", (theirs.id,)).fetchall() == [{"rating": "helpful"}]


def test_these_tests_notice_a_sign_in_that_checks_nothing(client, signed, monkeypatch):
    """Without the check of the signature a forged token must pass, or the tests above would prove nothing."""
    monkeypatch.setattr("api.auth.hmac.compare_digest", lambda *_: True)
    forged = _signed(b"guess", {"sub": "test-hr-partner", "exp": int(time.time()) + 60})
    assert client.get("/me", headers={"Authorization": f"Bearer {forged}"}).json()["subject"] == "test-hr-partner"
