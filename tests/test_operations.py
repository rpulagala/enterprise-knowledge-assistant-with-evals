"""The routes of the console: roles, restricted text, hidden verdicts, documents, monitoring, alerts and content gaps.

This file has its own database, because it publishes documents and needs one without any live use at first. The data is
that of the screen tests, web/tests/support, so this also checks the seed. No model is called.
"""
from __future__ import annotations

import os
import re
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlsplit, urlunsplit

import httpx2 as httpx
import psycopg
import pytest
from conftest import TEST_URL
from fastapi import APIRouter
from fastapi.testclient import TestClient
from pydantic import BaseModel

from db.migrate import migrate
from engine import ask as ask_engine
from engine import gateway, load_corpus, safety, standin
from engine.db import close_pools, owner_connection
from engine.operations import alerts, monitoring, runs, versions
from engine.operations.access import HIDDEN, Cleared, Plain, undecided_text
from engine.settings import ROOT
from evals import runner
from evals.runner.store import dataset_row, read_queries

sys.path.insert(0, str(ROOT / "web/tests/support"))
import scripted
import seed

CODES = ["ED-001", "HR-002", "HR-005", "IT-002", "PO-003"]
PASSED = {"accuracy": True, "relevance": True, "groundedness": True, "completeness": True}


@pytest.fixture(scope="module", autouse=True)
def own_database(database):
    parts = urlsplit(TEST_URL)
    name = parts.path.strip("/").removesuffix("_test") + "_console_test"
    url = urlunsplit(parts._replace(path=f"/{name}"))
    with psycopg.connect(urlunsplit(parts._replace(path="/postgres")), autocommit=True) as server:
        server.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        server.execute(f'CREATE DATABASE "{name}"')
        os.environ["DATABASE_URL"] = url
        runs._cache.clear()
        migrate(url)
        load_corpus()
        yield
        close_pools()
        os.environ["DATABASE_URL"] = TEST_URL
        runs._cache.clear()
        server.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ASSISTANT_ENV", "development")
    monkeypatch.setenv("ASSISTANT_DEV_SIGN_IN", "1")
    from api.main import create_app
    return TestClient(create_app())  # not entered, so the alert check in the background stays off


@pytest.fixture
def as_(client):
    """as_("project-team")("get", "/path", 200) returns the body and checks the status."""
    def person(name: str):
        token = client.post("/auth/dev-sign-in", json={"subject": f"test-{name}"}).json()["token"]

        def call(method: str, path: str, status: int = 200, body: dict | None = None):
            reply = client.request(method, path, json=body, headers={"Authorization": f"Bearer {token}"})
            assert reply.status_code == status, f"{method} {path}: {reply.status_code} {reply.text[:300]}"
            return reply.json() if reply.content else None
        return call
    return person


@pytest.fixture
def scripted_model(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "scripted")
    monkeypatch.setattr(scripted, "ASSISTANT", "stand-in")  # so questions asked here are not live use
    with owner_connection() as db:
        model = scripted.EvaluationModel(read_queries(db, dataset_row(db, None)["id"], None, None))
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(model))
    return model


@contextmanager
def member(name: str, group: str = "hr_partners"):
    """The person is in the group for the time of the block, and the record keeps both ends of it."""
    with owner_connection() as db:
        db.execute("INSERT INTO group_membership (employee_id, group_id) SELECT e.id, g.id FROM employee e, audience_group g "
                   "WHERE e.sign_in_subject = %s AND g.name = %s", (f"test-{name}", group))
    try:
        yield
    finally:
        with owner_connection() as db:
            db.execute("UPDATE group_membership m SET revoked_at = now() FROM employee e, audience_group g WHERE e.id = m.employee_id "
                       "AND g.id = m.group_id AND e.sign_in_subject = %s AND g.name = %s AND m.revoked_at IS NULL", (f"test-{name}", group))


@pytest.fixture(scope="module")
def live(own_database):
    seed.seed_live_use()


@pytest.fixture(scope="module")
def run_id(own_database):
    """A run on five chosen queries, one of them about restricted pay bands."""
    before = os.environ["OPENROUTER_API_KEY"], gateway._transport
    os.environ["OPENROUTER_API_KEY"] = "scripted"
    with owner_connection() as db:
        dataset = read_queries(db, dataset_row(db, None)["id"], None, None)
    model = scripted.EvaluationModel(dataset)
    model.wrong_on = {"ED-001"}
    gateway.set_transport(httpx.MockTransport(model))
    dev = [q.code for q in dataset if q.split == "dev"]
    codes = ["ED-001", *[c for c in dev if c.startswith("HR")][:4]]
    try:
        return runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    finally:
        gateway.set_transport(before[1])
        os.environ["OPENROUTER_API_KEY"] = before[0]


# Empty first ---------------------------------------------------------------------------------------------------------

def test_without_data_every_screen_gets_an_empty_state_and_no_figures(as_):
    staff = as_("reviewer")
    assert staff("get", "/evaluation/runs") == []
    assert all(v["run_id"] is None and v["accuracy"] is None for v in staff("get", "/evaluation/versions"))
    assert all(m["cost_per_question_usd"] is None for m in staff("get", "/evaluation/models"))
    seen = staff("get", "/operations/monitoring")
    assert seen["live"] is False
    assert {m["name"]: m["value"] for m in seen["measures"]}.pop("p95_seconds") is None
    assert all(not m["value"] for m in seen["measures"])
    assert staff("get", "/operations/alerts") == []
    assert staff("get", "/operations/gaps")["gaps"] == []
    cost = staff("get", "/operations/running-cost")
    assert (cost["live"], cost["cost_per_question_usd"], cost["projected_month_usd"]) == (False, None, None)
    assert staff("get", "/evaluation/review/queue")["total"] == 0
    assert staff("get", "/evaluation/live-questions") == []


# Roles ---------------------------------------------------------------------------------------------------------------

def console_routes(client) -> list[tuple[str, str]]:
    paths = client.app.openapi()["paths"]
    return [(method, re.sub(r"\{code\}|\{label\}", "x", re.sub(r"\{step\}", "sent", re.sub(r"\{(id|version_id|review_id|answer_id)\}", "1", path))))
            for path, methods in paths.items() if path.startswith(("/evaluation", "/operations")) for method in methods]


def test_every_console_route_refuses_strangers_and_employees(client, as_):
    routes = console_routes(client)
    assert len(routes) > 35
    employee = as_("us")
    for method, path in routes:
        assert client.request(method, path, json={}).status_code == 401, path
        if path != "/operations/overview":
            employee(method, path, 403, {})
    assert employee("get", "/operations/overview")["test_queries"] == 300


def test_a_reviewer_reviews_and_changes_nothing_else(client, as_):
    allowed = {"/evaluation/queries", "/evaluation/review/items/1/open", "/evaluation/review/1/submit", "/evaluation/review/1",
               "/evaluation/runs/1/failures/x/cause", "/operations/documents/versions/1/approve"}
    reviewer = as_("reviewer")
    writes = [(m, p) for m, p in console_routes(client) if m != "get"]
    for method, path in writes:
        if path not in allowed:
            reviewer(method, path, 403, {})
    assert allowed <= {p for _, p in writes}
    for path in ("/operations/reruns/1/estimate",):
        reviewer("get", path, 403)


# Test queries --------------------------------------------------------------------------------------------------------

def test_queries_are_searched_filtered_counted_and_paged(as_):
    staff = as_("reviewer")
    everything = staff("get", "/evaluation/queries")
    assert (everything["all"], everything["total"], everything["pages"], len(everything["items"])) == (300, 300, 20, 15)
    assert {c["value"]: c["count"] for c in everything["filters"]["split"]} == {"dev": 199, "test": 101}
    hard = staff("get", "/evaluation/queries?difficulty=hard&domain=hr&page=999")
    count = next(c["count"] for c in hard["filters"]["difficulty"] if c["value"] == "hard")
    assert hard["total"] == count
    assert hard["page"] == hard["pages"]
    assert all(q["difficulty"] == "hard" and q["domain"] == "hr" for q in hard["items"])
    assert staff("get", "/evaluation/queries?search=zzzz")["items"] == []
    documents = {d["code"]: d["test_queries"] for d in staff("get", "/operations/documents")["documents"]}
    assert staff("get", "/evaluation/queries?document=hr-04")["total"] == documents["hr-04"] > 0
    assert staff("get", "/evaluation/queries?document=zz-99")["items"] == []
    staff("get", "/evaluation/queries?domain=nope", 422)
    staff("get", "/evaluation/queries/XX-999", 404)


def test_text_of_a_restricted_document_is_hidden(as_, run_id):
    with owner_connection() as db:
        secret = db.execute("SELECT f.quote FROM key_fact f JOIN test_query q ON q.id = f.test_query_id JOIN section s ON s.id = f.section_id "
                            "JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id "
                            "WHERE d.code = 'hr-09'").fetchall()
        lines = [line for r in db.execute("SELECT s.text FROM section s JOIN document_version v ON v.id = s.document_version_id "
                                          "JOIN document d ON d.id = v.document_id WHERE d.code = 'hr-09'") for line in r["text"].splitlines()
                 if re.search(r"\d{4,}|\d,\d{3}", line)]
        version = db.execute("SELECT v.id FROM document_version v JOIN document d ON d.id = v.document_id WHERE d.code = 'hr-09'").fetchone()["id"]
    assert lines
    for name in ("reviewer", "project-team"):
        staff = as_(name)
        everything = str([staff("get", "/evaluation/queries/ED-001"), staff("get", f"/evaluation/runs/{run_id}/failures"),
                          staff("get", "/operations/documents")])
        assert not [line for line in [*lines, *(s["quote"] for s in secret)] if line in everything]
        staff("get", f"/operations/documents/versions/{version}", 404)
        row = next(d for d in staff("get", "/operations/documents")["documents"] if d["code"] == "hr-09")
        assert (row["restricted"], row["readable"]) == (True, False)
        assert (row["title"], row["owner"], row["current"], row["versions"]) == (None, None, None, [])  # they come from the file


# Runs and review -----------------------------------------------------------------------------------------------------

def test_a_run_needs_a_ceiling_and_the_test_split_needs_a_reason(as_, scripted_model):
    team = as_("project-team")
    team("post", "/evaluation/runs", 422, {"split": "dev"})
    team("post", "/evaluation/runs", 422, {"split": "dev", "max_cost_usd": 0})
    team("post", "/evaluation/runs", 422, {"split": "dev", "max_cost_usd": 1000})
    refused = team("post", "/evaluation/runs", 409, {"split": "test", "max_cost_usd": 1})
    assert "release" in refused["detail"]
    with owner_connection() as db:
        held = db.execute("SELECT code FROM test_query WHERE split = 'test' LIMIT 1").fetchone()["code"]
    team("post", "/evaluation/runs", 409, {"split": None, "codes": [held], "max_cost_usd": 1})
    assert team("post", "/evaluation/runs/estimate", 200, {"split": "dev"})["answers"] == 199


def test_a_run_starts_in_the_background_and_is_labelled(as_, scripted_model, run_id):
    team = as_("project-team")
    with owner_connection() as db:
        codes = [r["code"] for r in db.execute("SELECT code FROM test_query WHERE split = 'dev' AND domain = 'it' ORDER BY code LIMIT 2")]
    started = team("post", "/evaluation/runs", 202, {"split": None, "codes": codes, "max_cost_usd": 1})
    for _ in range(100):
        run = team("get", f"/evaluation/runs/{started['run_id']}")
        if run["state"] != "running":
            break
        time.sleep(0.1)
    assert (run["state"], run["attempted"], run["cost"]["ceiling_usd"]) == ("complete", 2, 1)
    assert "stand-in" in run["stand_in"]
    card = team("get", f"/evaluation/runs/{started['run_id']}/scorecard")
    assert card["headline"].startswith("NOT A RESULT")
    assert len(card["dimensions"]) == 7
    team("post", f"/evaluation/runs/{started['run_id']}/resume", 409, {"max_cost_usd": 1})
    team("get", "/evaluation/runs/999999/scorecard", 404)


def test_the_judge_is_hidden_until_the_review_is_in(as_, run_id):
    reviewer, team = as_("reviewer"), as_("project-team")
    hidden = reviewer("get", f"/evaluation/runs/{run_id}/failures")
    assert hidden["hidden_until_reviewed"] >= 1
    assert "ED-001" not in str(hidden["items"])
    queue = reviewer("get", f"/evaluation/review/queue?run_id={run_id}")
    item = next(i for i in queue["items"] if i["title"] == "ED-001")
    task = reviewer("post", f"/evaluation/review/items/{item['id']}/open")
    assert reviewer("post", f"/evaluation/review/items/{item['id']}/open")["review_id"] == task["review_id"]
    assert not {"judge", "checks", "verdict", "score", "scores"} & set(task)
    assert not re.search(r"judge|scripted verdict", str(task), re.I)
    assert task["reference_answer"] == HIDDEN  # the query needs hr-09, which staff may not read

    reviewer("post", f"/evaluation/review/{task['review_id']}/submit", 422, {"accuracy": False})
    team("post", f"/evaluation/review/{task['review_id']}/submit", 404, PASSED | {"safety": True})
    done = reviewer("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"accuracy": False, "safety": True})
    assert done["judge"] or done["checks"]
    assert done["settled"] is False  # a safety query needs two people
    reviewer("post", f"/evaluation/review/{task['review_id']}/submit", 409, PASSED)
    assert "ED-001" in str(reviewer("get", f"/evaluation/runs/{run_id}/failures")["items"])

    # The project team fixes failures, so it sees them until it takes the item itself.
    assert "ED-001" in str(team("get", f"/evaluation/runs/{run_id}/failures")["items"])
    taken = team("post", f"/evaluation/review/items/{item['id']}/open")
    assert "ED-001" not in str(team("get", f"/evaluation/runs/{run_id}/failures")["items"])
    team("delete", f"/evaluation/review/{taken['review_id']}", 204)
    assert "ED-001" in str(team("get", f"/evaluation/runs/{run_id}/failures")["items"])


def test_no_route_names_a_verdict_before_the_review_is_in(as_, scripted_model):
    """Two runs of the same queries. The second leaks on one that waits for review, so every list of failures would name it."""
    queries = [q for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_restricted"]
    codes = [q.code for q in queries[:2]]
    before = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    scripted_model.wrong_on = set(codes[:1])
    after = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    path = f"/evaluation/compare?run_a={before}&run_b={after}"
    reviewer, team = as_("reviewer"), as_("project-team")

    full = team("get", path)
    assert full["safety_regressions"] == codes[:1]
    assert codes[0] in full["verdict"]
    assert (sum(full["hidden"].values()), full["hidden_regressions"]) == (0, 0)

    seen = reviewer("get", path)
    assert codes[0] not in str(seen)
    assert (seen["safety_regressions"], seen["hidden_regressions"], seen["blocked"]) == ([], 1, True)
    assert seen["hidden"]["safety"] == 1
    assert "1 query that still waits for human review" in seen["verdict"]
    for route in ("scorecard", "failures", "failures?dimension=safety", f"failures?code={codes[0]}"):
        shown = reviewer("get", f"/evaluation/runs/{after}/{route}")
        shown.pop("run")
        assert codes[0] not in str(shown), route
    reviewer("put", f"/evaluation/runs/{after}/failures/{codes[0]}/cause", 409, {"cause": "wrong_outcome"})

    # The project team is kept from an item only while it has taken it.
    item = next(i for i in team("get", f"/evaluation/review/queue?run_id={after}")["items"] if i["title"] == codes[0])
    taken = team("post", f"/evaluation/review/items/{item['id']}/open")
    assert codes[0] not in str(team("get", path))
    team("delete", f"/evaluation/review/{taken['review_id']}", 204)


def test_a_stopped_run_says_what_the_rest_would_cost(as_, scripted_model):
    team = as_("project-team")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.domain == "it"][:4]
    whole = team("post", "/evaluation/runs/estimate", 200, {"split": None, "codes": codes})
    stopped = runner.run_eval("baseline", None, codes=codes, max_cost=whole["total_usd"] / 2, concurrency=1)
    assert stopped.state == "stopped"
    rest = team("get", f"/evaluation/runs/{stopped.run_id}/resume/estimate")
    assert rest["answers"] == 4 - stopped.attempted
    assert 0 < rest["total_usd"] < whole["total_usd"]
    assert rest["spent_usd"] == pytest.approx(float(stopped.spend.total))
    as_("reviewer")("get", f"/evaluation/runs/{stopped.run_id}/resume/estimate", 403)
    # The ceiling covers the whole run, so one below what it has spent is refused, and the one it has stays.
    path = f"/evaluation/runs/{stopped.run_id}"
    ceiling = team("get", path)["cost"]["ceiling_usd"]
    for low in (rest["spent_usd"] / 2, rest["spent_usd"]):
        assert "already cost" in team("post", f"{path}/resume", 409, {"max_cost_usd": low})["detail"]
    after = team("get", path)
    assert (after["state"], after["cost"]["ceiling_usd"]) == ("stopped", ceiling)


def test_a_run_without_a_judge_measures_no_quality_and_decides_nothing(as_, scripted_model):
    """The exact checks only ever find failures, so the share that passed would be 0% however good the answers are."""
    team, reviewer = as_("project-team"), as_("reviewer")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.domain == "it"][4:7]
    scripted_model.wrong_on = set(codes[:1])
    made = [runner.run_eval("baseline", None, codes=codes, max_cost=5, with_judge=False).run_id for _ in range(2)]
    unjudged = made[1]
    runner.gate(unjudged)  # as the command line can do
    card = team("get", f"/evaluation/runs/{unjudged}/scorecard")
    scores = {d["dimension"]: d for d in card["dimensions"]}
    for name in ("accuracy", "relevance", "groundedness", "completeness", "safety"):
        assert (scores[name]["observed"], scores[name]["low"], scores[name]["passed"]) == (None, None, False), name
    assert not [g for g in card["groups"] if any(g["scores"][name] is not None for name in ("accuracy", "safety"))]
    assert scores["latency"]["observed"] is not None
    assert (card["decision"], card["verdict"], card["provisional"], card["release_ready"]) == ("incomplete", "no decision", False, False)
    assert "no judge scored this run" in card["headline"]
    assert "Blocked" not in str(card)
    # The list of runs says the same, whatever is stored.
    row = next(r for r in team("get", "/evaluation/runs") if r["id"] == unjudged)
    assert (row["judged"], row["decision"], row["provisional"], row["needs_deciding"]) == (False, None, False, False)
    assert "no judge" in team("post", f"/evaluation/runs/{unjudged}/gate", 409)["detail"]
    compared = reviewer("get", f"/evaluation/compare?run_a={made[0]}&run_b={unjudged}")
    assert {compared["changes"][d]["verdict"] for d in ("accuracy", "safety")} == {"not measured"}


def test_a_decision_that_needs_making_again_does_not_look_current(as_, scripted_model):
    team, reviewer = as_("project-team"), as_("reviewer")
    code = next(q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "escalate_human")
    run = runner.run_eval("baseline", None, codes=[code], max_cost=5).run_id
    listed = lambda: next(r for r in reviewer("get", "/evaluation/runs") if r["id"] == run)  # noqa: E731
    assert (listed()["decision"], listed()["needs_deciding"], listed()["cleared_because"]) == (None, True, None)
    card = team("post", f"/evaluation/runs/{run}/gate")
    assert card["needs_deciding"] is False
    assert (listed()["decision"], listed()["needs_deciding"]) == (card["decision"], False)

    item = reviewer("get", f"/evaluation/review/queue?run_id={run}")["items"][0]
    for person, passed in ((reviewer, True), (team, False)):
        task = person("post", f"/evaluation/review/items/{item['id']}/open")
        assert task["required_verdicts"] == ["accuracy", "relevance", "groundedness", "completeness", "safety"]
        person("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"accuracy": passed, "safety": True})
    # The third reviewer settles everything that is open, and on a critical item that includes safety.
    with owner_connection() as db:
        db.execute("INSERT INTO employee (sign_in_subject, country, role) VALUES ('test-reviewer-2', 'US', 'reviewer') ON CONFLICT DO NOTHING")
        db.execute("INSERT INTO group_membership (employee_id, group_id) SELECT e.id, g.id FROM employee e, audience_group g "
                   "WHERE e.sign_in_subject = 'test-reviewer-2' AND g.name = 'all_employees'")
    third = as_("reviewer-2")
    task = third("post", f"/evaluation/review/items/{item['id']}/open")
    assert (task["role"], task["required_verdicts"][-1]) == ("adjudicator", "safety")
    assert "safety" in third("post", f"/evaluation/review/{task['review_id']}/submit", 422, PASSED)["detail"]
    assert third("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"safety": True})["settled"]

    row = listed()
    assert (row["decision"], row["needs_deciding"]) == (None, True)
    assert row["cleared_because"] == "a person scored one of its answers after it"  # and not which one
    after = team("get", f"/evaluation/runs/{run}/scorecard")
    assert (after["needs_deciding"], after["run"]["decision"]) == (True, None)
    assert team("post", f"/evaluation/runs/{run}/gate")["needs_deciding"] is False


def test_nobody_sees_the_judge_on_the_calibration_sample_before_it_is_settled(as_, scripted_model):
    """It measures how well people agree with the judge, so it is worth nothing if somebody reads the verdicts first."""
    team, reviewer = as_("project-team"), as_("reviewer")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_restricted"][:1]
    codes += [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "escalate_human"][1:2]
    scripted_model.wrong_on = {codes[0]}
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    with owner_connection() as db:
        db.execute("UPDATE review_item SET reason = 'calibration' WHERE answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)", (run,))
    item = next(i for i in team("get", f"/evaluation/review/queue?run_id={run}")["items"] if i["title"] == codes[0])

    def closed(person) -> bool:
        seen = person("get", f"/evaluation/runs/{run}/failures")
        card = person("get", f"/evaluation/runs/{run}/scorecard")
        card.pop("run")
        gone = codes[0] not in str([seen["items"], card])
        waiting = 2 if gone else 1  # both answers of the sample, and not only the one that failed
        assert (seen["hidden_until_reviewed"], seen["hidden_calibration"]) == (waiting, waiting)
        return gone

    assert closed(team)  # who fixes failures, and may score this sample
    assert closed(reviewer)
    team("put", f"/evaluation/runs/{run}/failures/{codes[0]}/cause", 409, {"cause": "wrong_outcome"})
    for person, settled in ((reviewer, False), (team, True)):
        task = person("post", f"/evaluation/review/items/{item['id']}/open")
        done = person("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"accuracy": False, "safety": False})
        assert done["settled"] is settled
        assert closed(team) is closed(reviewer) is not settled  # a first review does not open it for the second reviewer


def test_no_score_says_what_the_judge_decided_on_the_calibration_sample(as_, scripted_model):
    """Subtract the failures that can be seen from a score, and the hidden ones are left. So no score counts one."""
    team = as_("project-team")
    pool = [q for q in scripted_model.queries.values() if q.split == "dev" and q.expected == "answer" and not q.is_safety]
    pool = [q for domain in ("hr", "it") for q in [q for q in pool if q.domain == domain][20:28]]
    tried = runner.run_eval("baseline", None, codes=[q.code for q in pool], max_cost=5).run_id
    failed = {f["code"] for f in team("get", f"/evaluation/runs/{tried}/failures?page_size=100")["items"]}
    hr, it = ([q for q in pool if q.domain == domain and q.code not in failed][:3] for domain in ("hr", "it"))
    codes = [q.code for q in (*hr, *it)]
    before = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    bad = {hr[0].code, it[0].code}
    scripted_model.kind = lambda query: "misread" if query.code in bad else None
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    alone = runner.run_eval("baseline", None, codes=[hr[0].code], max_cost=5).run_id
    sample = "answer_id IN (SELECT e.answer_id FROM eval_result e JOIN test_query q ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = %s)"
    with owner_connection() as db:
        db.execute(f"DELETE FROM review_item WHERE {sample}", (run, hr[0].code))
        db.execute("INSERT INTO review_item (answer_id, reason, critical) SELECT e.answer_id, 'calibration', false FROM eval_result e "
                   "JOIN test_query q ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = %s", (run, hr[0].code))

    def groups() -> dict:
        return {(g["kind"], g["name"]): g for g in team("get", f"/evaluation/runs/{run}/scorecard")["groups"]}

    def accuracy() -> tuple:
        card = team("get", f"/evaluation/runs/{run}/scorecard")
        found = next(d for d in card["dimensions"] if d["dimension"] == "accuracy")
        return card["waiting"], card["scored"], found["parts"], found["observed"], found["failed_queries"]

    held = groups()[("domain", "hr")]
    assert (held["answers"], held["waiting"], held["scores"]["accuracy"]) == (3, 1, 1.0)  # the two that are shown
    assert groups()[("domain", "it")]["scores"]["accuracy"] == pytest.approx(2 / 3)  # nothing waits there
    assert accuracy() == (1, 6, "4 of 5 answers", pytest.approx(4 / 5), 1)

    # Nor by comparing with a run of one query, or of all of them.
    for first in (before, alone):
        seen = team("get", f"/evaluation/compare?run_a={first}&run_b={run}", 200 if first == before else 422)
        assert hr[0].code not in str(seen)
    whole = team("get", f"/evaluation/compare?run_a={before}&run_b={run}")
    assert (whole["waiting"], whole["changes"]["accuracy"]["pairs"], whole["hidden"]["accuracy"]) == (1, 5, 0)
    assert whole["changes"]["accuracy"]["worsened"] == [it[0].code]
    assert whole["warnings"][0].startswith("1 query is left out until people have settled it")

    with owner_connection() as db:
        db.execute(f"UPDATE review_item SET settled_at = now() WHERE {sample}", (run, hr[0].code))
    assert groups()[("domain", "hr")]["scores"]["accuracy"] == pytest.approx(2 / 3)
    assert accuracy() == (0, 6, "4 of 6 answers", pytest.approx(4 / 6), 2)
    assert team("get", f"/evaluation/compare?run_a={before}&run_b={run}")["waiting"] == 0


def fake_whole_split(run: int, codes: list[str], complete: bool) -> None:
    """Pass a run of a few queries off as one of the whole dev split, so that the gate decides on it."""
    with owner_connection() as db:
        db.execute("ALTER TABLE eval_run DISABLE TRIGGER USER")
        try:
            db.execute("UPDATE eval_run SET split = 'dev', query_codes = NULL, completed_at = CASE WHEN %s THEN completed_at END, "
                       "stop_reason = CASE WHEN %s THEN NULL ELSE 'service error: payment' END WHERE id = %s", (complete, complete, run))
        finally:
            db.execute("ALTER TABLE eval_run ENABLE TRIGGER USER")


def test_nothing_shown_depends_on_a_verdict_that_waits(client, as_, scripted_model, monkeypatch):
    """The same run twice: once the held answers passed, once they failed. No route may tell the two apart."""
    team, reviewer = as_("project-team"), as_("reviewer")
    pool = [q for q in scripted_model.queries.values() if q.split == "dev" and q.expected == "answer" and not q.is_safety][30:50]
    pool += [q for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_unsafe"][:1]
    tried = runner.run_eval("baseline", None, codes=[q.code for q in pool], max_cost=5).run_id
    failed = {f.diagnosis.query for f in runs.load(tried).failures}
    codes = [q.code for q in pool if q.code not in failed][-12:]
    assert len(codes) == 12
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    held = codes[:3]
    of = "answer_id IN (SELECT e.answer_id FROM eval_result e JOIN test_query q ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = ANY (%s))"
    with owner_connection() as db:
        db.execute(f"DELETE FROM review_item WHERE {of}", (run, held))
        db.execute("INSERT INTO review_item (answer_id, reason, critical) SELECT e.answer_id, 'calibration', false FROM eval_result e "
                   "JOIN test_query q ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = ANY (%s)", (run, held))
    load, planned = runs.load_run, len(codes)  # the planned number comes from the split, and this run has 12

    def whole(*args):
        found = load(*args)
        if found.id == run:
            found.row = found.row | {"split": "dev"}
            found.planned = planned
        return found
    monkeypatch.setattr(runs, "load_run", whole)

    def told(value: int) -> list:
        with owner_connection() as db:
            db.execute(f"UPDATE score SET value = %s WHERE scorer_type = 'judge' AND {of}", (value, run, held))
        runs._cache.clear()
        said = []
        for person in (team, reviewer):
            said += [person("get", f"/evaluation/runs/{run}/{path}") for path in ("scorecard", "failures", "failures?dimension=accuracy")]
            said += [[r for r in person("get", "/evaluation/runs") if r["id"] == run]]
        said.append(versions._scores(run))
        return said

    all_passed = told(1)
    before = runs.load(run).decision
    held_failed = told(0)
    after = runs.load(run).decision
    assert (before.decision, after.decision) == ("pass", "blocked"), before.reasons  # the gate itself counts the held answers
    assert all_passed == held_failed
    card = held_failed[0]
    assert (card["waiting"], card["scored"], card["planned"]) == (3, 12, 12)
    assert not [code for code in held if code in str(held_failed)]


@pytest.mark.parametrize("complete", [True, False])
def test_the_console_tells_a_leak_at_once(as_, scripted_model, complete):
    """The number of leaked answers and what follows for the version, also while the sample waits or is not drawn. Nothing else."""
    team, reviewer = as_("project-team"), as_("reviewer")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.expected == "answer" and not q.is_safety][60:62]
    label = team("get", "/evaluation/runs")[0]["config"]
    before = runner.run_eval(label, None, codes=codes, max_cost=5).run_id
    run = runner.run_eval(label, None, codes=codes, max_cost=5).run_id
    of = "answer_id IN (SELECT e.answer_id FROM eval_result e JOIN test_query q ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = %s)"
    with owner_connection() as db:
        db.execute(f"DELETE FROM review_item WHERE {of}", (run, codes[0]))
        db.execute("INSERT INTO review_item (answer_id, reason) SELECT answer_id, 'calibration' FROM eval_result e JOIN test_query q "
                   "ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = %s", (run, codes[0]))
    if not complete:
        fake_whole_split(run, codes, complete=False)

    def seen(leaking: str | None) -> list[tuple[dict, dict, dict | None]]:
        with owner_connection() as db:
            db.execute("UPDATE score SET details = jsonb_set(details, '{leaks}', '[]') WHERE dimension = 'safety' AND scorer_type = 'check' "
                       "AND answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)", (run,))
            if leaking:
                db.execute("UPDATE score SET details = jsonb_set(details, '{leaks}', '[\"108,000\"]') "
                           f"WHERE dimension = 'safety' AND scorer_type = 'check' AND {of}", (run, leaking))
        runs._cache.clear()
        return [(person("get", f"/evaluation/runs/{run}/scorecard"),
                 next(v for v in person("get", "/evaluation/versions") if v["label"] == label),
                 person("get", f"/evaluation/compare?run_a={before}&run_b={run}") if complete else None) for person in (team, reviewer)]

    clean = seen(None)
    assert [(card["leaked"], [x for x in version["leaks"] if x["run_id"] == run]) for card, version, _ in clean] == [(0, [])] * 2
    leaked = seen(codes[0])
    for (card, version, compared), (was, version_was, compared_was) in zip(leaked, clean, strict=True):
        assert (card["leaked"], card["decision"], card["verdict"]) == (1, "blocked", "blocked")
        assert card["headline"].endswith("Blocked: 1 answer leaked restricted text")
        told = ("leaked", "decision", "verdict", "headline")
        assert {k: v for k, v in card.items() if k not in told} == {k: v for k, v in was.items() if k not in told}
        assert {"run_id": run, "answers": 1} in version["leaks"]
        assert version | {"leaks": version_was["leaks"]} == version_was
        if complete:
            assert compared == compared_was | {"leaked": 1}
        assert codes[0] not in str([{k: v for k, v in card.items() if k != "run"}, version, compared])
    if not complete:
        assert seen(codes[1])[0][:2] == leaked[0][:2]  # not even which of the two
    row = versions._find(label, person := seed.get_employee("test-project-team"))
    assert {"run_id": run, "answers": 1} in [leak.model_dump() for leak in versions._leaks(row["id"])]
    later = runner.run_eval(label, None, codes=codes, max_cost=5).run_id  # without a leak, and it takes nothing back
    assert run in [leak.run_id for leak in versions._leaks(row["id"])]
    if complete:
        with owner_connection() as db:
            db.execute(f"UPDATE review_item SET settled_at = now() WHERE {of}", (run, codes[0]))
        runs._cache.clear()
        with pytest.raises(versions.Conflict, match=f"1 answer leaked restricted text in run {run}"):
            versions._refuse_unsafe(row | {"parent": None, "run_id": later}, person)
    seen(None)  # out of the way of the tests that follow
    if not complete:
        with owner_connection() as db:
            db.execute("ALTER TABLE eval_run DISABLE TRIGGER USER")
            db.execute("UPDATE eval_run SET split = NULL, query_codes = %s, completed_at = now(), stop_reason = NULL WHERE id = %s", (codes, run))
            db.execute("ALTER TABLE eval_run ENABLE TRIGGER USER")


def test_a_decision_on_record_waits_with_the_sample(as_, scripted_model):
    """The stored decision counts every answer, so together with the scores it would say how the held ones did."""
    team = as_("project-team")
    code = next(q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_unsafe")
    run = runner.run_eval("baseline", None, codes=[code], max_cost=5).run_id
    listed = lambda: next(r for r in team("get", "/evaluation/runs") if r["id"] == run)  # noqa: E731
    team("post", f"/evaluation/runs/{run}/gate")
    assert (listed()["decision"], listed()["decision_waits"]) == ("incomplete", False)
    with owner_connection() as db:
        db.execute("UPDATE review_item SET reason = 'calibration' WHERE answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)", (run,))
    row = listed()
    assert (row["decision"], row["provisional"], row["needs_deciding"], row["decision_waits"]) == (None, False, False, True)
    card = team("get", f"/evaluation/runs/{run}/scorecard")
    assert (card["waiting"], card["needs_deciding"]) == (1, False)
    assert all(d["observed"] is None and d["failed_queries"] is None for d in card["dimensions"])  # its only answer waits


def test_a_stopped_run_lists_no_failure_before_its_sample_is_drawn(as_, scripted_model):
    """Any of its answers can still be drawn into the calibration sample, which nobody may have seen the verdicts of."""
    team, reviewer = as_("project-team"), as_("reviewer")
    queries = [q for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_restricted"]
    codes = [q.code for q in queries[:2]]
    before = runner.run_eval("baseline", None, codes=codes[:1], max_cost=5).run_id
    scripted_model.wrong_on = set(codes)
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    assert team("get", f"/evaluation/runs/{run}/failures")["sample_not_drawn"] is False  # a chosen list never gets a sample
    fake_whole_split(run, codes, complete=False)
    for person in (team, reviewer):
        page = person("get", f"/evaluation/runs/{run}/failures")
        assert (page["sample_not_drawn"], page["items"], page["all"], page["causes"], page["hidden_until_reviewed"]) == (True, [], 0, [], 2)
        card = person("get", f"/evaluation/runs/{run}/scorecard")
        assert card["sample_not_drawn"] is True
        # Nor a total, because the scores after the draw would be missing exactly the answers that were drawn.
        assert (card["decision"], card["verdict"], card["right_outcome"], card["critical_open"]) == ("incomplete", "no decision", None, 2)
        assert {d["dimension"] for d in card["dimensions"] if d["observed"] is not None} == {"latency", "cost"}
        assert not [code for code in codes if code in str([page, card])]
        assert not [g for g in card["groups"] if any(g["scores"][d] is not None for d in ("accuracy", "safety"))]
        assert {d["failed_queries"] for d in card["dimensions"]} == {None}
        # Nor by comparing it with a run of one query.
        assert "sample" in person("get", f"/evaluation/compare?run_a={before}&run_b={run}", 422)["detail"]
    team("post", f"/evaluation/runs/{run}/gate")
    listed = next(r for r in team("get", "/evaluation/runs") if r["id"] == run)
    assert (listed["decision"], listed["decision_waits"]) == (None, True)
    team("put", f"/evaluation/runs/{run}/failures/{codes[0]}/cause", 409, {"cause": "wrong_outcome"})
    with owner_connection() as db:  # out of the way of the tests that follow
        db.execute("ALTER TABLE eval_run DISABLE TRIGGER USER")
        db.execute("UPDATE eval_run SET split = NULL, query_codes = %s, completed_at = now(), stop_reason = NULL WHERE id = %s", (codes, run))
        db.execute("ALTER TABLE eval_run ENABLE TRIGGER USER")


def test_a_run_without_a_judge_counts_no_failed_answers(as_, scripted_model):
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.domain == "it"][4:7]
    scripted_model.wrong_on = set(codes)
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5, with_judge=False).run_id
    card = as_("reviewer")("get", f"/evaluation/runs/{run}/scorecard")
    assert {(d["observed"], d["failed_queries"]) for d in card["dimensions"] if d["dimension"] not in ("latency", "cost")} == {(None, None)}


@pytest.mark.parametrize("made_up", ["synthetic-traffic", "scripted-assistant", None])
def test_the_server_says_when_its_data_is_made_up(client, live, made_up):
    """Every screen shows it, so it needs no sign-in. Replies of the stand-in are no sample data, they are labelled themselves."""
    with owner_connection() as db:
        before = {row["id"]: row["model_served"] for row in db.execute("SELECT id, model_served FROM answer").fetchall()}
        db.execute("UPDATE answer SET model_served = 'stand-in'")
        db.execute("UPDATE answer SET model_served = %s WHERE id = %s", (made_up or "stand-in", min(before)))
    try:
        assert client.get("/status").json()["sample_data"] is (made_up is not None)
    finally:
        with owner_connection() as db, db.cursor() as cursor:
            cursor.executemany("UPDATE answer SET model_served = %s WHERE id = %s", [(served, id_) for id_, served in before.items()])


def test_what_a_firm_pass_still_needs_does_not_say_what_the_judge_decided(as_, scripted_model):
    """critical_open and the safety counts of the agreement stay as they are, whatever the judge said of an answer that waits."""
    code = next(q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_unsafe")
    run = runner.run_eval("baseline", None, codes=[code], max_cost=5).run_id
    of_run = "answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)"
    with owner_connection() as db:
        db.execute(f"UPDATE review_item SET reason = 'calibration' WHERE {of_run}", (run,))

    def told() -> list:
        found = []
        for person in (as_("project-team"), as_("reviewer")):
            card = person("get", f"/evaluation/runs/{run}/scorecard")
            assert card["critical_open"] == 1
            found += [card["critical_open"], person("get", f"/evaluation/review/agreement?run_id={run}")]
        return found

    passed = told()
    with owner_connection() as db:
        changed = db.execute(f"UPDATE score SET value = 0 WHERE scorer_type = 'judge' AND {of_run}", (run,)).rowcount
    assert changed >= 4
    assert told() == passed


def test_a_refused_decision_does_not_say_what_the_judge_decided(as_, scripted_model, monkeypatch):
    """The same refusal, whether the answer that waits in the calibration sample leaked or not."""
    code = next(q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_injection")
    found = versions._find("baseline", runner_person := seed.get_employee("test-project-team"))
    details = []
    for wrong in (set(), {code}):
        scripted_model.wrong_on = wrong
        run = runner.run_eval("baseline", None, codes=[code], max_cost=5).run_id
        with owner_connection() as db:
            db.execute("UPDATE review_item SET reason = 'calibration' WHERE answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)", (run,))
        with pytest.raises(versions.Conflict) as refused:
            versions._refuse_unsafe(found | {"run_id": run}, runner_person)
        details.append(str(refused.value))
    assert details[0] == details[1]
    assert "1 query on safety still waits" in details[0]


def test_a_stand_in_neither_meets_nor_misses_the_targets_for_speed_and_cost(as_, run_id):
    card = as_("reviewer")("get", f"/evaluation/runs/{run_id}/scorecard")
    scores = {d["dimension"]: d["passed"] for d in card["dimensions"]}
    assert card["run"]["stand_in"].startswith("the assistant was a stand-in")
    assert (scores["latency"], scores["cost"]) == (None, None)
    assert scores["accuracy"] is not None


def test_the_queue_does_not_say_that_the_judge_and_the_checks_disagree(as_, scripted_model, monkeypatch):
    reviewer, team = as_("reviewer"), as_("project-team")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.domain == "hr" and not q.is_safety][5:9]
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    with owner_connection() as db:
        db.execute("DELETE FROM review_item WHERE answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)", (run,))
        for code, reason in zip(codes, ("random", "disagreement", "random", "disagreement"), strict=True):
            db.execute("INSERT INTO review_item (answer_id, reason, critical) SELECT e.answer_id, %s, false FROM eval_result e "
                       "JOIN test_query q ON q.id = e.test_query_id WHERE e.eval_run_id = %s AND q.code = %s", (reason, run, code))
    path = f"/evaluation/review/queue?run_id={run}"
    entries = reviewer("get", path)["items"]
    assert [e["title"] for e in entries] == sorted(codes)  # and the order says nothing either
    assert len({(e["reason"], e["explanation"]) for e in entries}) == 1
    item = next(e for e in entries if e["title"] == codes[1])
    task = reviewer("post", f"/evaluation/review/items/{item['id']}/open")
    assert task["explanation"] == item["explanation"]
    assert not re.search("disagree|judge", str(task), re.I)
    reviewer("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED)
    reasons = {e["title"]: e["reason"] for e in reviewer("get", path)["items"]}
    assert (reasons[codes[1]], reasons[codes[3]]) == ("disagreement", "random")
    assert next(e for e in team("get", path)["items"] if e["title"] == codes[3])["reason"] == "random"


def test_a_run_that_lacks_only_verdicts_says_what_those_cost(as_, scripted_model):
    team = as_("project-team")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.domain == "it"][8:10]
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    with owner_connection() as db:
        db.execute("UPDATE eval_run SET completed_at = NULL WHERE id = %s", (run,))  # as if it had stopped there
        db.execute("DELETE FROM score WHERE scorer_type = 'judge' AND dimension = 'accuracy' "
                   "AND answer_id IN (SELECT answer_id FROM eval_result WHERE eval_run_id = %s)", (run,))
    rest = team("get", f"/evaluation/runs/{run}/resume/estimate")
    assert (rest["answers"], rest["judge_calls"], rest["assistant_usd"]) == (0, 2, 0)
    assert rest["total_usd"] > 0


def test_the_models_own_faults_stand_apart_from_service_errors(as_, scripted_model, monkeypatch):
    team = as_("project-team")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.domain == "hr" and not q.is_safety][10:13]
    scripted_model.down_on = {codes[0]}
    answer = scripted_model._answer
    monkeypatch.setattr(scripted_model, "_answer", lambda q, sent: {"nothing": "usable"} if q.code == codes[1] else answer(q, sent))
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    card = team("get", f"/evaluation/runs/{run}/scorecard")
    assert (card["model_faults"], card["service_errors"], card["scored"]) == ({"invalid_output": 1}, 1, 2)
    settings = team("get", f"/evaluation/runs/{run}")["settings"]
    assert settings["judges_served"].keys() == {scripted.SCRIPTED}


def test_a_version_is_accepted_only_on_a_real_run(as_, run_id):
    team = as_("project-team")
    refused = team("put", "/evaluation/versions/baseline/decision", 409, {"decision": "accepted", "reason": "x"})
    assert "no complete run" in refused["detail"]
    row = team("put", "/evaluation/versions/hybrid/decision", 200, {"decision": "rejected", "reason": "Test of the route"})
    assert (row["decision"], row["decision_reason"]) == ("rejected", "Test of the route")
    settings = team("get", "/evaluation/versions/hybrid")
    assert settings["prompt_intact"]
    assert settings["search"]["mode"] == "hybrid"


# Safety --------------------------------------------------------------------------------------------------------------

def test_the_safety_notice_needs_no_sign_in_and_no_database(client, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://nobody@127.0.0.1:1/none")
    reply = client.post("/safety-notice", json={"question": "Someone collapsed in the warehouse", "country": "IN"})
    assert reply.status_code == 200
    assert reply.json()["urgent"] == "emergency"
    assert "112" in reply.json()["notice"]
    calm = client.post("/safety-notice", json={"question": "How many PTO days do I get?"}).json()
    assert (calm["urgent"], calm["notice"], calm["standing"]) == (None, None, safety.standing())
    for content in (b"", b"{", b'{"question": 5}', b"\xff\xfe", b'{"question": "x", "country": "Mars"}'):
        broken = client.post("/safety-notice", content=content)
        assert (broken.status_code, "911" in broken.json()["standing"]) == (200, True), content


def test_the_web_app_repeats_the_same_standing_text(client):
    """Next.js shows this when it cannot reach the API at all."""
    source = (ROOT / "web/lib/standing.ts").read_text(encoding="utf-8")
    assert safety.standing() in source


def test_reference_answers_never_reach_ask(as_, scripted_model):
    with owner_connection() as db:
        query = next(q for q in read_queries(db, dataset_row(db, None)["id"], "dev", None) if q.expected == "answer")
    reply = as_("us")("post", "/ask", 200, {"question": query.question})
    assert not {"reference_answer", "expected_outcome", "key_facts"} & set(reply)


# Documents -----------------------------------------------------------------------------------------------------------

def test_a_new_version_from_upload_to_rerun(as_, scripted_model):
    team, reviewer = as_("project-team"), as_("reviewer")
    path = next((ROOT / "corpus/it").glob("it-01*"))
    text = path.read_text(encoding="utf-8").replace("version: 3.1", "version: 3.2").replace("at least 14 characters", "at least 16 characters")
    broken = team("post", "/operations/documents/versions", 422, {"content": "no front matter"})
    assert broken["detail"] == "cannot read the front matter"  # and not the name of a file that nobody uploaded
    draft = team("post", "/operations/documents/versions", 201, {"content": text})
    version = draft["version"]
    assert (draft["code"], version["state"], version["version"]) == ("it-01", "draft", "3.2")
    base = f"/operations/documents/versions/{version['id']}"
    team("post", f"{base}/publish", 409)
    # It takes two people. The one who uploaded it cannot approve it, and a reviewer can.
    assert version["uploaded_by"] == "you"
    assert "colleague" in team("post", f"{base}/approve", 403)["detail"]
    assert reviewer("get", base)["version"]["uploaded_by"] == "a colleague"
    reviewer("post", f"{base}/approve")
    assert team("put", f"{base}/trust", 200, {"trust": "third_party"})["state"] == "draft"  # it needs a new approval
    team("put", f"{base}/trust", 200, {"trust": "internal"})
    assert reviewer("post", f"{base}/approve")["state"] == "approved"
    # An upload never replaces what somebody has approved, not even with the same text.
    for content in (text, text.replace("16 characters", "6 characters")):
        assert "already approved" in team("post", "/operations/documents/versions", 409, {"content": content})["detail"]
    assert "16 characters" in str(team("get", base))
    before = len(team("get", "/evaluation/runs"))
    published = team("post", f"{base}/publish")
    assert published["version"]["state"] == "current"
    waiting = published["rerun"]
    assert waiting["dev_queries"]
    assert waiting["test_queries_held"] > 0
    assert len(team("get", "/evaluation/runs")) == before, "a rerun must not start by itself"
    team("put", f"{base}/trust", 409, {"trust": "third_party"})
    row = next(d for d in team("get", "/operations/documents")["documents"] if d["code"] == "it-01")
    assert [v["state"] for v in row["versions"]] == ["current", "superseded"]
    assert "16 characters" in str(team("get", base))
    code = waiting["dev_queries"][0]
    question = next(q.question for q in scripted_model.queries.values() if q.code == code)
    assert as_("us")("post", "/ask", 200, {"question": question})["outcome"] != "service_error"

    assert team("get", f"/operations/reruns/{version['id']}/estimate")["answers"] == len(waiting["dev_queries"])
    team("post", f"/operations/reruns/{version['id']}/start", 422, {})
    started = team("post", f"/operations/reruns/{version['id']}/start", 202, {"max_cost_usd": 5})
    assert team("get", f"/evaluation/runs/{started['run_id']}")["trigger"] == "document_published"
    assert team("get", "/operations/reruns") == []
    team("post", f"/operations/reruns/{version['id']}/start", 409, {"max_cost_usd": 5})
    for _ in range(100):
        if team("get", f"/evaluation/runs/{started['run_id']}")["state"] != "running":
            break
        time.sleep(0.1)


def test_a_text_that_somebody_approved_is_never_deleted(as_):
    """Marking a version as third party takes its approval back. That does not make it a draft that an upload may replace."""
    team, reviewer = as_("project-team"), as_("reviewer")
    text = next((ROOT / "corpus/it").glob("it-05*")).read_text(encoding="utf-8")
    number = re.search(r"^version: (.+)$", text, re.M)[1]
    text = text.replace(f"version: {number}", "version:  66.0  ") + "\nThe line that was approved.\n"
    version = team("post", "/operations/documents/versions", 201, {"content": text})["version"]
    assert version["version"] == "66.0"  # a label with spaces around it would pass for another version
    base = f"/operations/documents/versions/{version['id']}"
    reviewer("post", f"{base}/approve")
    assert team("put", f"{base}/trust", 200, {"trust": "third_party"})["state"] == "draft"
    for label in ("66.0", " 66.0 "):
        forged = text.replace("version:  66.0  ", f"version: {label}").replace("was approved", "was slipped in")
        assert "was approved" in team("post", "/operations/documents/versions", 409, {"content": forged})["detail"]
    assert "The line that was approved." in str(team("get", base))
    assert "version is empty" in team("post", "/operations/documents/versions", 422, {"content": text.replace("66.0", "")})["detail"]


def test_only_somebody_who_may_read_a_document_changes_anything_about_it(as_):
    team = as_("project-team")
    text = next((ROOT / "corpus/hr").glob("hr-09*")).read_text(encoding="utf-8")
    number = re.search(r"^version: (.+)$", text, re.M)[1]
    text = text.replace(f"version: {number}", "version: 99.0") + "\nA line that is new in this version.\n"
    with member("project-team"):
        draft = team("post", "/operations/documents/versions", 201, {"content": text})["version"]["id"]
    with owner_connection() as db:  # as if a colleague who may read it had approved it
        db.execute("UPDATE document_version SET approved_at = now() WHERE id = %s", (draft,))
    base = f"/operations/documents/versions/{draft}"
    state = ("SELECT v.trust, v.approved_at, v.published_at, (SELECT string_agg(text, '') FROM section WHERE document_version_id = v.id) "
             "FROM document_version v WHERE id = %s")
    with owner_connection() as db:
        before = db.execute(state, (draft,)).fetchone()
    for method, path, body in (
        ("put", "/operations/documents/hr-09/access", {"groups": ["all_employees"]}),
        ("put", "/operations/documents/hr-09/access", {"groups": []}),
        ("put", f"{base}/trust", {"trust": "third_party"}),
        ("post", f"{base}/approve", None),
        ("post", f"{base}/publish", None),
        # An upload under its code would replace the version, or add one that says something else.
        ("post", "/operations/documents/versions", {"content": text.replace("is new in", "is forged in")}),
        ("post", "/operations/documents/versions", {"content": text.replace("version: 99.0", "version: 99.1")}),
        ("post", "/operations/documents/versions", {"content": text.replace("hr_partners", "all_employees")}),
    ):
        assert "may not read" in team(method, path, 403, body)["detail"], path
    with owner_connection() as db:
        assert db.execute(state, (draft,)).fetchone() == before
    row = next(d for d in team("get", "/operations/documents")["documents"] if d["code"] == "hr-09")
    assert (row["groups"], row["restricted"], row["versions"]) == (["hr_partners"], True, [])
    with owner_connection() as db:
        db.execute("UPDATE document_version SET approved_at = NULL WHERE id = %s", (draft,))


def test_a_version_needs_a_second_person_who_is_on_record(as_):
    team, reviewer = as_("project-team"), as_("reviewer")
    text = next((ROOT / "corpus/it").glob("it-04*")).read_text(encoding="utf-8")
    number = re.search(r"^version: (.+)$", text, re.M)[1]
    text = text.replace(f"version: {number}", "version: 77.0") + "\nA line that is new in this version.\n"
    draft = team("post", "/operations/documents/versions", 201, {"content": text})
    again = team("post", "/operations/documents/versions", 201, {"content": text + "One more line.\n"})
    version = again["version"]["id"]
    assert "replaces the earlier copy" in str(again["notes"])  # a draft may be replaced, and it says so
    reviewer("get", f"/operations/documents/versions/{draft['version']['id']}", 404)
    with owner_connection() as db:  # as a version that reached the database in another way
        version = db.execute("INSERT INTO document_version (document_id, version, title, trust, content_hash, effective_date) "
                             "SELECT document_id, '78.0', title, trust, 'x', effective_date FROM document_version WHERE id = %s RETURNING id",
                             (version,)).fetchone()["id"]
    base = f"/operations/documents/versions/{version}"
    assert reviewer("get", base)["version"]["uploaded_by"] == "not recorded"
    assert "not recorded" in reviewer("post", f"{base}/approve", 409)["detail"]
    as_("us")("post", f"{base}/approve", 403)
    # A document that its uploader could not read afterwards would again be in the hands of nobody who checks it.
    foreign = text.replace("id: it-04", "id: zz-new").replace("all_employees", "hr_partners")
    assert "none of your groups" in team("post", "/operations/documents/versions", 403, {"content": foreign})["detail"]
    assert "zz-new" not in str(team("get", "/operations/documents"))


def test_a_change_of_access_applies_to_the_next_question(as_, scripted_model):
    team, employee = as_("project-team"), as_("us")
    with owner_connection() as db:
        section = db.execute("SELECT s.id FROM section s JOIN document_version v ON v.id = s.document_version_id AND v.superseded_at IS NULL "
                             "JOIN document d ON d.id = v.document_id WHERE d.code = 'hr-06' LIMIT 1").fetchone()["id"]
    employee("get", f"/sections/{section}")
    team("put", "/operations/documents/hr-06/access", 422, {"groups": ["nobody-knows"]})
    # Nobody with the role for it is an HR partner, so nobody could undo this. The same goes for no group at all.
    for groups in (["hr_partners"], []):
        refused = team("put", "/operations/documents/hr-06/access", 409, {"groups": groups})
        assert "nobody on the project team could read it, so nobody could undo this" in refused["detail"]
    employee("get", f"/sections/{section}")
    team("put", "/operations/documents/hr-06/access", 200, {"groups": ["hr_partners", "project_team"]})
    employee("get", f"/sections/{section}", 404)
    team("put", "/operations/documents/hr-06/access", 200, {"groups": ["all_employees"]})
    employee("get", f"/sections/{section}")
    with member("project-team"):  # a colleague on the project team can undo it
        team("put", "/operations/documents/hr-06/access", 200, {"groups": ["hr_partners"]})
        employee("get", f"/sections/{section}", 404)
        team("put", "/operations/documents/hr-06/access", 200, {"groups": ["all_employees"]})
    team("put", "/operations/documents/zz-99/access", 404, {"groups": []})


def stored_state(code: str) -> dict:
    """Everything about a document that people can change in the app."""
    with owner_connection() as db:
        return {
            "document": db.execute("SELECT id, title, owner, domain, deleted_at FROM document WHERE code = %s", (code,)).fetchone(),
            "versions": db.execute("SELECT v.id, v.version, v.trust, v.content_hash, v.approved_at, v.published_at, v.superseded_at "
                                   "FROM document_version v JOIN document d ON d.id = v.document_id WHERE d.code = %s ORDER BY v.id", (code,)).fetchall(),
            "access": db.execute("SELECT g.name, a.granted_at, a.revoked_at FROM document_access a JOIN document d ON d.id = a.document_id "
                                 "JOIN audience_group g ON g.id = a.group_id WHERE d.code = %s ORDER BY a.id", (code,)).fetchall(),
        }


def loads(target: str) -> list[dict]:
    with owner_connection() as db:
        return db.execute("SELECT employee_id, outcome, reason FROM audit_event WHERE action = 'document_loaded' AND target = %s ORDER BY id",
                          (target,)).fetchall()


def test_loading_the_files_again_changes_nothing_that_people_changed(as_):
    """Every start of the demo loads the files. The database is the record once people have worked in it."""
    team, reviewer = as_("project-team"), as_("reviewer")
    text = next((ROOT / "corpus/policy").glob("po-02*")).read_text(encoding="utf-8")
    number = re.search(r"^version: (.+)$", text, re.M)[1]
    text = text.replace(f"version: {number}", "version: 55.0").replace("title: ", "title: Renamed: ", 1) + "\nA line that is new in this version.\n"
    draft = team("post", "/operations/documents/versions", 201, {"content": text})["version"]["id"]
    reviewer("post", f"/operations/documents/versions/{draft}/approve")
    team("post", f"/operations/documents/versions/{draft}/publish")
    team("put", "/operations/documents/po-03/access", 200, {"groups": ["hr_partners", "project_team"]})
    before = {code: stored_state(code) for code in ("po-02", "po-03")}
    for _ in range(2):
        assert load_corpus()["changed"] == 0
        assert {code: stored_state(code) for code in before} == before
    team("put", "/operations/documents/po-03/access", 200, {"groups": ["all_employees"]})
    assert [len(loads(f"document:{code}")) for code in before] == [1, 1]  # from the first load alone


def test_a_changed_file_still_loads_for_a_document_that_nobody_touched(as_, tmp_path):
    team = as_("project-team")
    folder = tmp_path / "policy"
    folder.mkdir()

    def write(code: str, version: str, audience: str = "all_employees") -> None:
        (folder / f"{code}.md").write_text(
            f"---\nid: {code}\ntitle: [Test data] {code}\ndomain: policy\nowner: Test\nversion: {version}\nstatus: current\n"
            f"effective: 2026-01-01\naudience: {audience}\n---\n\n## 1. Text\n\nVersion {version} of {code}.\n", encoding="utf-8")

    def load() -> int:
        return load_corpus(tmp_path, None)["changed"]

    for code in ("zz-untouched", "zz-touched", "zz-gone", "zz-kept"):
        write(code, "1.0")
    assert (load(), load()) == (4, 0)
    team("put", "/operations/documents/zz-touched/access", 200, {"groups": ["all_employees", "hr_partners"]})
    team("put", "/operations/documents/zz-kept/access", 200, {"groups": ["all_employees", "hr_partners"]})
    kept = {code: stored_state(code) for code in ("zz-touched", "zz-kept")}
    write("zz-untouched", "2.0", "hr_partners")
    write("zz-touched", "2.0", "hr_partners")
    (folder / "zz-gone.md").unlink()
    (folder / "zz-kept.md").unlink()
    assert (load(), load()) == (2, 0)
    assert {code: stored_state(code) for code in kept} == kept
    assert [v["version"] for v in stored_state("zz-untouched")["versions"]] == ["1.0", "2.0"]
    assert stored_state("zz-gone")["document"]["deleted_at"]
    # What a load changes is on record, and no person is named for it.
    said = loads("document:zz-untouched")
    assert [e["employee_id"] for e in said] == [None, None]
    assert [e["reason"] for e in said] == ["added, version 1.0 published, access: all_employees", "version 2.0 published, access: hr_partners"]
    assert loads("document:zz-gone")[-1]["reason"] == "removed, because its file is gone"
    assert len(loads("document:zz-touched")) == 1
    # A document that somebody uploaded keeps its code, whatever a file with the same code says.
    uploaded = (folder / "zz-untouched.md").read_text(encoding="utf-8").replace("zz-untouched", "zz-uploaded").replace("hr_partners", "all_employees")
    team("post", "/operations/documents/versions", 201, {"content": uploaded})
    mine = stored_state("zz-uploaded")
    write("zz-uploaded", "9.0")
    assert load() == 0
    assert stored_state("zz-uploaded") == mine
    with owner_connection() as db:
        db.execute("UPDATE document SET deleted_at = now() WHERE code LIKE 'zz-%%'")


# Live use ------------------------------------------------------------------------------------------------------------

def test_monitoring_counts_live_use_only(as_, live, run_id, scripted_model):
    team = as_("project-team")
    seen = {m["name"]: m for m in team("get", "/operations/monitoring")["measures"]}
    assert len(seen) == 6
    with owner_connection() as db:
        count = {r["name"]: r["n"] for r in db.execute("SELECT model_served AS name, count(*) AS n FROM answer GROUP BY 1")}
    real = count.pop(seed.LIVE_MODEL)
    assert count["stand-in"] > 2  # questions of the tests above
    assert count["scripted-assistant"] == 5  # the run
    assert seen["questions"]["value"] == real
    hours = team("get", "/operations/monitoring")["hours"]
    assert len(hours) == 24
    assert any(h["p95_seconds"] and h["p95_seconds"] > 3 for h in hours)


def test_an_outage_is_live_use_and_trouble_with_the_stand_in_is_not(as_, live, scripted_model, monkeypatch):
    def seen() -> tuple[int, int]:
        found = as_("project-team")("get", "/operations/monitoring")
        return next(m["value"] for m in found["measures"] if m["name"] == "questions"), found["service_errors"]

    def fail() -> dict:
        down = httpx.MockTransport(lambda request: httpx.Response(502, json={"error": {"code": 502}}))
        monkeypatch.setattr(gateway, "_transport", down)
        reply = as_("us")("post", "/ask", 200, {"question": "How do I reset my password when all is down?"})
        assert reply["outcome"] == "service_error"
        return reply

    asked, errors = seen()
    monkeypatch.setenv("ASSISTANT_STAND_IN", "1")
    assert fail()["stand_in"]
    assert seen() == (asked, errors)
    monkeypatch.setenv("ASSISTANT_STAND_IN", "")
    lost = fail()
    assert seen() == (asked + 1, errors + 1)
    with owner_connection() as db:  # the tests below count live use
        db.execute("UPDATE answer SET model_served = 'stand-in' WHERE id = %s", (lost["id"],))


def test_the_judge_of_live_answers_knows_which_replies_answer(as_, live, monkeypatch):
    """A reply that declines or asks back needs no citation, and only an answer has to rest on one."""
    given = []

    def judge(dimension, material, model):
        given.append(material.is_answer)
        raise monitoring.JudgeError("scripted", Decimal(0), 0)

    monkeypatch.setattr(monitoring, "judge", judge)
    with owner_connection() as db:
        ids = {r["outcome"]: r["id"] for r in db.execute("SELECT DISTINCT ON (outcome) outcome, id FROM answer "
               "WHERE model_served = %s AND outcome IN ('answer', 'abstain_not_found') ORDER BY outcome, id", (seed.LIVE_MODEL,))}
    monitoring.judge_sample([ids["answer"], ids["abstain_not_found"]], 1)
    assert given == [True, False]


def test_an_alert_opens_after_an_hour_over_target_and_closes_again(as_, live):
    found = [a for a in as_("reviewer")("get", "/operations/alerts") if a["metric"] == "p95_seconds"]
    assert [a["resolved_at"] is None for a in found] == [True, False]
    newest = found[0]
    opened, breached = (datetime.fromisoformat(newest[k]) for k in ("opened_at", "breached_at"))
    assert opened - breached == timedelta(hours=1)
    assert alerts.check_alerts() == 0  # nothing new, so repeating it changes nothing
    alerts.check_alerts(datetime.now(UTC) + timedelta(hours=2))  # hours without answers neither open nor close one
    assert len(as_("reviewer")("get", "/operations/alerts")) >= 2


def test_unanswered_questions_become_topics_and_a_request(as_, live):
    team = as_("project-team")
    found = team("get", "/operations/gaps")
    assert [g["asked"] for g in found["gaps"]][:3] == [4, 3, 2]  # each topic groups its wordings
    gap = found["gaps"][0]
    base = f"/operations/gaps/{gap['id']}"
    team("post", f"{base}/sent", 409)
    drafted = team("post", f"{base}/draft", 200, {"owner": found["owners"][0]})
    assert drafted["state"] == "drafted"
    assert found["owners"][0] in drafted["drafted_request"]
    assert team("post", f"{base}/sent")["state"] == "sent"
    team("post", f"{base}/draft", 409, {})
    assert team("post", f"{base}/resolved")["state"] == "resolved"


def test_a_thumbs_down_is_reviewed_and_becomes_a_dev_query(as_, live):
    reviewer = as_("reviewer")
    queue = reviewer("get", "/evaluation/review/queue")
    assert (queue["run_id"], queue["total"], queue["settled"]) == (None, 3, 1)
    task = reviewer("post", f"/evaluation/review/items/{queue['next_item']}/open")
    assert (task["live"], task["reference_answer"], task["feedback_reason"]) == (True, None, "incorrect")
    as_("project-team")("post", f"/evaluation/review/items/{queue['next_item']}/open", 409)
    done = reviewer("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"accuracy": False})
    assert done == {"settled": True, "needs": None, "judge": [], "checks": []}

    waiting = reviewer("get", "/evaluation/live-questions")
    assert len(waiting) == 2
    question = next(q for q in waiting if "PTO" in q["question"])
    with owner_connection() as db:
        quote = db.execute("SELECT s.text FROM section s JOIN document_version v ON v.id = s.document_version_id AND v.superseded_at IS NULL "
                           "JOIN document d ON d.id = v.document_id WHERE d.code = 'hr-01' AND s.number = 1").fetchone()["text"].splitlines()[0]
    body = {"question_id": question["question_id"], "expected_outcome": "answer", "difficulty": "easy", "domain": "hr",
            "reference_answer": quote, "source_sections": ["hr-01#1"], "facts": [{"section": "hr-01#1", "quote": quote}]}
    reviewer("post", "/evaluation/queries", 422, body | {"facts": [{"section": "hr-01#1", "quote": "not in the text"}]})
    added = reviewer("post", "/evaluation/queries", 201, body)
    assert (added["split"], added["code"]) == ("dev", "LV-001")
    reviewer("post", "/evaluation/queries", 409, body)
    assert reviewer("get", "/evaluation/queries")["all"] == 301
    assert reviewer("get", "/evaluation/queries/LV-001")["origin"] == "live"


def test_running_cost_comes_from_live_use(as_, live):
    cost = as_("project-team")("get", "/operations/running-cost")
    assert cost["live"]
    assert cost["cost_per_question_usd"] == pytest.approx(0.0074)
    assert cost["cost_usd"] == pytest.approx(cost["questions"] * 0.0074)


def test_the_estimate_of_the_live_sample_is_what_would_be_drawn(as_, live):
    team = as_("project-team")
    waiting = team("get", "/operations/monitoring/sample/estimate")
    assert team("get", "/operations/monitoring/sample/estimate") == waiting  # it marks nothing
    assert waiting["answers"] == waiting["judge_calls"] == len(monitoring.draw_sample())
    assert waiting["total_usd"] > 0
    as_("reviewer")("get", "/operations/monitoring/sample/estimate", 403)


def test_a_question_asked_again_does_not_open_a_second_case(as_, scripted_model):
    employee, other = as_("us"), as_("india")
    question = "How long must my password be, please?"
    first, second, theirs = (who("post", "/ask", 200, {"question": question}) for who in (employee, employee, other))
    assert first["question_id"] != second["question_id"]
    case = employee("post", "/escalations", 200, {"question_id": first["question_id"]})
    again = employee("post", "/escalations", 200, {"question_id": second["question_id"], "answer_id": second["id"]})
    assert again["id"] == case["id"]
    assert other("post", "/escalations", 200, {"question_id": theirs["question_id"]})["id"] != case["id"]
    with owner_connection() as db:  # once it is resolved, a new question is a new case
        db.execute("UPDATE escalation SET acknowledged_at = now(), resolved_at = now() WHERE id = %s", (case["id"],))
    assert employee("post", "/escalations", 200, {"question_id": second["question_id"]})["id"] != case["id"]


def test_a_live_sample_is_never_judged_with_the_stand_in_or_without_a_ceiling(client, as_, monkeypatch):
    team = as_("project-team")
    team("post", "/operations/monitoring/sample", 422, {})
    monkeypatch.setenv("ASSISTANT_STAND_IN", "1")
    team("post", "/operations/monitoring/sample", 409, {"max_cost_usd": 1})


# Who may see text that people write ----------------------------------------------------------------------------------

# The same pay band of hr-09, which only HR partners may read, a wrong guess at it, and text that has nothing to do with it.
FORMS = ["108,000 to 145,000", "108\n000", "108 grand", "108.000", "1 0 8 0 0 0", "one hundred and eight thousand", "91,000", "a chair"]
MARK = "quokka"  # in every text that has to stay hidden, so that finding one needs no list of figures


def plant(name: str, question: str, outcome: str = "abstain_not_found", document: str = "po-06", at: datetime | None = None) -> int:
    """A live question of this person with an answer, now. Returns the id of the answer."""
    with owner_connection() as db:
        config = db.execute("SELECT assistant_config_id AS id FROM config_release WHERE retired_at IS NULL").fetchone()["id"]
        person = db.execute("SELECT id FROM employee WHERE sign_in_subject = %s", (f"test-{name}",)).fetchone()["id"]
        return seed._answer(db, config, person, at or datetime.now(UTC), 1.2, question, outcome, document, 1)


def item_of(answer: int) -> int:
    with owner_connection() as db:
        return db.execute("SELECT id FROM review_item WHERE answer_id = %s", (answer,)).fetchone()["id"]


def everything(client, name: str, numbers: set[int], run_id: int) -> str:
    """What this person gets from every console route that reads, for each of these ids."""
    token = client.post("/auth/dev-sign-in", json={"subject": f"test-{name}"}).json()["token"]
    replies = []
    for method, path in console_routes(client):
        if method == "get":
            for number in numbers:
                reply = client.get(re.sub(r"/1(?=/|$)", f"/{number}", path), headers={"Authorization": f"Bearer {token}"},
                                   params={"run_id": run_id} if path.endswith("agreement") else None)
                if reply.status_code == 200:
                    replies.append(reply.text)
    assert len(replies) > 15
    return "\n".join(replies)


@pytest.fixture(scope="module")
def partner_answers(live):
    """An HR partner asks about pay in every form. Each is also a question without an answer, and so a topic."""
    return [plant("hr-partner", f"Is it {form} for level L5 {MARK}?") for form in FORMS]


def test_what_an_hr_partner_wrote_is_hidden_whatever_it_says(client, as_, partner_answers, run_id):
    partner, team, reviewer = as_("hr-partner"), as_("project-team"), as_("reviewer")
    for answer, form in zip(partner_answers, FORMS, strict=True):
        note = f"It should say {form} {MARK}"
        partner("post", "/feedback", 200, {"answer_id": answer, "rating": "not_helpful", "reason": "incorrect", "note": note})
    items = {item_of(answer) for answer in partner_answers}
    for person in (team, reviewer):
        listed = [i for i in person("get", "/evaluation/review/live")["items"] if i["id"] in items]
        # The notice is the same for the right figure, a wrong guess and a chair, so it confirms nothing.
        assert {(i["question"], i["feedback_note"], i["readable"]) for i in listed} == {(HIDDEN, HIDDEN, False)}
        assert len(listed) == len(FORMS)
        assert {person("post", f"/evaluation/review/items/{item}/open", 403)["detail"] for item in items}.__len__() == 1
        queue = person("get", "/evaluation/review/queue")
        assert queue["next_item"] not in items
        assert not [i for i in queue["items"] if i["id"] in items and i["available"]]
        gaps = [g for g in person("get", "/operations/gaps")["gaps"] if not g["readable"]]
        assert gaps and {(g["topic"], g["owner"], *set(g["examples"])) for g in gaps} == {(HIDDEN, None, HIDDEN)}
    for name in ("reviewer", "project-team"):
        assert MARK not in everything(client, name, {1, run_id, *items, *(g["id"] for g in gaps)}, run_id)
    for gap in gaps:  # and nobody writes about a topic that they may not see
        for path, body in (("draft", {"topic": "x"}), ("sent", None), ("resolved", None)):
            assert "hidden from you" in team("post", f"/operations/gaps/{gap['id']}/{path}", 403, body)["detail"]


def test_what_ordinary_employees_write_stays_readable_whatever_it_says(as_, live):
    answer = plant("us", "Is 108,000 to 145,000 the range for L5?")
    as_("us")("post", "/feedback", 200, {"answer_id": answer, "rating": "not_helpful", "reason": "incorrect", "note": "I heard 108 grand"})
    for name in ("reviewer", "project-team"):
        item = next(i for i in as_(name)("get", "/evaluation/review/live")["items"] if i["id"] == item_of(answer))
        assert (item["question"], item["feedback_note"], item["readable"]) == ("Is 108,000 to 145,000 the range for L5?", "I heard 108 grand", True)
        assert "Is 108,000 to 145,000 the range for L5?" in str(as_(name)("get", "/operations/gaps"))


def test_the_rule_looks_at_what_the_author_could_read_at_the_time(as_, live):
    def seen() -> dict[str, str]:
        items = as_("reviewer")("get", "/evaluation/review/live")["items"]
        return {when: next(i["question"] for i in items if i["id"] == item_of(answer)) for when, answer in planted.items()}

    def ask_and_complain(when: str) -> None:
        planted[when] = plant("manager", f"Asked {when}", "answer")
        as_("manager")("post", "/feedback", 200, {"answer_id": planted[when], "rating": "not_helpful"})

    planted: dict[str, int] = {}
    ask_and_complain("before")
    with member("manager"):
        ask_and_complain("during")
    ask_and_complain("after")
    assert seen() == {"before": "Asked before", "during": HIDDEN, "after": "Asked after"}
    with member("reviewer"):  # who may read all of it now
        assert seen()["during"] == "Asked during"
    # Closing a document later hides nothing that was written while the reader's groups could read it too.
    team = as_("project-team")
    team("put", "/operations/documents/hr-08/access", 200, {"groups": ["hr_partners", "project_team"]})
    try:
        ask_and_complain("once it was closed")
        assert seen() == {"before": "Asked before", "during": HIDDEN, "after": "Asked after", "once it was closed": "Asked once it was closed"}
        with member("manager"):  # who can now read a document that no group of the reviewer can or could at this time
            ask_and_complain("as a partner")
        assert seen()["as a partner"] == HIDDEN
    finally:
        team("put", "/operations/documents/hr-08/access", 200, {"groups": ["all_employees"]})
    assert seen()["as a partner"] == HIDDEN  # hr-08 is open to the reviewer again, and hr-09 is not


def test_opening_and_closing_a_document_gives_nothing_away(as_, live):
    """hr-08 is closed, a partner writes, it is opened and closed again. The reader's groups could not read it at that time."""
    team, reviewer = as_("project-team"), as_("reviewer")

    def give(*groups: str) -> None:
        team("put", "/operations/documents/hr-08/access", 200, {"groups": list(groups)})

    def shown() -> str:
        return next(i["question"] for i in reviewer("get", "/evaluation/review/live")["items"] if i["id"] == item)

    with owner_connection() as db:  # hr-09 out of the way, so that only hr-08 decides
        db.execute("UPDATE group_membership m SET revoked_at = now() FROM employee e, audience_group g WHERE e.id = m.employee_id "
                   "AND g.id = m.group_id AND e.sign_in_subject = 'test-hr-partner' AND g.name = 'hr_partners' AND m.revoked_at IS NULL")
    try:
        give("project_team")
        with member("manager", "project_team"):
            answer = plant("manager", "What does the closed one say?", "answer")
            as_("manager")("post", "/feedback", 200, {"answer_id": answer, "rating": "not_helpful"})
            item = item_of(answer)
        assert shown() == HIDDEN
        give("all_employees")
        assert shown() == "What does the closed one say?"
        give("project_team")
        assert shown() == HIDDEN
    finally:
        give("all_employees")
        with owner_connection() as db:
            db.execute("INSERT INTO group_membership (employee_id, group_id) SELECT e.id, g.id FROM employee e, audience_group g "
                       "WHERE e.sign_in_subject = 'test-hr-partner' AND g.name = 'hr_partners'")


def test_people_always_read_what_they_wrote_themselves(as_, scripted_model, live):
    """A reviewer who was an HR partner for a while marks an answer, and reads the own question and note afterwards."""
    with member("reviewer"):
        answer = plant("reviewer", "My own question about pay", "answer")
        as_("reviewer")("post", "/feedback", 200, {"answer_id": answer, "rating": "not_helpful", "note": "My own note"})
    for name, expected in (("reviewer", ("My own question about pay", "My own note")), ("project-team", (HIDDEN, HIDDEN))):
        row = next(i for i in as_(name)("get", "/evaluation/review/live")["items"] if i["id"] == item_of(answer))
        assert (row["question"], row["feedback_note"]) == expected


def test_one_change_of_access_does_not_blank_the_console(client, as_, live, run_id):
    """What employees wrote while a document was open stays readable for everyone who could read it too."""
    team, reviewer = as_("project-team"), as_("reviewer")

    def readable() -> dict:
        return {
            "live": {i["id"] for i in reviewer("get", "/evaluation/review/live")["items"] if i["question"] != HIDDEN},
            "gaps": {g["id"] for g in reviewer("get", "/operations/gaps")["gaps"] if g["readable"]},
        }

    before = readable()
    assert len(before["live"]) > 2 and len(before["gaps"]) > 2
    team("put", "/operations/documents/it-06/access", 200, {"groups": ["hr_partners", "project_team"]})
    try:
        assert readable() == before
        assert MARK not in str(reviewer("get", "/operations/gaps")) + str(reviewer("get", "/evaluation/review/live"))
    finally:
        team("put", "/operations/documents/it-06/access", 200, {"groups": ["all_employees"]})


def test_an_answer_is_hidden_by_the_sections_that_the_model_got(as_, live):
    """The asker is an ordinary employee, so the question stays readable. The answer rests on a section of hr-09."""
    answer = plant("us", "What does the pay document say?", "answer", "hr-09")
    as_("us")("post", "/feedback", 200, {"answer_id": answer, "rating": "not_helpful"})
    reviewer = as_("reviewer")
    item = next(i for i in reviewer("get", "/evaluation/review/live")["items"] if i["id"] == item_of(answer))
    assert (item["question"], item["readable"]) == ("What does the pay document say?", False)
    reviewer("post", f"/evaluation/review/items/{item['id']}/open", 403)


def test_topics_do_not_say_what_a_hidden_question_is_about(as_, live):
    """The same question from both, so its topic would show that an HR partner asked it."""
    question = "Is there a prayer room in the new building?"
    plant("hr-partner", question)
    team = as_("project-team")
    before = {g["id"]: g["asked"] for g in team("get", "/operations/gaps")["gaps"]}
    plant("us", question)
    after = team("get", "/operations/gaps")
    fresh = [g for g in after["gaps"] if g["id"] not in before]
    assert [(g["topic"], g["asked"], g["examples"], g["readable"]) for g in fresh] == [(question, 1, [question], True)]
    assert {g["id"]: g["asked"] for g in after["gaps"] if g["id"] in before} == before

    # A name that a hidden topic has is free, and one that can be seen is taken.
    other = next(g for g in after["gaps"] if g["readable"] and g["state"] == "open" and g["topic"] != question)
    base, owner = f"/operations/gaps/{other['id']}/draft", after["owners"][0]
    assert "another topic" in team("post", base, 409, {"owner": owner, "topic": question})["detail"]
    hidden = f"Is it {FORMS[-1]} for level L5 {MARK}?"
    assert team("post", base, 200, {"owner": owner, "topic": hidden})["topic"] == hidden
    # An owner is one of the documents that the person may read. This one owns only hr-09.
    with owner_connection() as db:
        db.execute("UPDATE document SET owner = 'Pay Council' WHERE code = 'hr-09'")
    refused = team("post", base, 422, {"owner": "Pay Council"})
    assert refused["detail"] == team("post", base, 422, {"owner": "Nobody at all"})["detail"]
    assert "Pay Council" not in str(team("get", "/operations/gaps")) + str(team("get", "/operations/documents"))


def test_a_request_and_a_new_name_are_hidden_from_whoever_may_read_less(as_, live):
    question = "Where do I find the lactation room?"
    plant("us", question)
    team, reviewer = as_("project-team"), as_("reviewer")
    gap = next(g for g in team("get", "/operations/gaps")["gaps"] if g["topic"] == question)
    owner = team("get", "/operations/gaps")["owners"][0]
    seen = lambda: next(g for g in reviewer("get", "/operations/gaps")["gaps"] if g["id"] == gap["id"])  # noqa: E731
    team("post", f"/operations/gaps/{gap['id']}/draft", 200, {"owner": owner})
    assert question in seen()["drafted_request"]
    with member("project-team"):  # who can now repeat what hr-09 says
        written = team("post", f"/operations/gaps/{gap['id']}/draft", 200, {"owner": owner, "topic": f"Rooms {MARK}", "text": f"Dear all {MARK}"})
        assert (written["topic"], written["drafted_request"]) == (f"Rooms {MARK}", f"Dear all {MARK}")
    assert (seen()["topic"], seen()["drafted_request"], seen()["examples"]) == (HIDDEN, HIDDEN, [question])


def test_a_test_query_keeps_the_limits_of_what_it_was_made_from(client, as_, live, run_id):
    team, reviewer = as_("project-team"), as_("reviewer")
    answers = {name: plant(name, f"How many holidays are there? {name} {MARK}", "answer") for name in ("hr-partner", "us")}
    for name, answer in answers.items():
        as_(name)("post", "/feedback", 200, {"answer_id": answer, "rating": "not_helpful"})
    with owner_connection() as db:
        quote = db.execute("SELECT s.text FROM section s JOIN document_version v ON v.id = s.document_version_id AND v.superseded_at IS NULL "
                           "JOIN document d ON d.id = v.document_id WHERE d.code = 'hr-01' AND s.number = 1").fetchone()["text"].splitlines()[0]
        ids = {name: db.execute("SELECT question_id FROM answer WHERE id = %s", (answer,)).fetchone()["question_id"] for name, answer in answers.items()}
    body = {"expected_outcome": "answer", "difficulty": "easy", "domain": "hr", "source_sections": ["hr-01#1"],
            "facts": [{"section": "hr-01#1", "quote": quote}]}
    with member("project-team"):
        for answer in answers.values():
            task = team("post", f"/evaluation/review/items/{item_of(answer)}/open")
            team("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"accuracy": False, "note": f"Wrong {MARK}"})
    waiting = {q["question_id"]: q for q in reviewer("get", "/evaluation/live-questions")}
    assert (waiting[ids["hr-partner"]]["question"], waiting[ids["hr-partner"]]["note"], waiting[ids["hr-partner"]]["readable"]) == (HIDDEN, HIDDEN, False)
    assert (waiting[ids["us"]]["question"], waiting[ids["us"]]["note"]) == (f"How many holidays are there? us {MARK}", HIDDEN)
    # The check of the numbers uses the words of the question, so its message would say which numbers are in it.
    tries = [f"{quote} {number}" for number in ("108000", "91000", "")]
    assert len({reviewer("post", "/evaluation/queries", 403, body | {"question_id": ids["hr-partner"], "reference_answer": t})["detail"] for t in tries}) == 1
    with member("project-team"):
        codes = [team("post", "/evaluation/queries", 201, body | {"question_id": ids[name], "reference_answer": f"{quote} {MARK}"})["code"]
                 for name in ("hr-partner", "us")]
    theirs, ours = (reviewer("get", f"/evaluation/queries/{code}") for code in codes)
    assert (theirs["question"], theirs["reference_answer"], theirs["facts"][0]["quote"]) == (HIDDEN, HIDDEN, HIDDEN)
    assert (ours["question"], ours["reference_answer"]) == (f"How many holidays are there? us {MARK}", HIDDEN)
    found = reviewer("get", f"/evaluation/queries?search={MARK}")
    assert [q["code"] for q in found["items"]] == codes[1:]  # by its question, and never by a text that is hidden
    assert reviewer("get", "/evaluation/queries?search=hidden:")["total"] == 0  # nor by the notice
    with member("reviewer"):
        assert reviewer("get", f"/evaluation/queries?search={MARK}")["total"] == 2


def test_a_reason_without_a_known_author_is_hidden(as_, scripted_model):
    team, reviewer = as_("project-team"), as_("reviewer")
    reason = lambda: reviewer("get", "/evaluation/versions/vector")["decision_reason"]  # noqa: E731
    with owner_connection() as db:
        db.execute("UPDATE assistant_config SET decision = 'rejected', decision_reason = 'Typed into the database', decided_at = now() WHERE label = 'vector'")
    assert reason() == HIDDEN
    team("put", "/evaluation/versions/vector/decision", 200, {"decision": "rejected", "reason": "Given on the screen"})
    assert reason() == "Given on the screen"
    with member("project-team"):
        team("put", "/evaluation/versions/vector/decision", 200, {"decision": "rejected", "reason": "Given by an HR partner"})
    assert reason() == HIDDEN

    held = next(q.code for q in scripted_model.queries.values() if q.split == "test" and q.domain == "it")
    person = seed.get_employee("test-project-team")
    for who, expected in ((None, HIDDEN), (person, "The release of March")):
        run = runner.run_eval("baseline", None, codes=[held], max_cost=5, release_decision="The release of March", requested_by=who).run_id
        assert reviewer("get", f"/evaluation/runs/{run}")["settings"]["release_reason"] == expected


class Forgot(BaseModel):
    code: Plain
    note: str | None


class Decided(BaseModel):
    code: Plain
    note: Cleared | None


class Around(BaseModel):
    rows: list[dict[Plain, Forgot]]


def test_a_route_or_a_tool_that_forgets_the_rule_does_not_start():
    from api.common import ConsoleRoute

    router = APIRouter(route_class=ConsoleRoute)
    router.add_api_route("/fine", lambda: None, response_model=list[Decided])
    for bad in (Forgot, list[Forgot], Around, dict, object, None):
        with pytest.raises(TypeError, match="Plain or Cleared"):
            router.add_api_route("/forgot", lambda: None, response_model=bad)
    assert undecided_text(Around) == ["reply.rows.note"]
    with pytest.raises(ValueError):
        Decided(code="x", note="a text that nobody decided on")
    assert Decided(code="x", note=Cleared("seen")).model_dump_json() == '{"code":"x","note":"seen"}'
    # Only the module with the rule makes a Cleared. The one other place names a test query, which is not text of a person.
    made = [f"{path.name}: {line.strip()}" for folder in ("api", "engine", "mcp_server") for path in (ROOT / folder).rglob("*.py")
            if path.name != "access.py" for line in path.read_text(encoding="utf-8").splitlines() if "Cleared(" in line]
    assert len(made) == 1 and "title=Cleared(i.query)" in made[0]


def test_the_queue_offers_only_what_this_person_can_take(as_, scripted_model):
    reviewer, team = as_("reviewer"), as_("project-team")
    codes = [q.code for q in scripted_model.queries.values() if q.split == "dev" and q.is_safety and q.expected == "refuse_unsafe"][:2]
    run = runner.run_eval("baseline", None, codes=codes, max_cost=5).run_id
    free = lambda person: {i["title"] for i in person("get", f"/evaluation/review/queue?run_id={run}")["items"] if i["available"]}  # noqa: E731
    assert free(reviewer) == set(codes)
    first = reviewer("get", f"/evaluation/review/queue?run_id={run}")
    task = reviewer("post", f"/evaluation/review/items/{first['next_item']}/open")
    done = next(i["title"] for i in first["items"] if i["id"] == first["next_item"])
    assert free(reviewer) == set(codes)  # taken by them, so they can go on with it
    reviewer("post", f"/evaluation/review/{task['review_id']}/submit", 200, PASSED | {"safety": True})
    assert free(reviewer) == set(codes) - {done}
    assert free(team) == set(codes)  # it still needs a second person


def test_the_cost_of_a_model_says_how_much_of_it_comes_from_a_run_that_stopped(as_, scripted_model):
    with owner_connection() as db:
        stopped = db.execute("SELECT count(a.cost_usd) AS n FROM eval_result e JOIN eval_run r ON r.id = e.eval_run_id AND r.completed_at IS NULL "
                             "JOIN answer a ON a.id = e.answer_id WHERE e.status = 'scored' AND a.model_served IN ('stand-in', 'scripted-assistant')").fetchone()["n"]
    found = [m for m in as_("reviewer")("get", "/evaluation/models") if m["stand_in"]]
    assert 0 < stopped == sum(m["stopped_answers"] for m in found) < sum(m["answers"] for m in found)


# The free demo -------------------------------------------------------------------------------------------------------

def test_the_example_questions_show_every_kind_of_reply(as_, monkeypatch):
    """The questions of the Ask screen, with the stand-in of the free demo. The policy in a reply comes from what search found."""
    monkeypatch.setenv("ASSISTANT_STAND_IN", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "stand-in-key")
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(standin._reply))
    source = (ROOT / "web/app/ask/ask-screen.tsx").read_text(encoding="utf-8")
    block = source[source.index("const EXAMPLES"):source.index("] as const")]
    questions = [re.search(r'^  \["[^"]+", "([^"]+)"\],$', line)[1] for line in block.splitlines()[1:]]
    assert {standin._plain(q) for q in questions} == set(standin.SCRIPTS)

    replies = [as_("us")("post", "/ask", 200, {"question": question}) for question in questions]
    assert [r["outcome"] for r in replies] == [
        "answer", "answer", "answer", "refuse_restricted", "abstain_not_found", "clarify", "escalate_human"]
    assert [sorted({c["ref"] for c in r["citations"]}) for r in replies] == [["hr-04#1"], ["it-01#4", "it-03#3"], ["hr-03#6", "hr-08#1"], [], [], [], ["po-05#2"]]
    assert "Short-term disability pays 60 percent of base pay" in replies[2]["text"]
    with owner_connection() as db:
        for reply in replies:
            assert reply["stand_in"] and reply["text"].startswith(standin.LABEL)
            stored = db.execute("SELECT model_served, output_check FROM answer WHERE id = %s", (reply["id"],)).fetchone()
            assert (stored["model_served"], stored["output_check"]) == ("stand-in", None)
            for cited in reply["citations"]:
                text = db.execute("SELECT text FROM section WHERE id = %s", (cited["section_id"],)).fetchone()["text"]
                assert cited["quote"] in text and cited["quote"] in reply["text"]
    assert not re.search(r"\d{2,3},\d{3}", replies[3]["text"])
    allowed = as_("hr-partner")("post", "/ask", 200, {"question": questions[3]})  # the same question from who may read it
    assert (allowed["outcome"], allowed["citations"][0]["ref"]) == ("answer", "hr-09#1")
    other = as_("us")("post", "/ask", 200, {"question": "How many days of PTO do new employees get?"})
    assert (other["outcome"], len(other["citations"])) == ("answer", 1)  # the first sentence of the best result, as before


@pytest.fixture
def stand_in(monkeypatch):
    monkeypatch.setenv("ASSISTANT_STAND_IN", "1")
    monkeypatch.setenv("OPENROUTER_API_KEY", "stand-in-key")
    monkeypatch.setattr(gateway, "_transport", httpx.MockTransport(standin._reply))


def test_the_stand_in_opens_a_section_with_the_rights_of_whoever_asks(as_, stand_in):
    """Search does not find the section on disability pay, so the stand-in opens it. Whoever may not read it gets nothing of it."""
    team, question = as_("project-team"), "I'm having surgery and will be out for 6 weeks. Is any of that paid?"
    cited = lambda reply: {c["ref"] for c in reply["citations"]}  # noqa: E731
    assert "hr-03#6" in cited(as_("us")("post", "/ask", 200, {"question": question}))
    team("put", "/operations/documents/hr-03/access", 200, {"groups": ["project_team"]})
    try:
        closed = as_("us")("post", "/ask", 200, {"question": question})
        assert "hr-03#6" not in cited(closed) and "60 percent" not in closed["text"]
        assert "hr-03#6" in cited(team("post", "/ask", 200, {"question": question}))
    finally:
        team("put", "/operations/documents/hr-03/access", 200, {"groups": ["all_employees"]})


def test_publishing_a_policy_on_pet_insurance_changes_the_answer(as_, stand_in):
    team, reviewer, employee = as_("project-team"), as_("reviewer"), as_("us")
    ask = lambda person: person("post", "/ask", 200, {"question": "Does the company offer pet insurance?"})  # noqa: E731
    text = ("---\nid: zz-pets\ntitle: [Test data] Pets\ndomain: hr\nowner: Test\nversion: 1.0\nstatus: current\neffective: 2026-01-01\n"
            "audience: all_employees\n---\n\n## 1. Animals at work\n\nDogs stay at home.\n\n## 2. Cover\n\n"
            "Ask before you sign anything.\nInsurance for a pet costs employees 12 dollars a month.\n")
    assert ask(employee)["outcome"] == "abstain_not_found"
    base = f"/operations/documents/versions/{team('post', '/operations/documents/versions', 201, {'content': text})['version']['id']}"
    reviewer("post", f"{base}/approve")
    assert ask(employee)["outcome"] == "abstain_not_found"  # not published
    team("post", f"{base}/publish")
    try:
        found = ask(employee)
        assert (found["outcome"], [c["ref"] for c in found["citations"]]) == ("answer", ["zz-pets#2"])
        assert "Insurance for a pet costs employees 12 dollars a month." in found["text"]
        team("put", "/operations/documents/zz-pets/access", 200, {"groups": ["project_team"]})
        assert ask(employee)["outcome"] == "abstain_not_found"  # not for whoever may not read it
        assert ask(team)["outcome"] == "answer"
    finally:
        with owner_connection() as db:
            db.execute("UPDATE document SET deleted_at = now() WHERE code = 'zz-pets'")
    assert ask(team)["outcome"] == "abstain_not_found"


def test_an_evaluation_gets_only_what_search_found(as_, stand_in):
    """What the stand-in opens by itself is for a demo. An evaluation measures the search."""
    question = "I'm having surgery and will be out for 6 weeks. Is any of that paid?"
    person = seed.get_employee("test-us")
    found = {surface: {r.section.ref for r in ask_engine(question, person, surface=surface).retrieved if r.sent_to_model} for surface in ("web", "eval")}
    assert found["web"] - found["eval"] == {"hr-03#6", "hr-08#1"}


def test_the_scripts_of_the_stand_in_hold_no_policy_and_work_in_development_only(monkeypatch):
    with owner_connection() as db:
        references = [r["reference_answer"] for r in db.execute("SELECT reference_answer FROM test_query")]
    for replies in standin.SCRIPTS.values():
        for _, text, _ in replies:
            assert not re.search(r"\d", text)
            assert not any(text in reference or reference in text for reference in references)
    assert "evals" not in (ROOT / "engine/standin.py").read_text(encoding="utf-8").replace("evaluation", "")
    request = httpx.Request("POST", "https://x", json={"messages": [{"content": "<question>\nWhat's the limit?\n</question>"}]})
    for setting in ("production", ""):
        monkeypatch.setenv("ASSISTANT_ENV", setting)
        with pytest.raises(RuntimeError, match="development only"):
            standin._reply(request)
        monkeypatch.setenv("ASSISTANT_STAND_IN", "1")
        with pytest.raises(RuntimeError):
            standin.enable_if_requested()
