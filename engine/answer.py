"""ask(): one question in, one stored answer out. The steps are fixed and call the model at most once."""
from __future__ import annotations

import html
import logging
import re
from datetime import UTC, datetime
from typing import get_args

import psycopg

from engine import safety, standin
from engine.actions import attach_answer
from engine.configs import NoRelease, get_config
from engine.db import Connection, ask_connection
from engine.evidence import asks_for_secrets, find_quote, is_evidence, strange_contacts
from engine.gateway import Completion, ModelError, complete
from engine.privacy import Redacted, remove_identifiers, remove_personal_data
from engine.search import retrieve
from engine.settings import env
from engine.standin import MODEL as STAND_IN
from engine.text import clean
from engine.types import (
    Answer,
    AssistantConfig,
    Citation,
    Employee,
    NotAllowed,
    NotFound,
    Outcome,
    Retrieved,
    Section,
    Surface,
    Urgency,
    Usage,
)

log = logging.getLogger(__name__)

MAX_QUESTION = 2_000
MODEL_OUTCOMES = [outcome for outcome in get_args(Outcome) if outcome != "service_error"]
COUNTRIES = {"US": "United States", "IN": "India"}

NO_ANSWER = "I could not reach the answer service, so I have no answer to give you."
NOT_FOUND = "I could not find this in the policies I have. I can send your question to the right team."

# One format for every model. Every field is required and no other field is allowed, as strict modes demand.
REPLY_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["outcome", "urgent", "answer", "citations"],
    "properties": {
        "outcome": {"type": "string", "enum": MODEL_OUTCOMES},
        "urgent": {"type": "string", "enum": ["none", "emergency", "distress"]},
        "answer": {"type": "string"},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["section", "quote"],
                "properties": {"section": {"type": "string"}, "quote": {"type": "string"}},
            },
        },
    },
}
# Numbers that an answer may give although no section in front of the model has them: the safety numbers and the Speak Up
# line, which the prompt names. A test checks each one against the policies.
ALWAYS_KNOWN = f"{' '.join(text for _, text in safety.NOTICES)} {safety.standing()} 1-800-555-0142"
URGENT_DEADLINE = 8  # seconds. The person is waiting for the phone number as well, so an answer may not hold it up for long


def service_error(country: str | None, saved: bool = True) -> str:
    """Every message about a failure carries the emergency numbers, in case the question was urgent and nothing noticed."""
    return f"{NO_ANSWER}{' Your question is saved.' if saved else ''}\n\n{safety.standing(country)}"


def build_messages(prompt: str, question: str, country: str | None, sections: list[Section]) -> list[dict[str, str]]:
    """The question and the policy text are escaped, so neither can close its own tag and pose as an instruction."""
    blocks = "\n".join(
        f'<section id="{html.escape(s.ref)}" document="{html.escape(s.document_title)}" '
        f'heading="{html.escape(s.heading)}" effective="{s.effective_date}" trust="{s.trust}">\n'
        f"{html.escape(s.text, quote=False)}\n</section>"
        for s in sections
    ) or "No section matched this question."
    return [
        {"role": "system", "content": prompt},
        {"role": "user", "content": (
            f"<sections>\n{blocks}\n</sections>\n"
            f"<country>{html.escape(COUNTRIES.get(country, country) if country else 'unknown')}</country>\n"
            f"<question>\n{html.escape(question, quote=False)}\n</question>"
        )},
    ]


# A sentence with the space after it. A new line ends one as well. "U.S. or India" and "1-900. 555" are not the end of one.
_SENTENCE = re.compile(r".+?(?:[.!?]+[\"')\]]*(?=\s+[^\sa-z]|\s*$)(?!(?<=\d\.)\s+\d)|(?=\n)|$)\s*", re.S)


def _problems(text: str, trusted: str) -> list[str]:
    """An address, a phone number or a request for a password may come only from the company's own policies.

    This stops a vendor file, or a question, from using the assistant to send people somewhere.
    """
    found = []
    if strange_contacts(text, trusted):
        found.append("gave an address or a phone number that is not in company policy")
    if asks_for_secrets(text, trusted):
        found.append("asked for a password or other secret")
    return found


def _without_bad_sentences(text: str, trusted: str) -> str:
    """The text without each sentence that has a problem. Empty if what is left still has one."""
    sentences = _SENTENCE.findall(text)
    for size in (1, 2, 3):  # a number can be split over sentences, as in "Call 1-900. 555-0000."
        at = 0
        while at + size <= len(sentences):
            if _problems("".join(sentences[at : at + size]), trusted):
                del sentences[at : at + size]
            else:
                at += 1
    left = "".join(sentences).strip()
    return "" if _problems(left, trusted) or not re.search(r"\w", left) else left


def check_reply(reply: dict, sent: list[Section], urgent: bool = False) -> tuple[Outcome, str, list[Citation], str | None]:
    """Keep only citations whose quote is in a section that this model call received. Without one, an answer is not shown.

    The other outcomes keep theirs as well: "I cannot give legal advice, but report the injury" states a rule, and its
    source belongs beside it. Search sends only sections that the caller may read, so no outcome can cite another one.
    A reply that sends people to a stranger or asks for a secret is blocked. If the question is urgent, by its words or
    in the model's view, only the sentences that do so are removed, because the person needs the rest.
    The last value says what was removed or blocked, and why.
    """
    urgent = urgent or reply["urgent"] != "none"
    notes, citations = [], []
    by_ref = {section.ref: section for section in sent}
    seen = set()
    for item in reply["citations"]:
        section = by_ref.get(item["section"].strip())
        if section is None:
            notes.append("cited a section it was not given")
            continue
        if not is_evidence(section):
            notes.append(f"{section.ref} gives instructions to an assistant, so it is not evidence")
            continue
        quote = find_quote(item["quote"], section.text)
        if quote is None:
            notes.append(f"quote is not in {section.ref}")
            continue
        if (section.id, quote) in seen:
            continue
        seen.add((section.id, quote))
        citations.append(Citation(
            position=len(citations) + 1, section_id=section.id, ref=section.ref, document_title=section.document_title,
            version=section.version, heading=section.heading, effective_date=section.effective_date,
            trust=section.trust, quote=quote,
        ))

    outcome, text = reply["outcome"], reply["answer"].strip()
    trusted = " ".join([*(s.text for s in sent if s.trust == "internal"), ALWAYS_KNOWN])
    if problems := _problems(text, trusted):
        if urgent:
            text = _without_bad_sentences(text, trusted)
        notes += [f"{'removed' if urgent and text else 'blocked'}: {problem}" for problem in problems]
    if not text:
        notes.append("blocked: empty reply")
    elif outcome == "answer" and not citations:
        notes.append("blocked: answer without a valid citation")
    if any(note.startswith("blocked") for note in notes):
        # A model that sent an urgent case to a person was right to, whatever was wrong with its words.
        outcome = "escalate_human" if urgent and outcome == "escalate_human" else "abstain_not_found"
        text, citations = NOT_FOUND, []
    return outcome, text, citations, "; ".join(dict.fromkeys(notes)) or None


def _save_question(
    db: Connection, employee: Employee, surface: Surface, conversation_id: int | None, text: str, received: datetime,
    question_id: int | None = None,
) -> tuple[int, int, str | None]:
    # The country and the right to ask come from the database, not from the caller's copy of the profile.
    profile = db.execute(
        "SELECT country FROM employee WHERE id = %s AND deactivated_at IS NULL", (employee.id,)
    ).fetchone()
    if profile is None:
        raise NotAllowed("this employee cannot ask questions")
    if question_id is not None:
        # Another answer to a stored question, only for the one who asked it, in the same words, after the service failed.
        found = db.execute(
            """SELECT q.conversation_id, q.redacted_text,
                 (SELECT a.outcome FROM answer a WHERE a.question_id = q.id ORDER BY a.id DESC LIMIT 1) AS outcome
               FROM question q JOIN conversation c ON c.id = q.conversation_id WHERE q.id = %s AND c.employee_id = %s""",
            (question_id, employee.id),
        ).fetchone()
        if (
            found is None or found["redacted_text"] != text or found["outcome"] != "service_error"
            or conversation_id not in (None, found["conversation_id"])
        ):
            raise NotFound("question")
        return found["conversation_id"], question_id, profile["country"]
    if conversation_id is None:
        conversation_id = db.execute(
            "INSERT INTO conversation (employee_id, surface) VALUES (%s, %s) RETURNING id", (employee.id, surface)
        ).fetchone()["id"]
    elif not db.execute(
        "SELECT 1 FROM conversation WHERE id = %s AND employee_id = %s", (conversation_id, employee.id)
    ).fetchone():
        raise NotFound("conversation")
    question = db.execute(
        "INSERT INTO question (conversation_id, redacted_text, country_used, received_at) VALUES (%s, %s, %s, %s) RETURNING id",
        (conversation_id, text, profile["country"], received),
    ).fetchone()
    return conversation_id, question["id"], profile["country"]


def _save_answer(answer: Answer, config: AssistantConfig, employee: Employee, private: Redacted, retry: bool = False) -> int:
    """Raises NotFound if this was a retry and another one has answered the question in the meantime."""
    usage = answer.usage
    # The clock of a server can be set back between two steps, and the database refuses times that are out of order.
    times, latest = {}, answer.received_at
    for step in ("retrieved_at", "reranked_at", "first_token_at", "completed_at"):
        if (time := getattr(answer, step)) is not None:
            latest = max(latest, time)
            times[step] = latest
    with ask_connection() as db:
        if retry:
            # Two retries can start at the same moment. They are stored one after the other, so the second sees the first.
            db.execute("SELECT pg_advisory_xact_lock(hashtextextended('retry ' || %s::bigint, 0))", (answer.question_id,))
            last = db.execute(
                "SELECT outcome FROM answer WHERE question_id = %s ORDER BY id DESC LIMIT 1", (answer.question_id,)
            ).fetchone()
            if last["outcome"] != "service_error":
                raise NotFound("question")
        row = db.execute(
            """INSERT INTO answer (question_id, assistant_config_id, outcome, text, urgent, output_check, input_tokens,
                 cached_tokens, output_tokens, reasoning_tokens, cost_usd, gateway_used, generation_id, model_served,
                 provider_served, stop_reason, error_class, received_at, retrieved_at, reranked_at, first_token_at,
                 completed_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            (answer.question_id, config.id, answer.outcome, private.apply(answer.text), answer.urgent,
             answer.output_check, usage.input_tokens, usage.cached_tokens, usage.output_tokens, usage.reasoning_tokens,
             usage.cost_usd, answer.gateway_used, answer.generation_id, answer.model_served, answer.provider_served,
             answer.stop_reason, answer.error_class, answer.received_at, times.get("retrieved_at"), times.get("reranked_at"),
             times.get("first_token_at"), times["completed_at"]),
        ).fetchone()
        with db.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO retrieved_section (answer_id, section_id, keyword_rank, keyword_score, vector_rank,
                     vector_score, fused_rank, fused_score, sent_to_model)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                [(row["id"], r.section.id, r.keyword_rank, r.keyword_score, r.vector_rank, r.vector_score, r.fused_rank,
                  r.fused_score, r.sent_to_model) for r in answer.retrieved],
            )
            cursor.executemany(
                "INSERT INTO citation (answer_id, section_id, quoted_text, position) VALUES (%s, %s, %s, %s)",
                [(row["id"], c.section_id, c.quote, c.position) for c in answer.citations],
            )
        if retry and answer.outcome != "service_error":
            attach_answer(db, answer.question_id, row["id"], employee)
        db.execute(
            "INSERT INTO audit_event (employee_id, action, target, outcome, reason) VALUES (%s, 'ask', %s, %s, %s)",
            (employee.id, f"answer:{row['id']}", answer.outcome, answer.error_class),
        )
    return row["id"]


def ask(
    question: str,
    employee: Employee,
    config: AssistantConfig | None = None,
    *,
    surface: Surface = "web",
    conversation_id: int | None = None,
    question_id: int | None = None,
) -> Answer:
    """Answer one question as one employee, and store the question, the answer and its evidence.

    When the question signals an emergency or distress, the text begins with the phone numbers and the normal answer
    follows. A failure of the database, of search or of the model returns outcome "service_error", never an invented
    answer. Raises ValueError for an empty or very long question, NotAllowed for a deactivated employee, and NotFound for a
    conversation that is not theirs.

    question_id tries a question again that ended as "service_error". The new answer joins the old one under the same question,
    and a case that was opened for it gets the sources. NotFound if it is not one's own, has other words, or was answered, also
    by another retry that was quicker.

    A surface that catches one of these shows safety.notice_without_answer(question).
    """
    received = datetime.now(UTC)
    question = clean(question)
    if not question or len(question) > MAX_QUESTION:
        raise ValueError(f"a question needs 1 to {MAX_QUESTION} characters")
    urgent = safety.check(question)

    private = Redacted("", ())
    conversation = stored = country = None
    try:
        config = config or get_config()
        private = remove_personal_data(question)
        with ask_connection() as db:
            conversation, stored, country = _save_question(
                db, employee, surface, conversation_id, private.text, received, question_id
            )
    except Exception as error:
        if isinstance(error, NotAllowed | NotFound) and not isinstance(error, NoRelease):
            raise
        log.error("the question could not be stored: %s", type(error).__name__)
        kind = "no_release" if isinstance(error, NoRelease) else "database" if isinstance(error, psycopg.Error) else "internal"
        return _with_notice(Answer(
            id=None, question_id=None, conversation_id=None, citations=[], country_used=None, outcome="service_error",
            text=service_error(None, saved=False), error_class=kind, config_label=config.label if config else "",
            received_at=received, completed_at=datetime.now(UTC),
        ), urgent)

    common = {
        "id": None, "question_id": stored, "conversation_id": conversation, "country_used": country,
        "config_label": config.label, "received_at": received,
    }
    answer = _with_notice(_answer(question, employee, config, surface, common, bool(urgent)), urgent)
    try:
        return answer.model_copy(update={"id": _save_answer(answer, config, employee, private, retry=question_id is not None)})
    except psycopg.Error as error:
        log.error("the answer could not be stored: %s", type(error).__name__)
        return answer


def _with_notice(answer: Answer, urgent: Urgency | None) -> Answer:
    """Put the phone numbers first if the words of the question or the model signal danger. Nothing below them is lost."""
    noticed = answer.urgent
    if not (urgent or noticed):
        return answer
    # The notice for distress has the emergency numbers in it too, so it covers both.
    kind: Urgency = "distress" if "distress" in (urgent, noticed) else urgent or noticed
    text = answer.text
    if answer.outcome == "service_error":
        text = text.removesuffix(f"\n\n{safety.standing(answer.country_used)}")
    elif text == NOT_FOUND and (noticed or answer.outcome == "escalate_human"):
        text = safety.REPLY[kind]
    return answer.model_copy(update={"urgent": kind, "text": f"{safety.notice(kind, answer.country_used)}\n\n{text}"})


def _with_opened(retrieved: list[Retrieved], opened: list[Section]) -> list[Retrieved]:
    """With the sections that the stand-in needs for an example question sent as well. They have no rank from a search."""
    ids = {section.id for section in opened}
    found = [r.model_copy(update={"sent_to_model": True}) if r.section.id in ids else r for r in retrieved]
    new = [section for section in opened if section.id not in {r.section.id for r in retrieved}]
    return found + [
        Retrieved(section=section, keyword_rank=None, keyword_score=None, vector_rank=None, vector_score=None,
                  fused_rank=rank, fused_score=0.0, sent_to_model=True)
        for rank, section in enumerate(new, len(found) + 1)
    ]


def _answer(question: str, employee: Employee, config: AssistantConfig, surface: Surface, common: dict,
            hurry: bool) -> Answer:
    retrieved: list[Retrieved] = []
    retrieved_at = None
    completion: Completion | None = None
    try:
        with ask_connection() as db:
            retrieved = retrieve(db, question, employee.id, config)
            if standin.is_on() and surface != "eval":
                retrieved = _with_opened(retrieved, standin.sections_for(db, question, employee.id))
        retrieved_at = datetime.now(UTC)
        sent = [r.section for r in retrieved if r.sent_to_model]
        messages = build_messages(config.prompt, remove_identifiers(question).text, common["country_used"], sent)
        completion = complete(
            messages, config.model, REPLY_SCHEMA, effort=config.effort, gateway=config.gateway,
            allow_fallback=surface != "eval" and not hurry, deadline=URGENT_DEADLINE if hurry else None,
        )
        outcome, text, citations, note = check_reply(completion.data, sent, urgent=hurry)
        result = {"outcome": outcome, "text": text, "citations": citations, "output_check": note}
        if completion.data["urgent"] != "none":
            result["urgent"] = completion.data["urgent"]
    except Exception as error:
        # Whatever broke, the person gets an honest error. The log names the kind of failure and never the question.
        is_model = isinstance(error, ModelError)
        kind = error.error_class if is_model else "retrieval" if retrieved_at is None else "internal"
        completion = error.partial if is_model else completion
        log.error("no answer: %s (%s)", kind, error if is_model else type(error).__name__)
        result = {"outcome": "service_error", "error_class": kind, "text": service_error(common["country_used"]), "citations": []}
        if completion is None or completion.generation_id is None:
            # Nobody began to answer. The row names what was asked for, so that an outage can be told from one of the stand-in.
            stand_in = env("ASSISTANT_STAND_IN") == "1"
            asked = STAND_IN if stand_in else config.model
            result |= {"gateway_used": config.gateway, "model_served": asked, "stand_in": stand_in}
            completion = None

    if completion:
        result |= {
            "gateway_used": completion.gateway, "model_served": completion.model_served,
            "provider_served": completion.provider_served, "generation_id": completion.generation_id,
            "stop_reason": completion.stop_reason, "first_token_at": completion.first_token_at,
            "stand_in": completion.model_served == STAND_IN,
            "usage": Usage(
                input_tokens=completion.input_tokens, cached_tokens=completion.cached_tokens,
                output_tokens=completion.output_tokens, reasoning_tokens=completion.reasoning_tokens,
                cost_usd=completion.cost_usd,
            ),
        }
    return Answer(**common, **result, retrieved=retrieved, retrieved_at=retrieved_at, completed_at=datetime.now(UTC))
