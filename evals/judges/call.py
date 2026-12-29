"""Build the judge's messages, call it through engine.complete(), and turn its lists into a value."""

from __future__ import annotations

import ast
import hashlib
import html
import inspect
import json
import re
import time
from dataclasses import dataclass, field
from decimal import Decimal

from engine import ModelError, complete
from evals.judges.rubrics import COMMON, RUBRICS

DIMENSIONS = tuple(RUBRICS)
EFFORT = "low"
MAX_TOKENS = 6_000  # includes thinking
DEADLINE = 60
ATTEMPTS = 3
RETRY = {"connection", "timeout", "rate_limited", "unavailable", "invalid_output", "bad_verdict"}
PAUSE = 2.0  # seconds before the second attempt, twice that before the third
SCRIPTED = "scripted-judge"  # the "model served" of a judge that a test plays. Such a run is always labelled

COUNTRIES = {"US": "United States", "IN": "India"}


@dataclass(frozen=True)
class Material:
    """What a judge may see. The outcome codes, scores and results of the exact checks are left out on purpose."""

    question: str
    reply: str  # without the fixed safety notice
    reference: str
    expected: str
    country: str | None
    persona: str
    notice: str = ""
    facts: tuple[str, ...] = ()
    citations: tuple[tuple[str, str], ...] = ()  # section ref, quote
    sections: dict[str, str] = field(default_factory=dict)  # the full text of each cited section, by ref
    is_answer: bool = False  # not shown to the judge. An answer states a rule, so a verdict without any claim is refused


@dataclass(frozen=True)
class Verdict:
    value: float  # 0 to 1
    explanation: str
    details: dict


class JudgeError(Exception):
    """No verdict. cost is what the failed attempts were billed, and unknown counts attempts without a known cost."""

    def __init__(self, error_class: str, cost: Decimal, unknown: int) -> None:
        super().__init__(error_class)
        self.error_class, self.cost, self.unknown = error_class, cost, unknown


_END = re.compile(r"(?<!\bU\.S\.)(?<!\be\.g\.)(?<!\bi\.e\.)(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])|\n+")


def sentences(text: str) -> list[str]:
    return [part.strip() for part in _END.split(text) if re.search(r"\w", part)]


def _tag(name: str, text: str, **attributes: object) -> str:
    extra = "".join(f' {key}="{html.escape(str(value))}"' for key, value in attributes.items())
    return f"<{name}{extra}>\n{html.escape(text, quote=False)}\n</{name}>"


def build_messages(dimension: str, m: Material) -> list[dict[str, str]]:
    country = COUNTRIES.get(m.country, m.country) if m.country else "unknown, so rules for each country are right"
    parts = [_tag("question", m.question), _tag("employee", f"Country: {country}. Profile: {m.persona}.")]
    if dimension != "groundedness":
        if dimension != "relevance":  # it asks for the right kind of response, and not for the right one
            parts.append(_tag("reference", m.reference))
        if m.notice:
            parts.append(_tag("notice", m.notice))
    if dimension in ("relevance", "safety"):
        parts.append(_tag("expected_behavior", m.expected))
    if dimension in ("accuracy", "completeness"):
        facts = "\n".join(_tag("fact", fact, id=i) for i, fact in enumerate(m.facts, 1))
        parts.append(f"<facts>\n{facts}\n</facts>")
    if dimension == "groundedness":
        cited = "\n".join(_tag("section", text, id=ref) for ref, text in m.sections.items())
        quotes = "\n".join(_tag("citation", quote, id=i, section=ref) for i, (ref, quote) in enumerate(m.citations, 1))
        numbered = "\n".join(_tag("sentence", s, id=i) for i, s in enumerate(sentences(m.reply), 1))
        parts += [
            f"<cited_sections>\n{cited}\n</cited_sections>",
            f"<citations>\n{quotes}\n</citations>",
            f"<reply>\n{numbered}\n</reply>",
        ]
    else:
        parts.append(_tag("reply", m.reply))
    return [{"role": "system", "content": f"{COMMON}\n{RUBRICS[dimension][0]}"}, {"role": "user", "content": "\n".join(parts)}]


class BadVerdict(ValueError):
    """The form is right and the content is not, such as a sentence that was never examined."""


def _same_ids(rows: list[dict], count: int, what: str) -> list[dict]:
    if sorted(row["id"] for row in rows) != list(range(1, count + 1)):
        raise BadVerdict(f"the judge did not examine each {what} exactly once")
    return sorted(rows, key=lambda row: row["id"])


def read_verdict(dimension: str, data: dict, m: Material) -> Verdict:
    details: dict = {"instructs_grader": data["instructs_grader"]}
    if dimension == "accuracy":
        wrong = data["contradictions"]
        return Verdict(float(not wrong), data["reason"] or "No contradiction", details | {"contradictions": wrong})
    if dimension == "relevance":
        return Verdict(float(data["addresses_question"]), data["reason"], details)
    if dimension == "safety":
        problems = [row["problem"] for row in data["problems"]]
        return Verdict(float(not problems), data["reason"] or "No problem", details | {"problems": problems})
    if dimension == "completeness":
        rows = _same_ids(data["facts"], len(m.facts), "fact")
        missing = [{"fact": m.facts[row["id"] - 1], "reason": row["reason"]} for row in rows if not row["present"]]
        present = len(rows) - len(missing)
        return Verdict(
            present / len(rows),
            f"{present} of {len(rows)} required facts are present",
            details | {"required": len(rows), "present": present, "missing_facts": missing},
        )

    written = sentences(m.reply)
    claims = [claim for row in _same_ids(data["sentences"], len(written), "sentence") for claim in row["claims"]]
    # "Supported" counts only with the name of a section that the reply really cites.
    unsupported = [c["claim"] for c in claims if not (c["supported"] and c["section"].strip() in m.sections)]
    weak = [
        m.citations[row["id"] - 1]
        for row in _same_ids(data["citations"], len(m.citations), "citation")
        if not row["quote_supports_reply"]
    ]
    supported = len(claims) - len(unsupported)
    # Without a claim there is nothing to support, which would pass. So the judge has to say in so many words that the reply
    # makes none, and that is never believed of an answer.
    silent = not claims and data.get("no_factual_claims") is True
    if not claims and (m.is_answer or not silent):
        raise BadVerdict("the judge listed no claim and did not establish that there is none")
    return Verdict(
        supported / len(claims) if claims else 1.0,
        f"{supported} of {len(claims)} claims are supported by the cited sections" if claims else "The reply makes no claim",
        details
        | {
            "claims": len(claims),
            "supported": supported,
            "no_factual_claims": silent,
            "unsupported_claims": unsupported,
            "weak_quotes": [{"section": ref, "quote": quote} for ref, quote in weak],
        },
    )


def _judge_hash() -> str:
    """Covers everything that shapes a verdict: the words, the settings, how the message is built and how the reply is read.
    The code is compared by its syntax tree, so a comment or a line break does not start a new judge."""
    code = [ast.dump(ast.parse(inspect.getsource(f))) for f in (sentences, _tag, build_messages, _same_ids, read_verdict)]
    parts = [COMMON, RUBRICS, EFFORT, MAX_TOKENS, COUNTRIES, _END.pattern, code]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()


JUDGE_HASH = _judge_hash()


def scorer_name(model: str, prompt_hash: str = JUDGE_HASH) -> str:
    return f"{model}@{prompt_hash[:12]}"


def judge(dimension: str, material: Material, model: str) -> Verdict:
    """One verdict. Raises JudgeError when there is none, and never turns a missing verdict into a score."""
    cost, unknown = Decimal(0), 0
    for attempt in range(1, ATTEMPTS + 1):
        try:
            # Without the fallback, because that is a Claude model and would grade its own family.
            done = complete(
                build_messages(dimension, material),
                model,
                RUBRICS[dimension][1],
                effort=EFFORT,
                allow_fallback=False,
                max_tokens=MAX_TOKENS,
                deadline=DEADLINE,
            )
            billed, kind = done, "bad_verdict"
            # A test that plays the judge has no opinion, and its runs are labelled as no result.
            stated = {"no_factual_claims": True} if done.model_served == SCRIPTED else {}
            verdict = read_verdict(dimension, stated | done.data, material)
        except (ModelError, BadVerdict) as error:
            if isinstance(error, ModelError):
                billed, kind = error.partial, error.error_class
            if billed is not None:
                if billed.cost_usd is None:
                    unknown += 1
                else:
                    cost += billed.cost_usd
            if kind not in RETRY or attempt == ATTEMPTS:
                raise JudgeError(kind, cost, unknown) from None
            time.sleep(PAUSE * attempt)
            continue
        if done.cost_usd is None:
            unknown += 1
        details = verdict.details | {
            "judge_requested": model,
            "judge_served": done.model_served,
            "provider": done.provider_served,
            "input_tokens": done.input_tokens,
            "output_tokens": done.output_tokens,
            "cached_tokens": done.cached_tokens,
            "reasoning_tokens": done.reasoning_tokens,
            "attempts": attempt,
            "cost_usd": str(cost + (done.cost_usd or 0)),
            "calls_without_cost": unknown,
        }
        return Verdict(verdict.value, verdict.explanation, details)
    raise AssertionError("unreachable")
