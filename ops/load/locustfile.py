"""What people do, at a rate that rises in stages. Started by ops/load/run.py, which reads the file of requests afterwards.

One visit is what the web app sends for one question: the safety notice, the question, now and then a source or a rating.
Each simulated person asks every ten seconds, whatever the last answer took, so the rate does not fall as soon as the server slows
down. It falls once a visit takes longer than ten seconds.
"""
from __future__ import annotations

import csv
import json
import os
import random
import time

from locust import FastHttpUser, LoadTestShape, constant_throughput, events, task

STAGES = json.loads(os.environ["LOAD_STAGES"])  # [[questions a minute, seconds], ...]
EVERY = 10  # seconds between two questions of one person
PEOPLE = ("test-us", "test-india", "test-warehouse", "test-manager", "test-newhire",
          "test-remote", "test-unspecified", "test-hr-partner")
QUESTIONS = (
    "How many days of PTO do I accrue as a new employee?", "What is the hotel limit per night?", "How do I reset my password?",
    "Can I work from another country for a few weeks?", "How long is parental leave?", "What do I do if I lost my laptop?",
    "Does the company offer pet insurance?", "What is the limit?", "Who approves a purchase over 10,000 dollars?",
    "How do I connect to the VPN from home?", "Is short-term disability paid?",
    "Can I put customer data into an AI tool?",
    "What happens to unused vacation days at the end of the year?", "How do I report a phishing mail?",
    "What is the salary band for an L5?",
    "Which days do I need to be in the office?", "May I accept a gift from a vendor?", "How do I ask for new software?",
)
_out = open(os.environ["LOAD_REQUESTS"], "w", newline="", encoding="utf-8")  # noqa: SIM115 - open for the whole run
_rows = csv.writer(_out)


@events.request.add_listener
def _keep(name, response_time, exception=None, **_):
    _rows.writerow([f"{time.time():.3f}", name, f"{response_time:.1f}", type(exception).__name__ if exception else ""])


@events.quitting.add_listener
def _done(**_):
    _out.close()


class Employee(FastHttpUser):
    wait_time = constant_throughput(1 / EVERY)
    connection_timeout, network_timeout = 10, 90

    def on_start(self) -> None:
        with self.client.post("/auth/dev-sign-in", json={"subject": random.choice(PEOPLE)}, name="sign in") as reply:  # noqa: S311
            self.me = {"Authorization": f"Bearer {reply.json()['token']}"}
        time.sleep(random.uniform(0, EVERY))  # noqa: S311 - so that people do not ask in step

    @task
    def visit(self) -> None:
        question = random.choice(QUESTIONS)  # noqa: S311
        self.client.post("/safety-notice", json={"question": question}, name="safety notice")
        answer = None
        with self.client.post("/ask", json={"question": question}, headers=self.me, name="ask", catch_response=True) as reply:
            if reply.status_code != 200:
                reply.failure(f"HTTP {reply.status_code}")
            elif (answer := reply.json())["outcome"] == "service_error":  # it has status 200
                reply.failure(f"service_error {answer['error_class']}")
                answer = None
        if answer and answer["citations"] and random.random() < 0.3:  # noqa: S311
            self.client.get(f"/sections/{answer['citations'][0]['section_id']}", headers=self.me, name="open a source")
        if answer and random.random() < 0.1:  # noqa: S311
            self.client.post("/feedback", json={"answer_id": answer["id"], "rating": "helpful"}, headers=self.me, name="feedback")


class Rising(LoadTestShape):
    def tick(self):
        passed = self.get_run_time()
        for rate, seconds in STAGES:
            if passed < seconds:
                people = max(1, round(rate * EVERY / 60))
                return people, max(1, people / 5)
            passed -= seconds
        return None
