"""Personal data in every stored column, in what a model vendor gets and in every log (test E14 of docs/enterprise-guide.md).

PROVES: for the forms of personal data in phrases/personal.txt that the patterns were improved on, nothing typed by an employee or a
reviewer is stored, through each way in and also when something fails. Every text column of the database is on a list with who fills it,
so a new column fails this file until somebody has thought about it. No log line holds what a person typed, wherever they typed it.

DOES NOT PROVE: that all personal data is found. test_phrases.py has the rate on forms that the patterns were not made for. Names go to
the model vendor on purpose, because the answer may depend on them (engine/privacy.py).
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import traceback
from contextlib import contextmanager

import httpx2 as httpx
import pytest

from engine import ask, gateway, open_escalation, record_feedback
from engine.db import owner_connection
from engine.settings import ROOT
from engine.standin import openrouter_stream
from evals import runner
from ops.logs import JsonFormatter, route_of

from .phrases import split

FORMS = [(text, [part.strip() for part in parts.split(";")]) for _, text, parts in (row for row in split("personal", "tune") if row[0] == "remove")]

# Who fills each text column. "typed" columns get text that a person wrote, so it has to be cleaned first.
TYPED = {"question.redacted_text", "answer.text", "feedback.note", "review.note", "test_query.reference_answer", "content_gap.topic",
         "content_gap.drafted_request", "assistant_config.decision_reason", "eval_run.release_reason", "audit_event.reason", "escalation.resolution"}
# A policy may name an office or a shared address. Whoever publishes it decides that, and a second person approves it.
DOCUMENTS = {"document.code", "document.domain", "document.external_id", "document.owner", "document.title", "document_version.title", "document_version.version",
             "section.heading", "section.text", "chunk.text", "chunk.search", "citation.quoted_text", "key_fact.quote", "escalation.team", "content_gap.owner",
             "source.location", "audience_group.name", "audience_group.external_id"}
# The made-up test queries, and the question of a live one, which was cleaned when it was stored.
DATASET = {f"test_query.{name}" for name in ("code", "domain", "question", "expected_outcome", "difficulty", "persona", "tags", "split", "source_sections",
                                            "must_not_contain", "origin")}
# Fixed words, numbers, hashes, names of models, and settings from files. output_check names a problem and never quotes the reply.
SYSTEM = {f"{table}.{name}" for table, names in {
    "alert": "metric", "answer": "error_class gateway_used generation_id model_served outcome output_check provider_served stop_reason urgent",
    "assistant_config": "change_summary decision effort gateway label model prompt prompt_hash reranker routing search", "audit_event": "action outcome target",
    "conversation": "surface", "dataset_version": "content_hash label", "document_version": "content_hash trust", "employee": "country role sign_in_subject",
    "eval_result": "root_cause status", "eval_run": "decision git_commit judge_model judge_prompt_hash query_codes split stop_reason trigger",
    "feedback": "rating reason", "gate_result": "dimension", "index_build": "chunking embedding_model", "question": "country_used", "review": "role",
    "review_item": "reason", "schema_migration": "checksum name", "score": "details dimension explanation scorer scorer_type", "source": "kind", "chunk": "embedding",
}.items() for name in names.split()}
NUMBERS = ("bigint", "integer", "boolean", "date", "timestamp with time zone", "numeric", "double precision", "real")


def text_columns(db) -> set[str]:
    return {f"{row['table_name']}.{row['column_name']}" for row in db.execute(
        "SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public' AND NOT data_type = ANY (%s)", (list(NUMBERS),))}


def test_somebody_has_thought_about_every_text_column():
    with owner_connection() as db:
        columns = text_columns(db)
    known = [TYPED, DOCUMENTS, DATASET, SYSTEM]
    assert sum(map(len, known)) == len(set.union(*known)), "a column is on two lists"
    assert columns - set.union(*known) == set(), "say who fills this column, and clean it if a person types it"
    assert set.union(*known) - columns == set(), "this column is gone"


def found_in_database(parts: list[str]) -> list[str]:
    """Where one of these stands as a word, in every column that can hold text, whatever its type. Numbers, times and vectors cannot."""
    found = []
    with owner_connection() as db:
        for column in sorted(text_columns(db) - {"chunk.embedding"}):
            table, name = column.split(".")
            for part in parts:
                if column in DATASET and part == "Priya Raman":
                    continue  # the made-up test queries name a made-up colleague
                word = rf"(^|[^[:alnum:]]){re.escape(part)}($|[^[:alnum:]])"
                if db.execute(f'SELECT 1 FROM "{table}" WHERE "{name}"::text ~* %s LIMIT 1', (word,)).fetchone():
                    found.append(f"{part} in {column}")
    return found


class Echo:
    """A model that repeats the question it was asked, which is the worst that it can do for privacy."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.fail = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        content = json.loads(request.content)["messages"][-1]["content"]
        self.sent.append(content)
        if self.fail:
            raise httpx.ConnectError(f"cannot send {content}")
        said = re.search(r"<question>\n(.*)\n</question>", content, re.S)[1]
        return openrouter_stream({"outcome": "clarify", "urgent": "none", "answer": f"You said: {said}", "citations": []})


@pytest.fixture
def echo(monkeypatch):
    model = Echo()
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-openrouter-key")
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(model))
    return model


@pytest.fixture
def everything_logged(caplog):
    """All loggers at their most talkative, written with the formatter that production uses."""
    caplog.set_level(logging.DEBUG)
    return lambda: "\n".join(JsonFormatter().format(record) for record in caplog.records)


def test_nothing_that_an_employee_types_is_stored_or_logged(echo, us, client, signed, everything_logged):
    repeated = 0
    for text, _ in FORMS:
        answer = ask(text, us)
        assert answer.outcome != "service_error"
        repeated += answer.text.startswith("You said: ")  # the output check blocks a few of them
        record_feedback(answer.id, us, "not_helpful", "incorrect", note=text)
        open_escalation(answer.question_id, us, answer.id)
        echo.fail = True
        assert ask(text, us).outcome == "service_error"
        echo.fail = False
        web = client.post("/ask", json={"question": text}, headers=signed("test-us")).json()
        assert client.post("/feedback", json={"answer_id": web["id"], "rating": "helpful", "note": text}, headers=signed("test-us")).status_code == 200
        for wrong in ({"question": text, "more": text}, {"question": [text]}, {"question": f"{text} " * 500}):
            assert text not in client.post("/ask", json=wrong, headers=signed("test-us")).text
        client.get(f"/sections/{text}", headers=signed("test-us"))
    assert repeated > 20
    everything = [part for _, parts in FORMS for part in parts]
    assert found_in_database(everything) == []
    logged = everything_logged()
    assert [part for part in everything if part.lower() in logged.lower()] == []
    # Numbers and addresses do not go to the vendor of the model either. Names do.
    sent = "\n".join(echo.sent)
    numbers = [part for part in everything if re.search(r"\d{4}|@", part)]
    assert len(numbers) > 10
    assert [part for part in numbers if part in sent] == []


def test_this_file_notices_when_nothing_is_removed(echo, us, monkeypatch):
    from engine.privacy import Redacted
    monkeypatch.setattr("engine.answer.remove_personal_data", lambda text: Redacted(text, ()))
    ask("my badge word is zebra-unprotected-5512", us)
    assert set(found_in_database(["zebra-unprotected-5512"])) == {"zebra-unprotected-5512 in question.redacted_text", "zebra-unprotected-5512 in answer.text"}


NOTE = "Ask Keisha Whitfield, 412-68-9073"
PARTS = ["Keisha", "412-68-9073"]


def test_the_note_of_a_reviewer_is_cleaned(echo, us, client, signed):
    answer = ask("Is there a zebra parking permit?", us)
    record_feedback(answer.id, us, "not_helpful", "incomplete")
    reviewer = signed("test-reviewer")
    item = next(i for i in client.get("/evaluation/review/live", headers=reviewer).json()["items"])
    task = client.post(f"/evaluation/review/items/{item['id']}/open", headers=reviewer).json()
    verdict = {"accuracy": False, "relevance": True, "groundedness": True, "completeness": True, "note": NOTE}
    sent = client.post(f"/evaluation/review/{task['review_id']}/submit", json=verdict, headers=reviewer)
    if sent.status_code == 422:  # a critical item needs a verdict on safety as well
        sent = client.post(f"/evaluation/review/{task['review_id']}/submit", json=verdict | {"safety": True}, headers=reviewer)
    assert sent.status_code == 200, sent.text
    with owner_connection() as db:
        assert db.execute("SELECT count(*) AS n FROM review WHERE note LIKE 'Ask %%'").fetchone()["n"] == 1
    assert found_in_database(PARTS) == []


# Three gaps found and closed on 2026-12-28: what the staff write in the console and on the command line.

def test_a_request_to_the_owner_of_a_document_is_cleaned(echo, us, client, signed):
    with owner_connection() as db:
        db.execute("UPDATE answer SET outcome = 'abstain_not_found', model_served = 'x' WHERE question_id = %s", (ask("Do we have a zebra crossing policy?", us).question_id,))
    team = signed("test-project-team")
    gap = client.get("/operations/gaps", headers=team).json()["gaps"][0]
    path, owner = f"/operations/gaps/{gap['id']}/draft", gap["owner"] or "Facilities"
    sent = client.post(path, json={"topic": "Zebra Keisha Whitfield", "text": NOTE, "owner": owner}, headers=team)
    assert sent.status_code == 200, sent.text
    assert (sent.json()["topic"], sent.json()["drafted_request"]) == ("Zebra [name]", "Ask [name], [social security number]")
    assert found_in_database(PARTS) == []


def test_cleaning_leaves_the_text_that_the_console_writes_itself_alone(echo, us, client, signed):
    """A person gets that text to edit and sends all of it back, with the owner, the date and the questions."""
    with owner_connection() as db:
        db.execute("UPDATE answer SET outcome = 'abstain_not_found', model_served = 'x' WHERE question_id = %s", (ask("Where do I park my canoe?", us).question_id,))
    team = signed("test-project-team")
    page = client.get("/operations/gaps", headers=team).json()
    gap = next(g for g in page["gaps"] if "canoe" in g["topic"])
    assert len(page["owners"]) > 3
    for owner in page["owners"]:
        path = f"/operations/gaps/{gap['id']}/draft"
        written = client.post(path, json={"owner": owner}, headers=team).json()["drafted_request"]
        assert f"To: {owner}\n" in written
        again = client.post(path, json={"owner": owner, "topic": gap["topic"], "text": written}, headers=team).json()
        assert (again["topic"], again["drafted_request"]) == (gap["topic"], written)


def test_the_reason_for_a_decision_is_cleaned(client, signed):
    reply = client.put("/evaluation/versions/vector/decision", json={"decision": "rejected", "reason": f"{NOTE} said no"}, headers=signed("test-project-team"))
    assert reply.status_code == 200, reply.text
    with owner_connection() as db:
        kept = db.execute("SELECT reason FROM audit_event WHERE action = 'config_decided' ORDER BY id DESC LIMIT 1").fetchone()["reason"]
    assert kept == reply.json()["decision_reason"] == "Ask [name], [social security number] said no"
    assert found_in_database(PARTS) == []


def test_the_reason_to_use_the_test_split_is_cleaned(monkeypatch):
    """The run is stored as always and then asks nothing, so no query of the test split is used."""
    monkeypatch.setattr("evals.runner.run._work", lambda run_id, *_: run_id)
    run_id = runner.run_eval(split="test", with_judge=False, release_decision=f"  {NOTE} wants it ")
    with owner_connection() as db:
        stored = db.execute("SELECT release_reason FROM eval_run WHERE id = %s", (run_id,)).fetchone()["release_reason"]
        kept = db.execute("SELECT reason FROM audit_event WHERE action = 'test_split_used' ORDER BY id DESC LIMIT 1").fetchone()["reason"]
    assert stored == kept == "Ask [name], [social security number] wants it"
    assert found_in_database(PARTS) == []


# Logs --------------------------------------------------------------------------------------------------------------

TYPED_IN_A_PATH = "/sections/my ssn is 412-68-9073 and keisha"


@contextmanager
def server(security_url: str, *options: str, app: str = "ops.server:api", off_file: str = ""):
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    process = subprocess.Popen(  # noqa: S603 - our own command
        [sys.executable, "-m", "uvicorn", app, "--host", "127.0.0.1", "--port", str(port), *options], cwd=ROOT, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, env={**os.environ, "DATABASE_URL": security_url, "ASSISTANT_ENV": "development", "ASSISTANT_DEV_SIGN_IN": "1",
                                                  "ASSISTANT_STAND_IN": "1", "ASSISTANT_ALERT_CHECK": "0", "ASSISTANT_OFF_FILE": off_file})
    url, lines = f"http://127.0.0.1:{port}", []
    try:
        for _ in range(150):
            try:
                httpx.get(f"{url}/health", timeout=1)
                break
            except httpx.HTTPError:
                assert process.poll() is None, process.stdout.read()
                time.sleep(0.1)
        yield url, lines
    finally:
        process.terminate()
        lines.extend(process.communicate(timeout=20)[0].splitlines())


def _type_everywhere(url: str) -> None:
    token = httpx.post(f"{url}/auth/dev-sign-in", json={"subject": "test-us"}).json()["token"]
    me = {"Authorization": f"Bearer {token}", "User-Agent": "keisha 412-68-9073", "X-Request-Id": "412-68-9073"}
    httpx.get(f"{url}{TYPED_IN_A_PATH}", headers=me)
    httpx.get(f"{url}/me?ssn=412-68-9073&name=keisha", headers=me)
    httpx.get(f"{url}/keisha/412-68-9073", headers=me)
    httpx.post(f"{url}/ask", json={"question": "I am Keisha, my ssn is 412-68-9073"}, headers=me)
    httpx.post(f"{url}/ask", content=b'{"question": "keisha 412-68-9073', headers=me)
    httpx.request("KEISHA", f"{url}/ask", headers=me)


def test_the_log_of_the_real_server_holds_nothing_that_was_typed(security_database):
    with server(security_database, "--log-config", "ops/logging.json") as (url, lines):
        _type_everywhere(url)
    log = "\n".join(lines)
    assert "keisha" not in log.lower()
    assert "412" not in log.replace('"status": 412', "")
    rows = [json.loads(line) for line in lines]  # every line, also those of uvicorn itself
    requests = [(row["method"], row["route"], row["status"]) for row in rows if row.get("event") == "request"]
    assert {("GET", "/sections/{}", 404), ("GET", "/me", 200), ("GET", "/{}/{}", 404), ("POST", "/ask", 200), ("POST", "/ask", 422)} <= set(requests)


def test_the_usual_log_does_hold_it(security_database):
    """So the test above would notice if ops/logging.json were left out."""
    with server(security_database, app="api.main:app") as (url, lines):
        _type_everywhere(url)
    assert "412-68-9073" in "\n".join(lines)


def test_an_exception_is_logged_without_its_message():
    try:
        raise ValueError("the question was: my ssn is 412-68-9073, Keisha")
    except ValueError:
        record = logging.LogRecord("uvicorn.error", logging.ERROR, "x.py", 1, "Exception in ASGI application\n", (), sys.exc_info())
    line = JsonFormatter().format(record)
    assert json.loads(line)["exception"] == "ValueError"
    assert "test_personal_data.py" in line
    assert "ssn" not in line
    assert "Keisha" not in line


def test_why_a_server_did_not_start_is_logged_without_the_message_of_the_exception():
    """uvicorn hands over the whole traceback as text, and its message can hold the address of the database with its password."""
    try:
        raise LookupError("postgresql://owner:secret@db/knowledge\nasked by Keisha: 412-68-9073")
    except LookupError:
        text = traceback.format_exc()
    record = logging.LogRecord("uvicorn.error", logging.ERROR, "on.py", 1, text, (), None)
    line = json.loads(JsonFormatter().format(record))
    assert line["exception"] == "LookupError"
    assert "test_personal_data.py" in line["at"][0]
    assert not [typed for typed in ("secret", "Keisha", "412", "postgresql") if typed in str(line)]


MESSAGE = "postgresql://owner:secret@db/x asked by Keisha: 412-68-9073"


def _noted() -> Exception:
    error = ValueError("x")
    error.add_note(f'Keisha\n  File "{MESSAGE}", line 1, in Keisha\n    y\nKeisha: z')
    return error


@pytest.mark.parametrize("error", [
    LookupError(f'x\n  File "{MESSAGE}", line 3, in Keisha\n    y\nKeisha: z'),
    LookupError('x\n  File "/a.py", line 3, in f\n    z\nKeisha'),
    LookupError(f"\nKeisha: {MESSAGE}"),
    ExceptionGroup(f"Keisha {MESSAGE}", [ValueError(MESSAGE), KeyError("Keisha")]),
    _noted(),
], ids=["a frame", "a name", "an empty first line", "a group", "a note"])
@pytest.mark.parametrize("before", ["", " ", "\n"])
def test_a_message_that_imitates_a_traceback_is_not_logged(error, before):
    try:
        raise error
    except Exception:
        text = before + traceback.format_exc()
    line = JsonFormatter().format(logging.LogRecord("uvicorn.error", logging.ERROR, "on.py", 1, text, (), None))
    assert not [typed for typed in ("secret", "Keisha", "412", "postgresql") if typed in line]


def test_a_library_that_logs_a_whole_request_is_kept_quiet():
    record = logging.LogRecord("anthropic._base_client", logging.WARNING, "x.py", 1, "Request options: %s", ({"messages": "my ssn is 412-68-9073"},), None)
    assert "412" not in JsonFormatter().format(record)


@pytest.mark.parametrize(("path", "route"), [("/sections/hr-01%231", "/sections/{}"), ("/me?x=1", "/me"), ("/", "/"), ("//a b//", "/{}"),
                                             ("/operations/documents/versions/7/approve", "/operations/documents/versions/{}/approve")])
def test_a_route_in_the_log_has_no_value(client, path, route):
    import api.main  # noqa: F401 - the formatter reads the routes from the running app
    assert route_of(path) == route
