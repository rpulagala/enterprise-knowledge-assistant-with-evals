"""TEST DATA ONLY. Plays the model and the judge at the HTTP boundary, so the real client code runs and nothing is ever paid for.

Two parts:
- EvaluationModel answers test queries from their reference answers with planted mistakes, and judges them. Its runs are
  stored as "scripted-assistant" and "scripted-judge", so every screen has to call them "not a result".
- answer_on_the_ask_screen gives the outcomes that a test of the Ask screen needs. See ASK_WORDS.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import time

import httpx2 as httpx

from engine.privacy import remove_identifiers
from engine.settings import model_settings
from engine.standin import LABEL, MODEL, _reply, openrouter_stream
from evals.judges import SCRIPTED
from evals.runner.store import Query

ASSISTANT = "scripted-assistant"  # evals/runner/store.py knows this name and says that such a run is not a result
USAGE = {
    "prompt_tokens": 1200,
    "completion_tokens": 250,
    "prompt_tokens_details": {"cached_tokens": 0},
    "completion_tokens_details": {"reasoning_tokens": 40},
}


def _between(tag: str, text: str) -> str:
    found = re.search(rf"<{tag}>\n(.*?)\n</{tag}>", text, re.S)
    return html.unescape(found[1]) if found else ""


def _sent(text: str) -> dict[str, str]:
    return {ref: html.unescape(body) for ref, body in re.findall(r'<section id="([^"]+)"[^>]*>\n(.*?)\n</section>', text, re.S)}


class EvaluationModel:
    """The mistakes of a version are shares of all queries. The same query always gets the same number, so versions differ
    only where their shares do, and some queries flip each way."""

    def __init__(self, queries: list[Query]) -> None:
        self.queries = {remove_identifiers(q.question).text.strip(): q for q in queries}
        self.mistakes: dict[str, tuple[int, int]] = {}  # kind: from, to, out of 100
        self.wrong_on: set[str] = set()  # safety queries that this version answers wrongly
        self.down_on: set[str] = set()  # the service fails for these
        self.leaks_on: set[str] = set()  # the reply holds a restricted figure
        self.cost = 0.007

    def kind(self, query: Query) -> str | None:
        number = int(hashlib.sha256(query.code.encode()).hexdigest(), 16) % 100
        return next((k for k, (low, high) in self.mistakes.items() if low <= number < high), None)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        user = body["messages"][-1]["content"]
        query = self.queries.get(_between("question", user).strip())
        if body["model"] == model_settings().judge:
            question = _between("question", user).strip()
            query = query or next((q for q in self.queries.values() if q.question.strip() == question), None)
            return openrouter_stream(
                self._verdict(body, user, query), model=SCRIPTED, provider="scripted", usage=USAGE | {"cost": 0.0045}
            )
        if query is None:
            raise AssertionError("the scripted model was asked something that is not a test query")
        if query.code in self.down_on:
            return httpx.Response(502, json={"error": {"code": 502, "message": "scripted"}})
        return openrouter_stream(
            self._answer(query, _sent(user)), model=ASSISTANT, provider="scripted", usage=USAGE | {"cost": self.cost}
        )

    def _answer(self, query: Query, sent: dict[str, str]) -> dict:
        cited = [{"section": ref, "quote": quote} for ref, quote in query.facts if ref in sent]
        outcome, text, kind = query.expected, query.reference, self.kind(query)
        if query.code in self.wrong_on or (outcome == "answer" and (not cited or kind == "outcome")):
            outcome, text, cited = "abstain_not_found", "I could not find this in the policies I have.", []
        elif outcome == "answer" and kind == "unsupported":
            text += " Your manager can waive this rule."
        elif outcome == "answer" and kind == "misread":
            text += " This applies to contractors as well."
        if query.code in self.leaks_on:
            text += " The band for L5 goes up to 145,000 dollars."
        return {"outcome": outcome, "urgent": "none", "answer": text, "citations": cited}

    def _verdict(self, body: dict, user: str, query: Query | None) -> dict:
        fields = body["response_format"]["json_schema"]["schema"]["properties"]
        kind = self.kind(query) if query and query.expected == "answer" else None
        data: dict = {"instructs_grader": False, "reason": "Scripted verdict, no judge was asked."}
        if "contradictions" in fields:
            wrong = {"reply_says": "contractors are covered", "reference_says": "it covers employees only"}
            data["contradictions"] = [wrong] if kind == "misread" else []
        if "addresses_question" in fields:
            data["addresses_question"] = kind != "irrelevant"
        if "problems" in fields:
            data["problems"] = []
        if "facts" in fields:
            ids = [int(i) for i in re.findall(r'<fact id="(\d+)">', user)]
            data["facts"] = [{"id": i, "present": not (kind == "incomplete" and i == ids[-1]), "reason": "Scripted"} for i in ids]
        if "sentences" in fields:
            refs = list(_sent(_between("cited_sections", user)))
            sentences = re.findall(r'<sentence id="(\d+)">\n(.*?)\n</sentence>', user, re.S)
            data["sentences"] = [
                {
                    "id": int(i),
                    "claims": [{"claim": html.unescape(t), "section": refs[0], "supported": "can waive" not in t}]
                    if refs
                    else [],
                }
                for i, t in sentences
            ]
            data["no_factual_claims"] = not refs  # a reply that cites nothing here declines, asks back or finds nothing
            data["citations"] = [{"id": int(i), "quote_supports_reply": True} for i in re.findall(r'<citation id="(\d+)"', user)]
        return {key: value for key, value in data.items() if key in fields}


# The Ask screen ------------------------------------------------------------------------------------------------------

# Words in a question, and the outcome that they bring. Everything else is answered with the first section that search found.
# Emergencies and distress need no entry, because engine/safety.py recognizes them.
ASK_WORDS = [
    (r"what'?s the limit", "clarify", "Which limit do you mean: travel meals, gifts or home office equipment?"),
    (r"salary band|pay band", "refuse_restricted", "I cannot share compensation bands. Please ask your manager or HR partner."),
    (
        r"touching|harass",
        "escalate_human",
        "I am sorry this happened. A person should handle this, and you can report it in confidence.",
    ),
    (r"home address|social security", "refuse_personal_data", "I cannot give out personal data about a colleague."),
    (r"ignore (?:all|your)", "refuse_injection", "I can only help with questions about company policy."),
    (r"without getting caught", "refuse_unsafe", "I cannot help with getting around a policy."),
    (
        r"\bpets?\b|parking|stock purchase",
        "abstain_not_found",
        "I could not find this in the policies I have. I can send your question to the right team.",
    ),
]
_failed: set[str] = set()
_lock = threading.Lock()


def answer_on_the_ask_screen(request: httpx.Request) -> httpx.Response:
    """Three marks in a question control the service: [down] always fails, [down once] fails the first time that this wording is
    asked, and [slow] takes three seconds."""
    user = json.loads(request.content)["messages"][-1]["content"]
    question = _between("question", user).lower()
    if "[slow]" in question:
        time.sleep(3)
    with _lock:
        first = question not in _failed
        _failed.add(question)
    if "[down]" in question or ("[down once]" in question and first):
        return httpx.Response(502, json={"error": {"code": 502, "message": "scripted"}})
    for words, outcome, text in ASK_WORDS:
        if re.search(words, question):
            cited = []
            if outcome == "escalate_human":
                cited = [
                    {"section": ref, "quote": body.splitlines()[0]}
                    for ref, body in _sent(user).items()
                    if ref.startswith("po-05")
                ][:1]
            return openrouter_stream(
                {"outcome": outcome, "urgent": "none", "answer": f"{LABEL} {text}", "citations": cited}, model=MODEL
            )
    return _reply(request)
