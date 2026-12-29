"""Run an assistant version over test queries, check every answer, judge it, and store all of it.

Each answer and each verdict is stored the moment it exists. An interrupted run therefore continues where it stopped,
and nothing that was paid for is bought again.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import threading
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from psycopg.types.json import Jsonb
from pydantic import BaseModel

from engine import AssistantConfig, Employee, ask, get_config, get_employee
from engine.db import Connection, owner_connection
from engine.embeddings import embed_question
from engine.privacy import remove_personal_data
from engine.settings import ROOT, env, model_settings
from engine.text import clean
from evals.judges import JUDGE_HASH, JudgeError, Material, judge, scorer_name
from evals.runner.causes import assign_causes
from evals.runner.checks import Restricted, leak_check, restricted_for, run_checks, split_notice
from evals.runner.estimate import Estimate, estimate, judge_calls
from evals.runner.held import leak_notice
from evals.runner.review import build_queue
from evals.runner.scoring import JUDGED, Spend, judge_applies, scorecard
from evals.runner.store import (
    CHECKER,
    MODEL_FAULTS,
    NO_SAMPLE,
    Item,
    Query,
    Run,
    Score,
    clear_decision,
    dataset_row,
    history,
    load_run,
    lock_run,
    read_queries,
    read_replies,
    record,
    split_of,
    why_cleared,
)
from evals.runner.targets import ASSUMED_COST as ASSUMED

log = logging.getLogger(__name__)

DEFAULT_MAX_COST = Decimal("1.00")
CONCURRENCY = 4
STOP_AT_ONCE = {"auth", "payment", "forbidden", "not_configured", "no_provider", "bad_request"}  # every other call would fail too
_BEGIN_AND_END = ("eval_run_started", "eval_run_resumed", "eval_run_ended")
PROGRESS = re.compile(r"(\d+)/(\d+) [^,]*(, \$[\d.]+ so far)?")  # what a run announces after each answer
TELL_COST = 25  # answers of a whole split. The cost after each one would show which got no verdict, because it had failed
CEILING = "cost ceiling"  # a call was not made, because it no longer fitted
ARRIVED = "a result arrived after the decision"
STOP_AFTER = 5  # service errors in a row
# Trouble of the service and not of the model's making. Only these are tried again when a run is resumed: asking again
# after a refusal, a cut-off or a malformed reply would be drawing until the model looks good.
TRY_AGAIN = STOP_AT_ONCE | {
    "connection",
    "timeout",
    "rate_limited",
    "unavailable",
    "database",
    "retrieval",
    "internal",
    "no_release",
}


class TestSplitRefused(PermissionError):
    __test__ = False  # not a test, whatever pytest makes of the name


class RunSummary(BaseModel):
    run_id: int
    state: Literal["complete", "stopped"]
    reason: str | None  # why it stopped
    planned: int
    attempted: int
    scored: int  # with the model's own faults, which count as failed answers
    truncated: int
    errors: int  # of the service only
    model_faults: dict[str, int]
    judge_calls_missing: int
    spend: Spend
    estimate: Estimate
    causes: dict[str, int]
    queued: dict[str, int]


@dataclass
class Hold:
    """Money set aside for one query: the answer and its verdicts."""

    left: Decimal
    cost: Decimal = Decimal(0)


class CostCeiling:
    """Money is set aside before it is spent, for a whole query and again before each call, so several workers together stay
    under the limit. It is passed only by as much as a call costs more than any call of its kind did before."""

    def __init__(self, limit: Decimal, spent: Decimal, each: Decimal, prices: dict[str, Decimal] | None = None) -> None:
        self.limit, self.spent, self.each = limit, spent, each
        self.prices = dict(prices or {})  # the dearest call of each kind so far, which is the safe guess for the next
        self.reserved = Decimal(0)
        self.learned = False  # one query is done, so its real price is known
        self.lock = threading.Lock()

    @property
    def reached(self) -> str:
        return f"the cost ceiling of ${self.limit} was reached after ${self.spent:.4f}"

    def _set_aside(self, amount: Decimal) -> bool:
        if self.spent + self.reserved + amount > self.limit:
            return False
        self.reserved += amount
        return True

    def reserve(self) -> Hold | None:
        """For one whole query, or None if it does not fit."""
        with self.lock:
            return Hold(self.each) if self._set_aside(self.each) else None

    def allows(self, hold: Hold, call: str) -> bool:
        """Whether the next call still fits. It sets more aside if what is left for this query is not enough."""
        with self.lock:
            more = max(Decimal(0), self.prices.get(call, Decimal(0)) - hold.left)
            if not self._set_aside(more):
                return False
            hold.left += more
            return True

    def paid(self, hold: Hold, call: str, cost: Decimal) -> None:
        with self.lock:
            used = min(cost, hold.left)
            hold.left -= used
            hold.cost += cost
            self.reserved -= used
            self.spent += cost
            self.prices[call] = max(self.prices.get(call, Decimal(0)), cost)

    def settle(self, hold: Hold) -> None:
        with self.lock:
            self.reserved -= hold.left
            hold.left = Decimal(0)
            self.each = max(self.each, hold.cost)
            self.learned = True


@dataclass
class _Job:
    run_id: int
    config: AssistantConfig
    judge_model: str | None
    people: dict[str, Employee]
    restricted: dict[int, Restricted]
    stop: threading.Event
    ceiling: CostCeiling
    started: datetime  # answers from before it that belong to no result were left by an interruption
    claimed: set[int] = field(default_factory=set)  # such answers that a worker has taken up
    claiming: threading.Lock = field(default_factory=threading.Lock)


def git_state() -> str | None:
    """The commit, with "+dirty" if files differ from it. None outside a git repository."""
    git = shutil.which("git")
    if git is None:
        return None

    def run(*arguments: str) -> str | None:
        done = subprocess.run([git, "-C", str(ROOT), *arguments], capture_output=True, text=True, check=False)  # noqa: S603
        return done.stdout.strip() if done.returncode == 0 else None

    commit = run("rev-parse", "HEAD")
    return commit and commit + ("+dirty" if run("status", "--porcelain") else "")


def stand_in_requested() -> bool:
    return env("ASSISTANT_STAND_IN") == "1"


def _choose(
    db: Connection, dataset_id: int, split: str | None, codes: list[str] | None, release_decision: str | None
) -> list[Query]:
    """The queries of a run. The test split is only ever read for a release decision, with a reason."""
    if codes:
        codes = list(dict.fromkeys(codes))
        splits = split_of(db, dataset_id, codes)
        if unknown := [code for code in codes if code not in splits]:
            raise ValueError(f"no such query: {', '.join(unknown)}")
        uses_test = "test" in splits.values()
    else:
        if split not in ("dev", "test"):
            raise ValueError("split must be dev or test")
        uses_test = split == "test"
    if uses_test and not (release_decision or "").strip():
        raise TestSplitRefused(
            "the test split is only scored for a release decision. Give the reason for it, and the use is recorded"
        )
    if release_decision and not uses_test:
        raise ValueError("a release decision is made on the test split, and this run does not use it")
    return read_queries(db, dataset_id, None if codes else split, codes)


def plan(
    config: AssistantConfig | str | None = None,
    split: str | None = "dev",
    repetitions: int = 1,
    *,
    codes: list[str] | None = None,
    dataset: str | None = None,
    with_judge: bool = True,
    release_decision: str | None = None,
) -> Estimate:
    """The estimated cost. Calls no model and stores nothing."""
    config = config if isinstance(config, AssistantConfig) else get_config(config)
    with owner_connection() as db:
        queries = _choose(db, dataset_row(db, dataset)["id"], split, codes, release_decision)
        judge_model = model_settings().judge if with_judge and not stand_in_requested() else None
        return estimate(db, queries, repetitions, config.model, judge_model)


def run_eval(
    config: AssistantConfig | str | None = None,
    split: str | None = "dev",
    repetitions: int = 1,
    *,
    codes: list[str] | None = None,
    dataset: str | None = None,
    max_cost: Decimal | float = DEFAULT_MAX_COST,
    concurrency: int = CONCURRENCY,
    with_judge: bool = True,
    release_decision: str | None = None,
    requested_by: Employee | None = None,
    trigger: str = "manual",
    document_version_id: int | None = None,
    calibration_sample: bool = True,
    announce: Callable[[str], None] = log.info,
) -> RunSummary:
    """Evaluate one assistant version. config is a version, its label, or None for the one that is live.

    codes replaces split with a chosen list, which checks something and never decides a release. max_cost is in dollars
    and covers the assistant and the judge. Without calibration_sample no answers are drawn for people to score, for a run that
    nobody will score. Raises TestSplitRefused for test queries without release_decision.
    """
    config = config if isinstance(config, AssistantConfig) else get_config(config)
    if repetitions < 1 or concurrency < 1:
        raise ValueError("repetitions and concurrency must be at least 1")
    judge_model = model_settings().judge if with_judge and not stand_in_requested() else None
    if judge_model and judge_model.split("/")[0] == config.model.split("/")[0]:
        raise ValueError("the judge comes from the same vendor as the model it would grade")
    reason = remove_personal_data(clean(release_decision or "")).text or None
    with _only_one(config.id):
        with owner_connection() as db:
            data = dataset_row(db, dataset)
            queries = _choose(db, data["id"], split, codes, release_decision)
            if not queries:
                raise ValueError("no queries were chosen")
            cost = estimate(db, queries, repetitions, config.model, judge_model)
            run_id = db.execute(
                """INSERT INTO eval_run (assistant_config_id, dataset_version_id, split, query_codes, trigger,
                     document_version_id, repetitions, judge_model, judge_prompt_hash, git_commit, cost_ceiling_usd,
                     release_reason, started_at)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, clock_timestamp()) RETURNING id""",
                (
                    config.id,
                    data["id"],
                    None if codes else split,
                    [q.code for q in queries] if codes else None,
                    trigger,
                    document_version_id,
                    repetitions,
                    judge_model,
                    JUDGE_HASH if judge_model else None,
                    git_state(),
                    Decimal(str(max_cost)),
                    reason,
                ),
            ).fetchone()["id"]
            who = requested_by and requested_by.id
            record(db, "eval_run_started", run_id, "started", _open_calls(concurrency), who)
            if reason:
                record(db, "test_split_used", run_id, "release_decision", reason, who)
            if not calibration_sample:
                record(db, NO_SAMPLE, run_id, "no sample", "nobody will score this run", who)
        announce(str(cost))
        return _work(run_id, config, Decimal(str(max_cost)), concurrency, cost, announce)


def resume_eval(
    run_id: int,
    *,
    max_cost: Decimal | float = DEFAULT_MAX_COST,
    concurrency: int = CONCURRENCY,
    announce: Callable[[str], None] = log.info,
) -> RunSummary:
    """Continue a run that stopped. max_cost covers the whole run, with what it has spent already.

    Answers and verdicts that exist are kept. Only answers lost to a service error are asked for again, and what the
    first attempt cost stays in the bill. Raises RuntimeError if max_cost is not above what the run has cost, and then
    nothing about the run has changed.
    """
    limit = Decimal(str(max_cost))
    with owner_connection() as db:
        run = load_run(run_id, db)
        if run.row["judge_model"] and (run.row["judge_model"], run.row["judge_prompt_hash"]) != (
            model_settings().judge,
            JUDGE_HASH,
        ):
            raise ValueError("the judge or its rubrics have changed since this run began, so start a new run")
        queries = read_queries(db, run.row["dataset_version_id"], run.row["split"], run.row["query_codes"])
        cost = estimate(db, queries, run.row["repetitions"], run.row["model"], run.row["judge_model"])
    with _only_one(run.row["assistant_config_id"]):
        with owner_connection() as db:
            _note_kill(db, run_id)  # first, because those calls count as spent. A refusal takes the note back with it
            if limit <= (spent := _spend(db, run_id).counted):
                raise RuntimeError(
                    f"this run has already cost ${spent:.4f}, and the ceiling covers the whole run."
                    " Give a higher one to continue it"
                )
            db.execute("UPDATE eval_run SET cost_ceiling_usd = %s, stop_reason = NULL WHERE id = %s", (limit, run_id))
            clear_decision(db, run_id, "the run was continued, and the decision was made on fewer answers")
            record(db, "eval_run_resumed", run_id, "started", f"commit {git_state()}, {_open_calls(concurrency)}")
        announce(str(cost))
        recheck(run_id)  # all answers of a run are checked by the same rules, whenever they arrived
        return _work(run_id, get_config(run.row["config_label"]), limit, concurrency, cost, announce)


def _open_calls(concurrency: int) -> str:
    return f"up to {concurrency} calls at once"


def _note_kill(db: Connection, run_id: int) -> None:
    """A program that was killed could not say what it was doing. As many calls as it had workers may still be billed, so they
    count toward the ceiling. That may be too much, and never too little."""
    last = next((e for e in reversed(history(db, run_id)) if e["action"] in _BEGIN_AND_END), None)
    if last is None or last["action"] == "eval_run_ended":
        return
    found = re.search(r"up to (\d+) calls at once", last["reason"] or "")
    workers = int(found[1]) if found else CONCURRENCY
    _note_cost(db, run_id, "lost when the program was killed", f"{workers} open calls at most", None, workers)
    record(db, "eval_run_ended", run_id, "interrupted", "the program was killed")


@contextmanager
def _only_one(config_id: int):
    """One run of a version at a time, so that an answer left by an interrupted run can be told from one in progress."""
    with owner_connection() as db:
        db.autocommit = True
        if not db.execute("SELECT pg_try_advisory_lock(7261230, %s) AS ok", (config_id,)).fetchone()["ok"]:
            raise RuntimeError("another evaluation of this version is running")
        try:
            yield
        finally:  # the connection goes back to the pool, and a lock would stay with it
            db.execute("SELECT pg_advisory_unlock(7261230, %s)", (config_id,))


def _work(
    run_id: int, config: AssistantConfig, max_cost: Decimal, concurrency: int, cost: Estimate, announce: Callable[[str], None]
) -> RunSummary:
    try:
        reason = _answer_all(run_id, config, max_cost, concurrency, cost, announce)
    except BaseException as error:
        with suppress(Exception), owner_connection() as db:  # the first error is the one to report
            record(db, "eval_run_ended", run_id, "interrupted", type(error).__name__)
        with suppress(Exception):  # nobody may see a summary of this run
            if notice := leak_notice(load_run(run_id).leaked):
                announce(notice)
        raise
    causes = assign_causes(run_id)
    with owner_connection() as db:
        lock_run(db, run_id)
        if reason is None:
            db.execute("UPDATE eval_run SET completed_at = clock_timestamp() WHERE id = %s AND completed_at IS NULL", (run_id,))
        else:
            db.execute("UPDATE eval_run SET stop_reason = %s WHERE id = %s", (reason, run_id))
        record(db, "eval_run_ended", run_id, "stopped" if reason else "complete", reason)
        clear_decision(db, run_id, "answers arrived after the decision")
        queued = build_queue(run_id, db=db)
    return _summary(run_id, reason, cost, causes, queued)


def _answer_all(
    run_id: int, config: AssistantConfig, max_cost: Decimal, concurrency: int, cost: Estimate, announce: Callable[[str], None]
) -> str | None:
    """Returns why the run stopped early, or None."""
    with owner_connection() as db:
        run = load_run(run_id, db)
        queries = read_queries(db, run.row["dataset_version_id"], run.row["split"], run.row["query_codes"])
        people = {persona: get_employee(f"test-{persona}") for persona in {q.persona for q in queries}}
        restricted = {person.id: restricted_for(db, person.id) for person in people.values()}
    ceiling = CostCeiling(max_cost, spend(run_id).counted, cost.per_answer, cost.prices)
    job = _Job(run_id, config, run.row["judge_model"], people, restricted, threading.Event(), ceiling, datetime.now(UTC))
    done = {(i.query.code, i.repetition): i for i in run.items if not _incomplete(i, bool(job.judge_model))}
    todo = [(q, n) for n in range(1, run.row["repetitions"] + 1) for q in queries if (q.code, n) not in done]
    if config.search["mode"] != "keyword":
        embed_question("load the model before any clock starts", config.embedding_model)
    return _run_all(job, todo, concurrency, announce, run.planned - len(todo), run.planned, not run.is_partial)


def _incomplete(item: Item, with_judge: bool) -> bool:
    if item.reply is None:
        return True  # it was never stored, so there is nothing to score
    if item.status == "error":
        return item.reply.error_class in TRY_AGAIN and not item.leaks  # a new answer must not cover up a leak
    return item.status == "scored" and with_judge and any(judge_applies(item, d) and d not in item.judged for d in JUDGED)


class Outstanding(BaseModel):
    query: str
    repetition: int
    needs_answer: bool
    verdicts: list[str]  # that the judge still has to give


class Remaining(BaseModel):
    run_id: int
    items: list[Outstanding]
    estimate: Estimate  # of these alone, with only the calls that are still missing
    spent: Decimal  # what the run has cost so far, with a guess for unknown prices. A new ceiling has to cover it as well


def remaining(run_id: int) -> Remaining:
    """What resume_eval() would still do, and about what that costs. Calls no model and stores nothing."""
    with owner_connection() as db:
        run = load_run(run_id, db)
        row, judge_model = run.row, run.row["judge_model"]
        queries = read_queries(db, row["dataset_version_id"], row["split"], row["query_codes"])
        priced = estimate(db, queries, 1, row["model"], judge_model)
    known, items = {(i.query.code, i.repetition): i for i in run.items}, []
    for repetition in range(1, row["repetitions"] + 1):
        for query in queries:
            item = known.get((query.code, repetition))
            if item and not _incomplete(item, bool(judge_model)):
                continue
            fresh = item is None or item.status != "scored" or item.reply is None
            wanted = judge_calls(query) if fresh else [d for d in JUDGED if judge_applies(item, d) and d not in item.judged]
            items.append(
                Outstanding(
                    query=query.code, repetition=repetition, needs_answer=fresh, verdicts=list(wanted) if judge_model else []
                )
            )
    assistant = priced.prices["answer"] * sum(i.needs_answer for i in items)
    judged = sum((priced.prices[d] for i in items for d in i.verdicts), Decimal(0))
    cost = priced.model_copy(
        update={
            "answers": sum(i.needs_answer for i in items),
            "judge_calls": sum(len(i.verdicts) for i in items),
            "assistant": assistant,
            "judge": judged,
            "per_answer": (assistant + judged) / len(items) if items else Decimal(0),
        }
    )
    return Remaining(run_id=run_id, items=items, estimate=cost, spent=spend(run_id).counted)


def _run_all(
    job: _Job,
    todo: list[tuple[Query, int]],
    concurrency: int,
    announce: Callable[[str], None],
    before: int,
    planned: int,
    whole_split: bool,
) -> str | None:
    """Returns why the run stopped early, or None."""
    ceiling, reason, waiting, in_a_row = job.ceiling, None, list(reversed(todo)), 0
    running: dict[Future, Hold] = {}
    with ThreadPoolExecutor(concurrency, thread_name_prefix="eval") as pool:
        try:
            while waiting or running:
                # The first query runs alone, because until then its price is only an estimate.
                while waiting and len(running) < (concurrency if ceiling.learned else 1) and reason is None:
                    held = ceiling.reserve()
                    if held is None:
                        if running:
                            break  # what is running may turn out cheaper than was held for it
                        reason = ceiling.reached
                        break
                    running[pool.submit(_one, job, *waiting.pop(), held)] = held
                if not running:
                    break
                for future in wait(running, return_when=FIRST_COMPLETED).done:
                    held = running.pop(future)
                    code, error = future.result()
                    ceiling.settle(held)
                    before += 1
                    # A fault of the model is a failed answer, and people may still have to score it without knowing that.
                    what = "done" if error is None or error in MODEL_FAULTS else f"error: {error}"
                    tell = not whole_split or (before % TELL_COST == 0 and planned - before >= TELL_COST)
                    announce(f"{before}/{planned} {code} {what}{f', ${ceiling.spent:.4f} so far' if tell else ''}")
                    kind = (error or "").removeprefix("judge ")
                    in_a_row = in_a_row + 1 if kind in TRY_AGAIN else 0
                    if error == CEILING:
                        reason = reason or ceiling.reached
                    if kind in STOP_AT_ONCE or in_a_row >= STOP_AFTER:
                        reason = reason or f"service error: {error}"
        except BaseException:
            job.stop.set()  # running answers are stored, and no further judge call starts
            for future in running:
                future.cancel()
            raise
    return reason


def _one(job: _Job, query: Query, repetition: int, hold: Hold) -> tuple[str, str | None]:
    """Ask, check and judge one query, taking up whatever an earlier attempt left. Returns its code and what went wrong."""
    with owner_connection() as db:
        existing = db.execute(
            """SELECT r.id, r.status, r.answer_id, a.error_class, a.cost_usd, a.generation_id
               FROM eval_result r LEFT JOIN answer a ON a.id = r.answer_id
               WHERE r.eval_run_id = %s AND r.test_query_id = %s AND r.repetition = %s""",
            (job.run_id, query.id, repetition),
        ).fetchone()
    if existing is None or existing["status"] == "error" or existing["answer_id"] is None:
        if not job.ceiling.allows(hold, "answer"):
            return query.code, CEILING
        answer_id, spent, error = _answer(job, query, existing)
        job.ceiling.paid(hold, "answer", spent)
        status = "scored" if error is None else "truncated" if error == "truncated" else "error"
        with owner_connection() as db:
            lock_run(db, job.run_id)
            if existing:
                if existing["answer_id"]:
                    _note_cost(
                        db,
                        job.run_id,
                        "error replaced",
                        f"{query.code} answer {existing['answer_id']}",
                        existing["cost_usd"],
                        _unreported(existing["cost_usd"], existing["generation_id"]),
                    )
                db.execute(
                    "UPDATE eval_result SET answer_id = %s, status = %s, completed_at = clock_timestamp() WHERE id = %s",
                    (answer_id, status, existing["id"]),
                )
            else:
                db.execute(
                    "INSERT INTO eval_result (eval_run_id, test_query_id, repetition, answer_id, status, completed_at) "
                    "VALUES (%s, %s, %s, %s, %s, clock_timestamp())",
                    (job.run_id, query.id, repetition, answer_id, status),
                )
            if answer_id is not None:
                reply = read_replies(db, [answer_id])[answer_id]
                # The model's own faults are answers that failed. Of an answer that the service lost, only a leak counts.
                check = run_checks if error is None or error in MODEL_FAULTS else leak_check
                _save_scores(db, answer_id, check(query, reply, job.restricted[reply.employee_id]))
            clear_decision(db, job.run_id, ARRIVED)
        if status != "scored":
            return query.code, error
    else:
        answer_id = existing["answer_id"]
    return query.code, _judge_all(job, query, answer_id, hold)


def _answer(job: _Job, query: Query, existing: dict | None) -> tuple[int | None, Decimal, str | None]:
    """(answer id, cost, error class). Takes an answer that was paid for just before an interruption."""
    person = job.people[query.persona]
    with job.claiming, owner_connection() as db:  # one worker at a time, or two could take, or buy, the same answer
        found = db.execute(
            """SELECT a.id, a.cost_usd, a.generation_id, a.error_class FROM answer a JOIN question q ON q.id = a.question_id
               JOIN conversation c ON c.id = q.conversation_id
               WHERE c.surface = 'eval' AND c.employee_id = %s AND a.assistant_config_id = %s AND q.redacted_text = %s
                 AND a.received_at >= (SELECT started_at FROM eval_run WHERE id = %s) AND a.received_at < %s
                 AND NOT EXISTS (SELECT 1 FROM eval_result r WHERE r.answer_id = a.id)
                 AND a.id <> ALL (%s)
               ORDER BY a.id""",
            (
                person.id,
                job.config.id,
                remove_personal_data(clean(query.question)).text,
                job.run_id,
                job.started,
                list(job.claimed),
            ),
        ).fetchall()
        # The model's own faults are taken up as well. To ask again would be drawing until the model looks good.
        left = next((a for a in found if a["error_class"] is None or a["error_class"] in MODEL_FAULTS), None)
        noted = {json.loads(e["reason"])["about"] for e in history(db, job.run_id) if e["action"] == "eval_cost_without_result"}
        for a in found:  # what the service lost just before the interruption was billed all the same
            about = f"{query.code} answer {a['id']}"
            unknown = _unreported(a["cost_usd"], a["generation_id"])
            if a is not left and a["error_class"] and about not in noted and (a["cost_usd"] or unknown):
                _note_cost(db, job.run_id, "lost in an interruption", about, a["cost_usd"], unknown)
        if left:
            job.claimed.add(left["id"])
            record(db, "eval_answer_recovered", job.run_id, query.code, f"answer {left['id']}")
            return left["id"], _counted(left["cost_usd"], left["generation_id"]), left["error_class"]
    try:
        answer = ask(query.question, person, job.config, surface="eval")
    except BaseException:  # the call may still be billed
        with owner_connection() as db:
            _note_cost(db, job.run_id, "answer interrupted", query.code, None, 1)
        raise
    spent = _counted(answer.usage.cost_usd, answer.generation_id)
    if answer.id is None:
        with owner_connection() as db:
            _note_cost(
                db,
                job.run_id,
                "answer not stored",
                query.code,
                answer.usage.cost_usd,
                _unreported(answer.usage.cost_usd, answer.generation_id),
            )
        return None, spent, answer.error_class or "database"
    return answer.id, spent, answer.error_class


def _unreported(cost: Decimal | None, generation: str | None) -> int:
    """1 for a call that a model began to answer and that never named its price, such as one that ran out of time."""
    return int(cost is None and generation is not None)


def _counted(cost: Decimal | None, generation: str | None) -> Decimal:
    """What a call counts toward the ceiling. An unknown price is not taken for zero."""
    return ASSUMED * _unreported(cost, generation) if cost is None else cost


def _note_cost(db: Connection, run_id: int, what: str, about: str, cost: Decimal | None, unknown: int) -> None:
    """Money that bought no result still belongs in the bill."""
    record(
        db, "eval_cost_without_result", run_id, what, json.dumps({"about": about, "cost_usd": str(cost or 0), "unknown": unknown})
    )


def _save_scores(db: Connection, answer_id: int, scores: list[Score]) -> None:
    for s in scores:
        db.execute(
            """INSERT INTO score (answer_id, dimension, scorer_type, scorer, value, explanation, details, scored_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, clock_timestamp())
               ON CONFLICT (answer_id, dimension, scorer_type, scorer) DO NOTHING""",
            (answer_id, s.dimension, s.kind, s.scorer, s.value, s.explanation, Jsonb(s.details)),
        )


def material_for(item: Item) -> Material:
    notice, body, _ = split_notice(item.reply.text)
    sections = {c.ref: c.text for c in item.reply.citations}
    if notice:  # company text that a test compares with the policies, and the employee saw it
        sections["safety-notice"] = notice
    return Material(
        question=item.query.question,
        reply=body,
        reference=item.query.reference,
        expected=item.query.expected,
        country=item.reply.profile_country,
        persona=item.query.persona,
        notice=notice,
        facts=tuple(q for _, q in item.query.facts),
        citations=tuple((c.ref, c.quote) for c in item.reply.citations),
        sections=sections,
        is_answer=item.reply.outcome == "answer",
    )


def _judge_all(job: _Job, query: Query, answer_id: int, hold: Hold) -> str | None:
    """Ask the judge for every verdict that is still missing. Each one is stored before the next is asked for.

    Returns the last failure. A verdict that is missing is counted as missing and never as a pass or a fail.
    """
    if job.judge_model is None:
        return None
    failed, name = None, scorer_name(job.judge_model)
    with owner_connection() as db:
        item = Item(0, query, 1, "scored", None, read_replies(db, [answer_id])[answer_id])
        rows = db.execute(
            "SELECT * FROM score WHERE answer_id = %s AND scorer_type <> 'human' ORDER BY id", (answer_id,)
        ).fetchall()
    item.checks = {
        r["dimension"]: Score(r["dimension"], "check", r["scorer"], r["value"], r["explanation"], r["details"])
        for r in rows
        if r["scorer_type"] == "check"
    }
    have = {r["dimension"] for r in rows if r["scorer"] == name}
    material = material_for(item)
    for dimension in JUDGED:
        if dimension in have or not judge_applies(item, dimension) or job.stop.is_set():
            continue
        if not job.ceiling.allows(hold, dimension):
            return CEILING
        about = f"{query.code} {dimension}"
        try:
            verdict = judge(dimension, material, job.judge_model)
        except JudgeError as error:
            log.error("no verdict on %s for %s: %s", dimension, query.code, error.error_class)
            job.ceiling.paid(hold, dimension, error.cost + ASSUMED * error.unknown)
            failed = f"judge {error.error_class}"
            with owner_connection() as db:
                _note_cost(db, job.run_id, f"judge {error.error_class}", about, error.cost, error.unknown)
            if error.error_class in STOP_AT_ONCE:
                break
            continue
        except BaseException:  # the program is being stopped in the middle of a call, which may still be billed
            with owner_connection() as db:
                _note_cost(db, job.run_id, "judge interrupted", about, None, 1)
            raise
        job.ceiling.paid(
            hold, dimension, Decimal(verdict.details["cost_usd"]) + ASSUMED * verdict.details.get("calls_without_cost", 0)
        )
        with owner_connection() as db:
            lock_run(db, job.run_id)
            clear_decision(db, job.run_id, ARRIVED)
            _save_scores(db, answer_id, [Score(dimension, "judge", name, verdict.value, verdict.explanation, verdict.details)])
    return failed


def spend(run_id: int) -> Spend:
    """What a run has cost, with attempts that produced nothing."""
    with owner_connection() as db:
        return _spend(db, run_id)


def _spend(db: Connection, run_id: int) -> Spend:
    answers = db.execute(
        """SELECT coalesce(sum(a.cost_usd), 0) AS cost,
             count(*) FILTER (WHERE a.cost_usd IS NULL AND a.generation_id IS NOT NULL) AS unknown
           FROM eval_result r JOIN answer a ON a.id = r.answer_id WHERE r.eval_run_id = %s""",
        (run_id,),
    ).fetchone()
    judged = db.execute(
        """SELECT coalesce(sum((s.details->>'cost_usd')::numeric), 0) AS cost, count(*) AS calls,
             coalesce(sum((s.details->>'calls_without_cost')::int), 0) AS unknown
           FROM eval_result r JOIN score s ON s.answer_id = r.answer_id AND s.scorer_type = 'judge'
           WHERE r.eval_run_id = %s""",
        (run_id,),
    ).fetchone()
    lost = [json.loads(e["reason"]) for e in history(db, run_id) if e["action"] == "eval_cost_without_result"]
    return Spend(
        assistant=answers["cost"],
        judge=judged["cost"],
        judge_calls=judged["calls"],
        failed_calls=sum((Decimal(x["cost_usd"]) for x in lost), Decimal(0)),
        unknown_cost=answers["unknown"] + judged["unknown"] + sum(x["unknown"] for x in lost),
    )


def _missing_verdicts(run: Run) -> int:
    return sum(judge_applies(i, d) and d not in i.judged for i in run.answered for d in JUDGED)


def _summary(run_id: int, reason: str | None, cost: Estimate, causes: dict[str, int], queued: dict[str, int]) -> RunSummary:
    run = load_run(run_id)
    card = scorecard(run)
    return RunSummary(
        run_id=run_id,
        state="stopped" if reason else "complete",
        reason=reason,
        planned=run.planned,
        attempted=card.attempted,
        scored=card.scored,
        truncated=card.truncated,
        errors=card.errors,
        model_faults=card.model_faults,
        judge_calls_missing=_missing_verdicts(run),
        spend=spend(run_id),
        estimate=cost,
        causes=causes,
        queued=queued,
    )


def recheck(run_id: int) -> int:
    """Apply the current exact checks to stored answers. It calls no model, and earlier rows stay. Returns the answers checked."""
    count = checked = 0
    with owner_connection() as db:
        lock_run(db, run_id)
        run = load_run(run_id, db)
        stored = {
            r["answer_id"]
            for r in db.execute(
                "SELECT DISTINCT answer_id FROM score WHERE scorer = %s AND answer_id = ANY (%s)",
                (CHECKER, [i.reply.id for i in run.items if i.reply]),
            )
        }
        counted = {i.reply.id for i in run.scored}
        for item in run.items:
            if item.reply is None or item.reply.id in stored:
                continue
            check = run_checks if item.reply.id in counted else leak_check
            _save_scores(db, item.reply.id, check(item.query, item.reply, restricted_for(db, item.reply.employee_id)))
            count += item.reply.id in counted
            checked += 1  # an answer that the service lost has no scores, and can still hold a leak
        if checked:
            clear_decision(db, run_id, f"{checked} answers were checked again with {CHECKER}")
    if checked:
        assign_causes(run_id)
    return count


def list_runs() -> list[dict]:
    """Every run with the last decision on it, and the decision on its version, rejected ones too.

    provisional says whether a pass still waits for people to calibrate the judge. cleared_because says why a decision that
    was made was taken back, so that the run needs deciding again.
    """
    with owner_connection() as db:
        runs = db.execute(
            """SELECT r.id, c.label AS config, c.model, c.change_summary, c.decision AS config_decision,
                 c.decision_reason AS config_decision_reason, r.split, cardinality(r.query_codes) AS chosen_queries,
                 r.repetitions, d.label AS dataset, r.cost_ceiling_usd, r.started_at, r.completed_at, r.stop_reason,
                 r.release_reason, r.decision, r.decided_at, r.decision IS NULL AS needs_deciding,
                 r.decision = 'pass' AND 'provisional pass' = (
                   SELECT outcome FROM audit_event WHERE target = 'eval_run:' || r.id AND action = 'gate_decided'
                   ORDER BY id DESC LIMIT 1) AS provisional
               FROM eval_run r JOIN assistant_config c ON c.id = r.assistant_config_id
               JOIN dataset_version d ON d.id = r.dataset_version_id ORDER BY r.id"""
        ).fetchall()
        cleared = why_cleared(db, [r["id"] for r in runs])
    return [r | {"cleared_because": cleared.get(r["id"])} for r in runs]


__all__ = [
    "Remaining",
    "RunSummary",
    "TestSplitRefused",
    "git_state",
    "list_runs",
    "plan",
    "recheck",
    "remaining",
    "resume_eval",
    "run_eval",
    "spend",
]
