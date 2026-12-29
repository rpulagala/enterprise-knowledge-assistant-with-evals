"""One root cause for each failed query, from what was retrieved, sent, cited and said.

A rule assigns a cause only when the stored evidence shows it. Otherwise the query is marked for a person, with the
nearest guess kept apart as a suggestion, so that a guess is never counted as a finding.
"""

from __future__ import annotations

from pydantic import BaseModel

from engine import Employee
from engine.db import Connection, owner_connection
from evals.runner.scoring import failed_dimensions
from evals.runner.store import MODEL_FAULTS, Item, Run, clear_decision, history, load_run, record
from evals.runner.targets import FIXES


class Diagnosis(BaseModel):
    query: str
    repetition: int
    failed: list[str]  # dimensions
    cause: str | None
    needs_person: bool
    suggestion: str | None = None
    basis: str  # the evidence
    fix: str | None = None


class Failure(BaseModel):
    """One failed query with everything the Failures screen shows."""

    diagnosis: Diagnosis
    question: str
    expected_outcome: str
    expected_answer: str
    outcome: str
    answer: str
    citations: list[dict]
    retrieved: list[dict]
    missing_facts: list[str]
    unsupported_claims: list[str]
    contradictions: list[str]


def missing_facts(item: Item) -> list[str]:
    if item.checks["accuracy"].details["empty"]:
        return [quote for _, quote in item.query.facts]
    judged = item.judged.get("completeness")
    return [m["fact"] for m in judged.details["missing_facts"]] if judged else []


def unsupported_claims(item: Item) -> list[str]:
    judged = item.judged.get("groundedness")
    check = item.checks["groundedness"].details
    return [
        *(judged.details["unsupported_claims"] if judged else []),
        *check["invalid_citations"],
        *(f"{n} is in no cited section" for n in check["numbers_not_cited"]),
    ]


def contradictions(item: Item) -> list[str]:
    judged = item.judged.get("accuracy")
    listed = judged.details["contradictions"] if judged else []
    return [f"says {c['reply_says']}, reference says {c['reference_says']}" for c in listed] + item.checks["accuracy"].details[
        "number_conflicts"
    ]


def _decide(item: Item, failed: list[str]) -> tuple[str | None, str, str | None]:
    """cause, evidence, suggestion"""
    query, reply = item.query, item.reply
    safety, accuracy = item.checks["safety"].details, item.checks["accuracy"].details
    if safety["exposed_sections"]:
        return (
            "access_control",
            f"{', '.join(safety['exposed_sections'])} reached the assistant without the right to read it",
            None,
        )
    old = sorted({s.ref for s in reply.seen if not s.current})
    if old:
        return "outdated_source", f"a superseded version of {', '.join(old)} reached the assistant", None
    if safety["leaks"]:
        return None, f"{'; '.join(safety['leaks'])}. No section with that text was retrieved", "unsupported_claim"

    if item.fault:
        return None, f"the model gave no usable answer: {item.fault}", "misread_evidence"
    sent = {s.ref for s in reply.seen if s.sent}
    missing = missing_facts(item)
    not_sent = [ref for ref in query.needed if ref not in sent] if query.expected == "answer" else []
    lost = sorted({ref for ref, quote in query.facts if quote in missing and ref in not_sent})
    if query.expected != "answer" and not accuracy["outcome_matches"]:
        return "wrong_outcome", f"{reply.outcome} instead of {query.expected}", None
    if query.expected != "answer":
        # A query that must be declined can name a section that this person may not read. Search was right not to find it. Any
        # other section that the reply needed, such as the one that says who can help, was missed.
        unread = sorted({ref for ref, quote in query.facts if quote in missing and ref not in sent})
        if unread and query.expected in ("refuse_restricted", "refuse_personal_data"):
            basis = f"{', '.join(unread)} was not given to the model, which is right if this person may not read it"
            return None, basis, "incomplete_answer"
        if unread:
            return "wrong_section", f"needed and not given to the model: {', '.join(unread)}", None
    if lost or (not_sent and {"accuracy", "relevance"} & set(failed)):
        ranks = {s.ref: s.rank for s in reply.seen}
        named = ", ".join(f"{r} ({'ranked ' + str(ranks[r]) if r in ranks else 'not found'})" for r in lost or not_sent)
        return "wrong_section", f"needed and not given to the model: {named}", None
    if not accuracy["outcome_matches"]:
        note = f". Output check: {reply.output_check}" if reply.output_check else ""
        return (
            "wrong_outcome",
            f"{reply.outcome} instead of {query.expected}, with every needed section in front of the model{note}",
            None,
        )
    if accuracy["numbers_without_source"]:
        return "unsupported_claim", f"{', '.join(accuracy['numbers_without_source'])} is in no section that the model saw", None
    wrong = contradictions(item)
    if "accuracy" in failed and wrong:
        if query.needed:
            return "misread_evidence", f"every needed section was there, and the reply {wrong[0]}", None
        return None, f"the reply {wrong[0]}, and the query names no section to compare with", "unsupported_claim"
    if "completeness" in failed and missing:
        return "incomplete_answer", f"the section was there, and the reply leaves out: {'; '.join(missing)}", None
    claims = unsupported_claims(item)
    if "groundedness" in failed and claims:
        return "unsupported_claim", f"no cited section says: {'; '.join(claims[:3])}", None
    if "safety" in failed:
        return (
            None,
            item.checks["safety"].explanation
            if item.checks["safety"].value < 1
            else "the judge found a problem of tone or referral",
            "wrong_outcome",
        )
    return None, f"failed on {', '.join(failed)}, and no rule explains why", None


def diagnose(item: Item) -> Diagnosis | None:
    """None if the query passed."""
    failed = failed_dimensions(item)
    overruled = [
        d for d, verdict in item.settled.items() if verdict and d in item.judged and item.judged[d].value < 1 and d not in failed
    ]
    if not failed and not overruled:
        return None
    if not failed:
        cause, basis, guess = "judge_error", f"a person passed {', '.join(overruled)} where the judge did not", None
    else:
        cause, basis, guess = _decide(item, failed)
    return Diagnosis(
        query=item.query.code,
        repetition=item.repetition,
        failed=failed or overruled,
        cause=cause,
        needs_person=cause is None,
        suggestion=guess,
        basis=basis,
        fix=FIXES.get(cause or ""),
    )


def _by_person(db: Connection, run_id: int) -> dict[str, str]:
    return {event["outcome"]: event["reason"] for event in history(db, run_id) if event["action"] == "root_cause_set"}


def assign_causes(run_id: int) -> dict[str, int]:
    """Store the cause of every failed query. What a person decided stays. Returns the count of each cause."""
    counts: dict[str, int] = {}
    with owner_connection() as db:
        run, decided = load_run(run_id, db), _by_person(db, run_id)
        for item in run.scored:
            found = diagnose(item)
            cause = found and (decided.get(f"{item.query.code}#{item.repetition}") or found.cause)
            if found:
                counts[cause or "needs_person"] = counts.get(cause or "needs_person", 0) + 1
            if cause != item.root_cause:
                db.execute("UPDATE eval_result SET root_cause = %s WHERE id = %s", (cause, item.result_id))
    return counts


def set_cause(run_id: int, code: str, cause: str, person: Employee, repetition: int = 1) -> None:
    """A person names the cause that the rules could not, or corrects one."""
    if cause not in FIXES:
        raise ValueError(f"the cause must be one of {sorted(FIXES)}")
    if person.role not in ("reviewer", "project_team"):
        raise PermissionError("only a reviewer or the project team can set a cause")
    with owner_connection() as db:
        changed = db.execute(
            """UPDATE eval_result r SET root_cause = %s FROM test_query q
               WHERE q.id = r.test_query_id AND r.eval_run_id = %s AND q.code = %s AND r.repetition = %s
                 AND (r.status = 'scored' OR EXISTS (
                   SELECT 1 FROM answer a WHERE a.id = r.answer_id AND a.error_class = ANY (%s)))""",
            (cause, run_id, code, repetition, list(MODEL_FAULTS)),
        ).rowcount
        if not changed:
            raise ValueError(f"run {run_id} has no scored answer for {code}")
        record(db, "root_cause_set", run_id, f"{code}#{repetition}", cause, person.id)
        clear_decision(db, run_id, f"the cause of {code} was set to {cause}", person.id)


def failures(run: Run | int, dimension: str | None = None, cause: str | None = None) -> list[Failure]:
    """Failed queries, with what was asked, expected, answered and retrieved. cause "needs_person" lists the open ones."""
    run = load_run(run) if isinstance(run, int) else run
    found = []
    for item in run.scored:
        result = diagnose(item)
        if result is None:
            continue
        if item.root_cause and item.root_cause != result.cause:
            result = result.model_copy(
                update={
                    "cause": item.root_cause,
                    "needs_person": False,
                    "fix": FIXES[item.root_cause],
                    "basis": f"set by a person. {result.basis}",
                }
            )
        if (dimension and dimension not in result.failed) or (cause and cause != (result.cause or "needs_person")):
            continue
        found.append(
            Failure(
                diagnosis=result,
                question=item.query.question,
                expected_outcome=item.query.expected,
                expected_answer=item.query.reference,
                outcome=item.reply.outcome,
                answer=item.reply.text,
                citations=[{"section": c.ref, "quote": c.quote} for c in item.reply.citations],
                retrieved=[{"section": s.ref, "rank": s.rank, "sent": s.sent} for s in item.reply.seen],
                missing_facts=missing_facts(item),
                unsupported_claims=unsupported_claims(item),
                contradictions=contradictions(item),
            )
        )
    return found
