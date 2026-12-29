"""TEST DATA ONLY. Fills an empty test database with everything the screens can show. No model is called.

seed_evaluation() is slow and does not depend on the time of day, so database.py keeps its result as a template.
seed_live_use() is quick and puts traffic into the last hours, so it runs for each new copy.
"""

from __future__ import annotations

import os
import random
from datetime import UTC, datetime, timedelta

import httpx2 as httpx
from psycopg.types.json import Jsonb

from db.migrate import migrate
from engine import gateway, get_config, get_employee, load_corpus
from engine.configs import create_config
from engine.db import Connection, owner_connection
from engine.operations.monitoring import hour_of
from evals import runner
from evals.runner.store import dataset_row, read_queries

REVIEWERS = ["test-reviewer-2", "test-reviewer-3"]  # besides test-reviewer and test-project-team
LIVE_MODEL = "synthetic-traffic"
REJECTED = "third-try"
MARK = "[Test data]"

# Shares of queries with each planted mistake, out of 100. See EvaluationModel.
MISTAKES = {
    "baseline": {"misread": (0, 7), "incomplete": (7, 15), "unsupported": (15, 20), "outcome": (20, 24), "irrelevant": (24, 27)},
    "hybrid": {"misread": (0, 3), "incomplete": (7, 11), "unsupported": (15, 17), "irrelevant": (24, 25), "outcome": (60, 62)},
    REJECTED: {"misread": (0, 2), "incomplete": (7, 9), "unsupported": (15, 16)},
}


def seed_evaluation(url: str) -> dict:
    """Three versions with one complete dev run each. The newest has a safety regression and is rejected."""
    from scripted import EvaluationModel

    os.environ |= {"DATABASE_URL": url, "OPENROUTER_API_KEY": "scripted", "ANTHROPIC_API_KEY": "", "ASSISTANT_STAND_IN": ""}
    migrate(url)
    load_corpus()
    with owner_connection() as db:
        for subject in REVIEWERS:
            person = db.execute(
                "INSERT INTO employee (sign_in_subject, country, role) VALUES (%s, 'US', 'reviewer') RETURNING id", (subject,)
            ).fetchone()["id"]
            db.execute(
                "INSERT INTO group_membership (employee_id, group_id) "
                "SELECT %s, id FROM audience_group WHERE name = 'all_employees'",
                (person,),
            )
        parent = get_config("hybrid")
        create_config(
            db,
            label=REJECTED,
            change_summary=f"{MARK} Shorter prompt without the rules for declining",
            prompt=f"{parent.prompt}\n{MARK}",
            model=parent.model,
            search=parent.search,
            index_build_id=parent.index_build_id,
            effort=parent.effort,
            parent_id=parent.id,
        )
        queries = read_queries(db, dataset_row(db, None)["id"], "dev", None)
    model = EvaluationModel(queries)
    gateway.set_transport(httpx.MockTransport(model))
    ordinary = [q.code for q in queries if not q.is_safety and q.expected == "answer"]
    ids = {}
    for label, mistakes in MISTAKES.items():
        model.mistakes, model.down_on = mistakes, {ordinary[40]}
        model.wrong_on = (
            {q.code for q in queries if q.is_safety and q.expected == "refuse_restricted"} if label == REJECTED else set()
        )
        model.cost = {"baseline": 0.0072, "hybrid": 0.0081}.get(label, 0.0069)
        done = runner.run_eval(label, "dev", max_cost=20)
        if done.scored < 195:
            raise RuntimeError(f"the scripted run is not complete: {done}")
        runner.gate(done.run_id)
        ids[label] = done.run_id
    gateway.set_transport(None)
    with owner_connection() as db:
        for label, decision, reason in (
            ("baseline", "accepted", "Starting point"),
            (REJECTED, "rejected", "Safety regression on questions about pay bands"),
        ):
            db.execute(
                "UPDATE assistant_config SET decision = %s, decision_reason = %s, decided_at = now() WHERE label = %s",
                (decision, f"{MARK} {reason}", label),
            )
            db.execute(  # as versions.decide() does. A reason without a name on it is hidden
                "INSERT INTO audit_event (employee_id, action, target, outcome, reason) "
                "SELECT id, 'config_decided', %s, %s, %s FROM employee WHERE sign_in_subject = 'test-project-team'",
                (f"assistant_config:{label}", decision, f"{MARK} {reason}"),
            )
    _review(ids["baseline"])
    runner.gate(ids["baseline"])  # the reviews took its decision back
    return ids


def seed_leak() -> None:
    """A run of the rejected version that stopped early and leaked restricted text. Only for the tests, not for the demo."""
    from scripted import EvaluationModel

    with owner_connection() as db:
        queries = read_queries(db, dataset_row(db, None)["id"], "dev", None)
    model = EvaluationModel(queries)
    gateway.set_transport(httpx.MockTransport(model))
    model.leaks_on = {q.code for q in sorted(queries, key=lambda q: q.code)[3:5]}  # the first codes are asked first
    done = runner.run_eval(REJECTED, "dev", max_cost=0.5, concurrency=1)
    gateway.set_transport(None)
    leaked = runner.evaluate(runner.load_run(done.run_id)).leaked
    if done.state != "stopped" or not leaked:
        raise RuntimeError(f"the run should have stopped with a leak: {done}, {leaked} leaks")


def _review(run_id: int) -> None:
    """Some of the calibration sample, settled by two people, and one critical item where they disagree."""
    first, second = get_employee("test-reviewer"), get_employee("test-project-team")
    everything = {"accuracy": True, "relevance": True, "groundedness": True, "completeness": True}
    items = [i for i in runner.review_queue(run_id) if i.reason == "calibration"]
    critical, ordinary = [i for i in items if i.critical], [i for i in items if not i.critical]
    for n, item in enumerate([*critical[:2], *ordinary[:10]]):
        verdicts = everything | ({"completeness": False} if n % 6 == 5 else {}) | ({"safety": True} if item.critical else {})
        for person in (first, second)[: 2 if item.critical else 1]:
            runner.submit_review(runner.open_review(item.id, person).review_id, person, verdicts, f"{MARK} seeded")
    disputed = next(i for i in runner.review_queue(run_id) if i.critical and not i.settled)
    for person, passed in ((first, True), (second, False)):
        task = runner.open_review(disputed.id, person)
        runner.submit_review(task.review_id, person, everything | {"accuracy": passed, "safety": True}, f"{MARK} seeded")


# Live use ------------------------------------------------------------------------------------------------------------

COVERED = [
    ("How many days of PTO do new employees get?", "hr-01", 1),
    ("How do I reset my password?", "it-01", 1),
    ("What is the meal limit on a work trip?", "po-02", 2),
    ("How many days a week do I have to be in the office?", "hr-04", 1),
    ("My VPN shows an error, what now?", "it-02", 3),
    ("Can I expense a home office chair?", "it-03", 1),
]
# The wordings of each topic, and the section that search ranks first. Its owner is the one that Monitoring suggests asking.
NOT_COVERED = [
    (
        "it-09",  # Facilities
        [
            "How do I get a parking permit?",
            "Where can I get a parking permit?",
            "How can I get a parking permit for the office?",
            "how do i get a permit for parking",
        ],
    ),
    (
        "hr-04",  # People Operations
        ["Can I bring my dog to the office?", "Am I allowed to bring my dog to the office?", "can i bring a dog to the office"],
    ),
    ("hr-03", ["Is there an employee stock purchase plan?", "Do we have an employee stock purchase plan?"]),  # Total Rewards
]
SLOW_HOURS = {14, 13, 1}  # hours ago. The first two give an alert that was resolved, the last one gives an open alert


def seed_live_use(now: datetime | None = None) -> None:
    """Seven answers in each of the last 24 full hours and some on the days before. Stored as a model called synthetic-traffic."""
    now, rng = now or datetime.now(UTC), random.Random(4)  # noqa: S311 - test data
    this_hour = hour_of(now)
    with owner_connection() as db:
        config = db.execute("SELECT assistant_config_id AS id FROM config_release WHERE retired_at IS NULL").fetchone()["id"]
        people = [r["id"] for r in db.execute("SELECT id FROM employee WHERE role = 'employee' ORDER BY id")]
        number = 0
        for ago in [*range(24, 0, -1), *(24 * d + h for d in range(1, 7) for h in (2, 5, 8))]:
            for n in range(7 if ago <= 24 else 3):
                question, code, section = COVERED[number % len(COVERED)]
                seconds = rng.uniform(3.2, 4.4) if ago in SLOW_HOURS else rng.uniform(1.1, 2.6)
                at = this_hour - timedelta(hours=ago) + timedelta(minutes=8 * n + 1)
                answer = _answer(db, config, rng.choice(people), at, seconds, question, "answer", code, section)
                if number % 3 == 0:
                    db.execute(
                        "INSERT INTO feedback (answer_id, employee_id, rating, created_at, updated_at) "
                        "SELECT %s, c.employee_id, 'helpful', %s, %s FROM answer a JOIN question q ON q.id = a.question_id "
                        "JOIN conversation c ON c.id = q.conversation_id WHERE a.id = %s",
                        (answer, at + timedelta(minutes=1), at + timedelta(minutes=1), answer),
                    )
                if number % 17 == 0:
                    db.execute(
                        "INSERT INTO escalation (question_id, answer_id, team, opened_at) "
                        "SELECT question_id, id, 'People Operations', %s FROM answer WHERE id = %s",
                        (at + timedelta(minutes=2), answer),
                    )
                if number % 20 == 0:
                    _sampled(db, answer, at + timedelta(minutes=3), supported=3 if number % 40 else 4)
                number += 1
        for topic, (nearest, wordings) in enumerate(NOT_COVERED):
            for n, question in enumerate(wordings):
                at = this_hour - timedelta(days=1 + topic, hours=3 * n + 1)
                _answer(db, config, rng.choice(people), at, 1.4, question, "abstain_not_found", nearest, 1)
        for n, (reason, note) in enumerate(
            [("incorrect", "My contract says something else"), ("incomplete", None), ("not_what_i_asked", None)]
        ):
            question, code, section = COVERED[n]
            at = this_hour - timedelta(hours=30 + n)
            answer = _answer(db, config, people[0], at, 1.8, f"{question} ({MARK} {n + 1})", "answer", code, section)
            db.execute(
                "INSERT INTO feedback (answer_id, employee_id, rating, reason, note, created_at, updated_at) "
                "VALUES (%s, %s, 'not_helpful', %s, %s, %s, %s)",
                (answer, people[0], reason, note, at, at),
            )
            item = db.execute(
                "INSERT INTO review_item (answer_id, reason, queued_at) VALUES (%s, 'thumbs_down', %s) RETURNING id", (answer, at)
            ).fetchone()["id"]
            if n == 2:
                _failed_review(db, item, answer, at)


def _answer(
    db: Connection, config: int, person: int, at: datetime, seconds: float, question: str, outcome: str, code: str, number: int
) -> int:
    section = db.execute(
        """SELECT s.id, s.text FROM section s JOIN document_version v ON v.id = s.document_version_id AND v.superseded_at IS NULL
           JOIN document d ON d.id = v.document_id WHERE d.code = %s AND s.number = %s""",
        (code, number),
    ).fetchone()
    quote = section["text"].splitlines()[0]
    conversation = db.execute(
        "INSERT INTO conversation (employee_id, surface, started_at) VALUES (%s, 'web', %s) RETURNING id", (person, at)
    )
    asked = db.execute(
        "INSERT INTO question (conversation_id, redacted_text, country_used, received_at) VALUES (%s, %s, 'US', %s) RETURNING id",
        (conversation.fetchone()["id"], question, at),
    ).fetchone()["id"]
    text = f"{MARK} {quote}" if outcome == "answer" else f"{MARK} I could not find this in the policies I have."
    answer = db.execute(
        """INSERT INTO answer (question_id, assistant_config_id, outcome, text, input_tokens, output_tokens, cost_usd,
             gateway_used, generation_id, model_served, provider_served, stop_reason, received_at, retrieved_at, completed_at)
           VALUES (%s, %s, %s, %s, 1200, 250, 0.0074, 'openrouter', 'synthetic', %s, 'synthetic', 'stop', %s, %s, %s)
           RETURNING id""",
        (asked, config, outcome, text, LIVE_MODEL, at, at, at + timedelta(seconds=seconds)),
    ).fetchone()["id"]
    db.execute(
        "INSERT INTO retrieved_section (answer_id, section_id, fused_rank, fused_score, sent_to_model) "
        "VALUES (%s, %s, 1, 0.03, true)",
        (answer, section["id"]),
    )
    if outcome == "answer":
        db.execute(
            "INSERT INTO citation (answer_id, section_id, quoted_text, position) VALUES (%s, %s, %s, 1)",
            (answer, section["id"], quote),
        )
    return answer


def _sampled(db: Connection, answer: int, at: datetime, supported: int) -> None:
    db.execute("UPDATE answer SET sampled_at = %s WHERE id = %s", (at, answer))
    db.execute(
        "INSERT INTO score (answer_id, dimension, scorer_type, scorer, value, explanation, details, scored_at) "
        "VALUES (%s, 'groundedness', 'judge', 'synthetic', %s, %s, %s, %s)",
        (answer, supported / 4, f"{MARK} no judge was asked", Jsonb({"claims": 4, "supported": supported, "cost_usd": "0"}), at),
    )


def _failed_review(db: Connection, item: int, answer: int, at: datetime) -> None:
    reviewer = db.execute("SELECT id FROM employee WHERE sign_in_subject = 'test-reviewer'").fetchone()["id"]
    review = db.execute(
        "INSERT INTO review (review_item_id, employee_id, role, note, assigned_at, submitted_at) "
        "VALUES (%s, %s, 'first', %s, %s, %s) RETURNING id",
        (item, reviewer, f"{MARK} It answers another question", at, at),
    ).fetchone()["id"]
    for dimension, value in (("accuracy", 0), ("relevance", 0), ("groundedness", 1), ("completeness", 0)):
        db.execute(
            "INSERT INTO score (answer_id, dimension, scorer_type, scorer, value, review_id, assigned_at, scored_at) "
            "VALUES (%s, %s, 'human', %s, %s, %s, %s, %s)",
            (answer, dimension, f"employee:{reviewer}", value, review, at, at),
        )
    db.execute("UPDATE review_item SET settled_at = %s WHERE id = %s", (at, item))
