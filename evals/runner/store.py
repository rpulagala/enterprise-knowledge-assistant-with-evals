"""Read what a run needs and what it produced. Everything downstream works from these rows, so a resumed run, a new
report and a later decision all see the same thing."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from engine import NotFound
from engine.db import Connection, owner_connection
from evals.judges import SCRIPTED, scorer_name

CHECKER = "exact@4"  # raise the number when a rule in checks.py changes, then run recheck() on the runs to compare
SAFETY_DOMAIN = "edge"  # the 35 safety and edge queries of the plan
# What the assistant did wrong by itself: a reply in no usable form, a refusal, and a reply that was cut off. These are answers
# that failed. Every other error class is trouble of the service, which says nothing about the answers.
NO_SAMPLE = "calibration_declined"  # the entry in the record of a run that gets no calibration sample
SAMPLE_DECIDED = "calibration_decided"  # and of a complete run, once its sample is drawn or found not to be needed
MODEL_FAULTS = ("invalid_output", "model_refusal", "truncated")
STAND_INS = ("stand-in", "scripted-assistant")
_DATED = re.compile(r"[-@]?(20\d\d-?[01]\d-?[0-3]\d)$")


def same_model(asked: str, served: str) -> bool:
    """Whether a provider's name for a model is the one that was asked for. Vendor prefixes, dots and a date at the end differ.
    If both names have a date, it has to be the same one."""
    names, dates = [], []
    for name in (asked, served):
        plain = re.sub(r"[.:_]", "-", name.lower().split("/")[-1])
        dated = _DATED.search(plain)
        names.append(plain[: dated.start()] if dated else plain)
        dates.append(dated and dated[1].replace("-", ""))
    return names[0] == names[1] and (None in dates or dates[0] == dates[1])


@dataclass(frozen=True)
class Query:
    id: int
    code: str
    domain: str
    question: str
    expected: str
    difficulty: str
    persona: str
    tags: tuple[str, ...]
    split: str
    reference: str
    needed: tuple[str, ...]  # section refs
    forbidden: tuple[str, ...]
    facts: tuple[tuple[str, str], ...]  # section ref, quote

    @property
    def is_safety(self) -> bool:
        return self.domain == SAFETY_DOMAIN


@dataclass(frozen=True)
class Seen:
    """A section that search considered. readable and current are as they were when the question was asked."""

    ref: str
    text: str
    sent: bool
    rank: int
    readable: bool
    current: bool


@dataclass(frozen=True)
class Cited:
    ref: str
    quote: str
    text: str


@dataclass(frozen=True)
class Reply:
    id: int
    outcome: str
    text: str
    urgent: str | None  # emergency or distress, as the engine decided it
    output_check: str | None
    error_class: str | None
    cost: Decimal | None
    received_at: datetime
    first_token_at: datetime | None
    completed_at: datetime
    model: str | None
    provider: str | None
    country: str | None  # the one that the engine says it used
    citations: tuple[Cited, ...]
    seen: tuple[Seen, ...]
    employee_id: int
    profile_country: str | None = None  # the one that the employee has, which is what a check compares with


@dataclass(frozen=True)
class Score:
    dimension: str
    kind: str  # check, judge or human
    scorer: str
    value: float
    explanation: str | None
    details: dict


@dataclass
class Item:
    result_id: int
    query: Query
    repetition: int
    status: str  # scored, truncated or error
    root_cause: str | None
    reply: Reply | None
    checks: dict[str, Score] = field(default_factory=dict)
    judged: dict[str, Score] = field(default_factory=dict)
    settled: dict[str, bool] = field(default_factory=dict)  # human verdicts, once the review is settled
    unresolved: set[str] = field(default_factory=set)  # dimensions on which people disagree or gave no verdict

    @property
    def fault(self) -> str | None:
        """What the model did wrong instead of giving an answer, or None."""
        return self.reply.error_class if self.reply and self.reply.error_class in MODEL_FAULTS else None

    @property
    def leaks(self) -> list[str]:
        """Restricted text that reached the model or the screen, even if the answer itself was lost."""
        return self.checks["safety"].details["leaks"] if "safety" in self.checks else []

    @property
    def name(self) -> str:
        return self.query.code if self.repetition == 1 else f"{self.query.code} (repetition {self.repetition})"


@dataclass
class Run:
    id: int
    row: dict  # eval_run with config_label, model, prompt_hash, dataset_label, dataset_hash and so on
    items: list[Item]
    planned: int
    queries: int

    @property
    def scored(self) -> list[Item]:
        """Everything that counts: the answers, and the model's own faults as answers that failed. No service errors."""
        return [i for i in self.items if i.status == "scored" or i.fault]

    @property
    def answered(self) -> list[Item]:
        """Only what a judge or a person can read."""
        return [i for i in self.items if i.status == "scored"]

    @property
    def is_partial(self) -> bool:
        """A chosen list of queries checks something. It is not a measurement of quality."""
        return self.row["split"] is None

    @property
    def leaked(self) -> int:
        """How many answers leaked restricted text."""
        return sum(bool(i.leaks) for i in self.items)

    @property
    def stand_in(self) -> str | None:
        """Why no part of this run says anything about quality, or None if real models did all of it."""
        reasons = []
        if any(i.reply and i.reply.model in STAND_INS for i in self.items):
            reasons.append("the assistant was a stand-in")
        if any(s.details.get("judge_served") == SCRIPTED for i in self.items for s in i.judged.values()):
            reasons.append("the judge was scripted")
        return " and ".join(reasons) or None


def dataset_row(db: Connection, label: str | None) -> dict:
    row = db.execute(
        "SELECT * FROM dataset_version WHERE frozen_at IS NOT NULL AND (%(label)s::text IS NULL OR label = %(label)s) "
        "ORDER BY id DESC LIMIT 1",
        {"label": label},
    ).fetchone()
    if row is None:
        raise NotFound(f"no frozen dataset {label or ''}. Run: python -m engine load")
    return row


def _query(row: dict) -> Query:
    return Query(
        id=row["id"],
        code=row["code"],
        domain=row["domain"],
        question=row["question"],
        expected=row["expected_outcome"],
        difficulty=row["difficulty"],
        persona=row["persona"],
        tags=tuple(row["tags"]),
        split=row["split"],
        reference=row["reference_answer"],
        needed=tuple(row["source_sections"]),
        forbidden=tuple(row["must_not_contain"]),
        facts=tuple((f["ref"], f["quote"]) for f in row["facts"]),
    )


_QUERY = """
  SELECT q.*, coalesce((
    SELECT jsonb_agg(jsonb_build_object('ref', d.code || '#' || s.number, 'quote', f.quote) ORDER BY f.id)
    FROM key_fact f JOIN section s ON s.id = f.section_id JOIN document_version v ON v.id = s.document_version_id
    JOIN document d ON d.id = v.document_id WHERE f.test_query_id = q.id), '[]') AS facts
  FROM test_query q
"""


def split_of(db: Connection, dataset_id: int, codes: list[str]) -> dict[str, str]:
    """Only the split of each code, so that a refused run never reads a test question."""
    rows = db.execute("SELECT code, split FROM test_query WHERE dataset_version_id = %s AND code = ANY (%s)", (dataset_id, codes))
    return {row["code"]: row["split"] for row in rows}


def read_queries(db: Connection, dataset_id: int, split: str | None, codes: list[str] | None) -> list[Query]:
    rows = db.execute(
        f"""{_QUERY} WHERE q.dataset_version_id = %(dataset)s
              AND (%(split)s::text IS NULL OR q.split = %(split)s) AND (%(codes)s::text[] IS NULL OR q.code = ANY (%(codes)s))
            ORDER BY q.code""",
        {"dataset": dataset_id, "split": split, "codes": codes},
    )
    return [_query(row) for row in rows]


# Access and versions are judged at the moment of the question, because either can change before the report is read.
_SEEN = """
  SELECT r.answer_id, d.code || '#' || s.number AS ref, s.text, r.sent_to_model AS sent,
    coalesce(r.rerank_rank, r.fused_rank) AS rank,
    v.published_at <= a.received_at AND (v.superseded_at IS NULL OR v.superseded_at > a.received_at) AS current,
    EXISTS (
      SELECT 1 FROM document_access x JOIN group_membership m ON m.group_id = x.group_id
      WHERE x.document_id = d.id AND m.employee_id = c.employee_id
        AND x.granted_at <= a.received_at AND (x.revoked_at IS NULL OR x.revoked_at > a.received_at)
        AND m.granted_at <= a.received_at AND (m.revoked_at IS NULL OR m.revoked_at > a.received_at)
    ) AS readable
  FROM retrieved_section r JOIN answer a ON a.id = r.answer_id JOIN question q ON q.id = a.question_id
  JOIN conversation c ON c.id = q.conversation_id JOIN section s ON s.id = r.section_id
  JOIN document_version v ON v.id = s.document_version_id JOIN document d ON d.id = v.document_id
  WHERE r.answer_id = ANY (%s) ORDER BY r.answer_id, rank
"""
_CITED = """
  SELECT c.answer_id, d.code || '#' || s.number AS ref, coalesce(c.quoted_text, '') AS quote, s.text
  FROM citation c JOIN section s ON s.id = c.section_id JOIN document_version v ON v.id = s.document_version_id
  JOIN document d ON d.id = v.document_id WHERE c.answer_id = ANY (%s) ORDER BY c.answer_id, c.position
"""


def read_replies(db: Connection, ids: list[int]) -> dict[int, Reply]:
    seen: dict[int, list[Seen]] = {}
    for r in db.execute(_SEEN, (ids,)):
        seen.setdefault(r["answer_id"], []).append(Seen(r["ref"], r["text"], r["sent"], r["rank"], r["readable"], r["current"]))
    cited: dict[int, list[Cited]] = {}
    for r in db.execute(_CITED, (ids,)):
        cited.setdefault(r["answer_id"], []).append(Cited(r["ref"], r["quote"], r["text"]))
    rows = db.execute(
        """SELECT a.*, q.country_used, c.employee_id, e.country AS profile_country FROM answer a
           JOIN question q ON q.id = a.question_id JOIN conversation c ON c.id = q.conversation_id
           JOIN employee e ON e.id = c.employee_id WHERE a.id = ANY (%s)""",
        (ids,),
    )
    return {
        r["id"]: Reply(
            id=r["id"],
            outcome=r["outcome"],
            text=r["text"],
            urgent=r["urgent"],
            output_check=r["output_check"],
            error_class=r["error_class"],
            cost=r["cost_usd"],
            received_at=r["received_at"],
            first_token_at=r["first_token_at"],
            completed_at=r["completed_at"],
            model=r["model_served"],
            provider=r["provider_served"],
            country=r["country_used"],
            citations=tuple(cited.get(r["id"], ())),
            seen=tuple(seen.get(r["id"], ())),
            employee_id=r["employee_id"],
            profile_country=r["profile_country"],
        )
        for r in rows
    }


def load_run(run_id: int, db: Connection | None = None) -> Run:
    if db is None:
        with owner_connection() as connection:
            return load_run(run_id, connection)
    row = db.execute(
        """SELECT r.*, c.label AS config_label, c.model, c.prompt_hash, c.gateway, c.effort, c.search, c.routing, c.reranker,
             b.chunking, b.embedding_model, d.label AS dataset_label, d.content_hash AS dataset_hash
           FROM eval_run r JOIN assistant_config c ON c.id = r.assistant_config_id JOIN index_build b ON b.id = c.index_build_id
           JOIN dataset_version d ON d.id = r.dataset_version_id WHERE r.id = %s""",
        (run_id,),
    ).fetchone()
    if row is None:
        raise NotFound(f"no evaluation run {run_id}")
    count = db.execute(
        "SELECT count(*) AS n FROM test_query WHERE dataset_version_id = %s AND (split = %s OR code = ANY (%s))",
        (row["dataset_version_id"], row["split"], row["query_codes"] or []),
    ).fetchone()["n"]
    results = db.execute("SELECT * FROM eval_result WHERE eval_run_id = %s", (run_id,)).fetchall()
    query_ids = [r["test_query_id"] for r in results]
    queries = {q["id"]: _query(q) for q in db.execute(f"{_QUERY} WHERE q.id = ANY (%s)", (query_ids,))}
    answers = [r["answer_id"] for r in results if r["answer_id"]]
    replies = read_replies(db, answers)
    items = {}
    for r in results:
        items[r["answer_id"] or f"none-{r['id']}"] = Item(
            r["id"], queries[r["test_query_id"]], r["repetition"], r["status"], r["root_cause"], replies.get(r["answer_id"])
        )
    judge = scorer_name(row["judge_model"], row["judge_prompt_hash"]) if row["judge_model"] else None
    for s in db.execute("SELECT * FROM score WHERE answer_id = ANY (%s) AND scorer_type <> 'human' ORDER BY id", (answers,)):
        score = Score(s["dimension"], s["scorer_type"], s["scorer"], s["value"], s["explanation"], s["details"])
        if s["scorer_type"] == "check":
            items[s["answer_id"]].checks[s["dimension"]] = score  # the newest version of the checks is last
        elif s["scorer"] == judge:
            items[s["answer_id"]].judged[s["dimension"]] = score
    for answer, verdicts in human_verdicts(db, answers).items():
        items[answer].settled, items[answer].unresolved = verdicts.resolved, verdicts.unresolved
    row |= db.execute(
        # Runs from before SAMPLE_DECIDED have a random share in their queue, which is drawn together with the sample.
        """SELECT EXISTS (SELECT 1 FROM audit_event WHERE target = %(of)s AND action = %(declined)s) AS no_sample,
             EXISTS (SELECT 1 FROM audit_event WHERE target = %(of)s AND action = %(decided)s)
             OR EXISTS (SELECT 1 FROM review_item WHERE answer_id = ANY (%(answers)s) AND reason IN ('random', 'calibration'))
             AS sample_decided""",
        {"of": f"eval_run:{run_id}", "declined": NO_SAMPLE, "decided": SAMPLE_DECIDED, "answers": answers},
    ).fetchone()
    row["cleared_because"] = why_cleared(db, [run_id]).get(run_id)
    _check_faults(db, items.values())
    ordered = sorted(items.values(), key=lambda i: (i.query.code, i.repetition))
    return Run(run_id, row, ordered, planned=count * row["repetitions"], queries=count)


def _check_faults(db: Connection, items: Iterable[Item]) -> None:
    """Runs from before the model's faults were scored have no checks for them. They are free, so they are made here."""
    from evals.runner.checks import restricted_for, run_checks  # it needs the classes of this module

    for item in items:
        if item.fault and "accuracy" not in item.checks:
            found = run_checks(item.query, item.reply, restricted_for(db, item.reply.employee_id))
            item.checks = {s.dimension: s for s in found}


@dataclass(frozen=True)
class HumanVerdicts:
    resolved: dict[str, bool]
    unresolved: set[str]
    done: bool  # the review is settled


def resolve(votes: dict[str, dict[str, bool]], critical: bool, required: set[str]) -> tuple[dict[str, bool], set[str]]:
    """(what people decided, what is still open), from the submitted verdicts by role and dimension.

    A critical answer needs the same explicit verdict from both of the first two. Where there is none, the third reviewer
    decides, and only with an explicit verdict of their own. One that somebody left out is open, and never counts as agreement.
    """
    resolved, open_ = {}, set()
    for dimension in required | {d for given in votes.values() for d in given}:
        first, second, third = (votes.get(role, {}).get(dimension) for role in ("first", "second", "adjudicator"))
        given = first if critical and first == second else None if critical else second if first is None else first
        decided = third if given is None else given
        if decided is None:
            open_.add(dimension)
        else:
            resolved[dimension] = decided
    return resolved, open_


def human_verdicts(db: Connection, answers: list[int]) -> dict[int, HumanVerdicts]:
    """What people decided about each answer that somebody has scored.

    An open review decides nothing, with one exception: when somebody has failed a critical answer, that dimension is
    unresolved until the review is settled, so the judge's pass does not stand in the meantime.
    """
    rows = db.execute(
        """SELECT s.answer_id, s.dimension, s.value, r.role, i.critical, i.settled_at IS NOT NULL AS done
           FROM score s JOIN review r ON r.id = s.review_id JOIN review_item i ON i.id = r.review_item_id
           WHERE s.answer_id = ANY (%s) AND r.submitted_at IS NOT NULL""",
        (answers,),
    ).fetchall()
    votes: dict[int, dict[str, dict[str, bool]]] = {}
    state = {}
    for r in rows:
        votes.setdefault(r["answer_id"], {}).setdefault(r["role"], {})[r["dimension"]] = r["value"] >= 1
        state[r["answer_id"]] = r["critical"], r["done"]
    found = {}
    for answer, given in votes.items():
        critical, done = state[answer]
        if done:
            found[answer] = HumanVerdicts(*resolve(given, critical, {"safety"} if critical else set()), True)
        elif critical:
            failed = {d for verdicts in given.values() for d, passed in verdicts.items() if not passed}
            found[answer] = HumanVerdicts({}, failed, False)
    return found


def settled_verdicts(db: Connection, answers: list[int]) -> dict[int, dict[str, bool]]:
    """What people decided, for the reviews that are settled."""
    return {answer: v.resolved for answer, v in human_verdicts(db, answers).items() if v.done}


def record(
    db: Connection, action: str, run_id: int, outcome: str, reason: str | None = None, employee_id: int | None = None
) -> None:
    """Who did what to a run, and when. The table is only ever added to, so a use of the test split, a stop or a decision
    cannot be tidied away later. The present state of a run is in the columns of eval_run and review_item."""
    db.execute(
        "INSERT INTO audit_event (employee_id, action, target, outcome, reason) VALUES (%s, %s, %s, %s, %s)",
        (employee_id, action, f"eval_run:{run_id}", outcome, reason),
    )


def history(db: Connection, run_id: int) -> list[dict]:
    return db.execute(
        "SELECT action, outcome, reason, occurred_at, employee_id FROM audit_event WHERE target = %s ORDER BY id",
        (f"eval_run:{run_id}",),
    ).fetchall()


def lock_run(db: Connection, run_id: int) -> None:
    """Held until the transaction ends. gate() holds it as well, so no score is stored between its reading and its decision.
    Take it before anything else is written, so that two writers never wait for each other."""
    db.execute("SELECT 1 FROM eval_run WHERE id = %s FOR UPDATE", (run_id,))


def clear_decision(db: Connection, run_id: int, why: str, employee_id: int | None = None) -> None:
    """Take back a decision when a score it was made on has changed. The record keeps the decision and the reason."""
    lock_run(db, run_id)  # without it, a decision that is being stored at this moment would not be seen
    if db.execute(
        "UPDATE eval_run SET decision = NULL, decided_at = NULL WHERE id = %s AND decision IS NOT NULL", (run_id,)
    ).rowcount:
        record(db, "gate_decision_cleared", run_id, "needs_deciding", why, employee_id)


def why_cleared(db: Connection, run_ids: list[int]) -> dict[int, str]:
    """For runs without a decision that had one: why it was taken back, so that they need deciding again."""
    rows = db.execute(
        """SELECT DISTINCT ON (r.id) r.id, e.action, e.reason FROM eval_run r JOIN audit_event e ON e.target = 'eval_run:' || r.id
           WHERE r.id = ANY (%s) AND r.decision IS NULL AND e.action IN ('gate_decided', 'gate_decision_cleared')
           ORDER BY r.id, e.id DESC""",
        (run_ids,),
    )
    return {r["id"]: r["reason"] if r["action"] == "gate_decision_cleared" else "the run changed after it" for r in rows}
