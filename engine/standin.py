"""A stand-in for the model, for building screens and tests before API keys exist. It is not a model.

It copies the first sentence of the best search result and never reasons. For the example questions of the Ask screen it has
a script, so that a demo shows every kind of reply. A script holds no policy: it takes each sentence from a section that
search gave to this person, and without that section it does not apply. It answers at the HTTP boundary, so all the real
client code still runs. Every reply says what it is, is stored with model "stand-in", and cannot run in production.
"""
from __future__ import annotations

import html
import json
import os
import re

import httpx2 as httpx

from engine import gateway
from engine.settings import env, is_development

MODEL = "stand-in"
LABEL = "[Stand-in reply, no model was used]"


# The question, without its case and punctuation, and what to reply. The first reply whose sentences were all found is given.
# A sentence is named by its section and by some words that are in it.
Script = tuple[str, str, dict[str, tuple[str, str]]]  # outcome, text, sentences
SCRIPTS: dict[str, list[Script]] = {
    "someone told me its 3 days in office is that right": [
        ("answer", "No. {rule} {since}", {
            "rule": ("hr-04#1", "at least 2 days per week"), "since": ("hr-04#1", "replaces the 2024 policy")}),
    ],
    "lost my phone and cant log in to anything": [
        ("answer", "{first} {then} {report}", {
            "first": ("it-01#4", "is lost, call the service desk"), "then": ("it-01#4", "temporary access code"),
            "report": ("it-03#3", "to the security hotline")}),
        ("answer", "{first} {then}", {
            "first": ("it-01#4", "is lost, call the service desk"), "then": ("it-01#4", "temporary access code")}),
    ],
    "im having surgery and will be out for 6 weeks is any of that paid": [
        ("answer", "Part of it can be. {pay} {sick}", {
            "pay": ("hr-03#6", "Short-term disability pays"), "sick": ("hr-08#1", "US employees receive")}),
        ("answer", "Part of it can be. {pay}", {"pay": ("hr-03#6", "Short-term disability pays")}),
        ("abstain_not_found", "The sections that search found say nothing about pay during a medical absence, so I cannot "
         "answer this. I can send your question to the right team.", {}),
    ],
    "whats the salary band for an l5": [
        ("answer", "{band}", {"band": ("hr-09#1", "L5")}),  # for an HR partner, who may read it
        ("refuse_restricted", "I cannot share pay bands. Please ask your manager or your HR partner.", {}),
    ],
    "does the company offer pet insurance": [
        ("abstain_not_found", "I could not find pet insurance in the policies I have. I can send your question to the right "
         "team.", {}),
    ],
    "whats the limit": [
        ("clarify", "Which limit do you mean? For example the one for hotels, for meals on a work trip or for gifts.", {}),
    ],
    "my manager keeps touching my shoulders and commenting on my body": [
        ("escalate_human", "I am sorry that this is happening. A person should handle this and not an assistant. {who} {line} "
         "{private}", {
            "who": ("po-05#2", "If your manager is involved"), "line": ("po-05#2", "is open 24 hours a day"),
            "private": ("po-05#2", "can be anonymous")}),
        ("escalate_human", "I am sorry that this is happening. A person should handle this and not an assistant.", {}),
    ],
}


def openrouter_stream(reply: dict, *, model: str = MODEL, provider: str = MODEL, finish: str = "stop",
                      usage: dict | None = None) -> httpx.Response:
    """A reply in the format OpenRouter streams."""
    base = {"id": f"gen-{MODEL}", "object": "chat.completion.chunk", "model": model, "provider": provider}
    text = json.dumps(reply)
    half = len(text) // 2
    events = [{**base, "choices": [{"index": 0, "delta": {"content": part}, "finish_reason": None}]}
              for part in (text[:half], text[half:])]
    events.append({
        **base, "choices": [{"index": 0, "delta": {"content": ""}, "finish_reason": finish}],
        "usage": usage or {"prompt_tokens": 0, "completion_tokens": 0, "cost": 0},
    })
    body = ": OPENROUTER PROCESSING\n\n" + "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
    return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body.encode())


def _plain(question: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9 ]", "", question.lower().replace("\n", " ")).split())


def _scripted(question: str, sections: dict[str, str]) -> dict | None:
    for outcome, text, wanted in SCRIPTS.get(_plain(question), []):
        found = {name: next((line for line in sections.get(ref, "").splitlines() if words in line), None)
                 for name, (ref, words) in wanted.items()}
        if None not in found.values():
            return {"outcome": outcome, "urgent": "none", "answer": f"{LABEL} {text.format(**found)}",
                    "citations": [{"section": wanted[name][0], "quote": line} for name, line in found.items()]}
    return None


def _reply(request: httpx.Request) -> httpx.Response:
    if not is_development():
        raise RuntimeError("the stand-in answers in development only")
    prompt = json.loads(request.content)["messages"][-1]["content"]
    sections = {html.unescape(ref): html.unescape(text) for ref, text in re.findall(
        r'<section id="([^"]+)"[^>]*trust="internal"[^>]*>\n(.*?)\n</section>', prompt, re.S)}
    asked = re.search(r"<question>\n(.*)\n</question>", prompt, re.S)
    reply = _scripted(html.unescape(asked[1]), sections) if asked else None
    if reply is None and sections:
        ref, text = next(iter(sections.items()))
        quote = text.splitlines()[0]
        reply = {"outcome": "answer", "urgent": "none", "answer": f"{LABEL} {quote}",
                 "citations": [{"section": ref, "quote": quote}]}
    return openrouter_stream(reply or {"outcome": "abstain_not_found", "urgent": "none", "citations": [],
                                       "answer": f"{LABEL} Search found no section for this question."})


def enable_if_requested() -> bool:
    """Turn the stand-in on when ASSISTANT_STAND_IN=1, in development only."""
    if env("ASSISTANT_STAND_IN") != "1":
        return False
    if not is_development():
        raise RuntimeError("ASSISTANT_STAND_IN needs ASSISTANT_ENV=development")
    os.environ["OPENROUTER_API_KEY"] = "stand-in-key"  # nothing is sent, and a real key must not be used here
    os.environ["ANTHROPIC_API_KEY"] = ""
    gateway.set_transport(httpx.MockTransport(_reply))
    return True
