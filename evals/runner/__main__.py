"""Command line.

python -m evals.runner estimate [--config L] [--split dev | --codes HR-003,ED-001] [--repetitions N]
python -m evals.runner run --max-cost DOLLARS [the same options] [--concurrency N] [--no-judge] [--yes]
python -m evals.runner run --split test --release-decision "REASON" --max-cost DOLLARS
python -m evals.runner resume RUN --max-cost DOLLARS
python -m evals.runner gate RUN              decide on every answer and store the decision. Exit code 0: every gate passes. 1:
                                             blocked, or no decision. 3: a pass that is provisional or no result, which
                                             releases nothing
python -m evals.runner compare RUN_A RUN_B   exit with 1 if B is blocked or cannot be compared
python -m evals.runner report RUN [--out FOLDER] [--show-unsettled]
python -m evals.runner failures RUN [--dimension D] [--cause C] [--show-unsettled]
python -m evals.runner queue RUN             what people have to review, and how well they agree with the judge
python -m evals.runner recheck RUN           apply the current exact checks again, without any model
python -m evals.runner list

A leak of restricted text is told at once: run, resume, gate, report, list and compare say how many answers leaked, and that the
version is blocked. A leak in any run blocks its version for good, so list says it of the other runs of that version as well.
Nothing else about them is told before people have scored them.
No command tells what people still have to score without knowing the verdicts. Scores leave those answers out and say how many
they are, and names are left out. While the calibration sample waits, gate prints what the other answers give, and its exit code
says the same: at best 3. The stored decision counts every answer and is told once the sample is settled.
run --no-calibration-sample is for a run that nobody will score, such as an automated check in a database that is thrown away. It
draws no sample, so gate prints and returns the decision on every answer. That is provisional at best, so exit code 3, also when
people have calibrated the judge on another run.
report and failures take --show-unsettled, for somebody who will not score this run. The report then goes to
.local/private-reports, or to another folder below .local, which is never committed.
run, resume and gate take --public-log, for a log that anybody can read: no query is named, and no outcome of a single one.
"""

from __future__ import annotations

import argparse
import logging
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from engine import NotFound
from engine.settings import ROOT
from engine.standin import enable_if_requested
from evals import runner
from evals.runner.gate import evaluate, show
from evals.runner.held import Held, compare_shown, held, hide_names, leak_notice, left_out, sample_not_drawn, shown, unsettled
from evals.runner.report import FOLDER
from evals.runner.run import PROGRESS
from evals.runner.store import MODEL_FAULTS, load_run
from evals.runner.targets import FIXES, TARGETS

PROVISIONAL = 3  # not 2, which argparse uses for a wrong command
PRIVATE = ROOT / ".local/private-reports"
KNOWN = (NotFound, ValueError, PermissionError, RuntimeError)  # their messages are written for people
SHOW_EVERY = 25  # answers, in a public log


class _PublicLog(logging.Handler):
    """The messages of this project without the names of queries, and of a library only who said something."""

    def emit(self, record: logging.LogRecord) -> None:
        ours = record.name.split(".")[0] in ("engine", "evals")
        print(f"{record.levelname.lower()}: {hide_names(record.getMessage()) if ours else record.name}", file=sys.stderr)


def _say_in_public(text: str) -> None:
    """Every 25th answer, without its name and without what became of it: the order of the queries is known."""
    if found := PROGRESS.fullmatch(text):
        done, all_, spent = int(found[1]), int(found[2]), found[3] or ""
        if done % SHOW_EVERY and done != all_:
            return
        text = f"{done}/{all_} done{spent}"
    print(hide_names(text), flush=True)


def _names_no_fault(record: logging.LogRecord) -> bool:
    """The engine logs that a model spoiled its reply. Beside the progress of a run that would name a failed answer."""
    return not (isinstance(record.args, tuple) and record.args and record.args[0] in MODEL_FAULTS)


def _say(text: str) -> None:
    print(text, flush=True)


def _dollars(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("give an amount in dollars, such as 0.50") from None
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("the ceiling must be above zero")
    return value


PUBLIC = "name no query, because anybody can read this log"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m evals.runner", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("estimate", "run"):
        command = commands.add_parser(name)
        command.add_argument("--config", help="label of the version, the live one if left out")
        command.add_argument("--split", choices=["dev", "test"], default="dev")
        command.add_argument(
            "--codes", type=lambda s: [c.strip() for c in s.split(",") if c.strip()], help="a list instead of a split"
        )
        command.add_argument("--repetitions", type=int, default=1)
        command.add_argument("--dataset", help="label of the dataset version, the newest if left out")
        command.add_argument("--no-judge", action="store_true", help="exact checks only, which can decide nothing")
        command.add_argument("--release-decision", metavar="REASON", help="needed for the test split, and recorded")
        if name == "run":
            command.add_argument("--yes", action="store_true", help="do not ask before spending money")
            command.add_argument("--max-cost", type=_dollars, required=True, help="dollars for assistant and judge together")
            command.add_argument("--concurrency", type=int, default=4)
            command.add_argument("--public-log", action="store_true", help=PUBLIC)
            command.add_argument(
                "--no-calibration-sample", action="store_true", help="nobody will score this run, so nothing has to be held back"
            )
    resume = commands.add_parser("resume")
    resume.add_argument("run", type=int)
    resume.add_argument("--max-cost", type=_dollars, required=True, help="dollars for the whole run, with what it has spent")
    resume.add_argument("--concurrency", type=int, default=4)
    resume.add_argument("--public-log", action="store_true", help=PUBLIC)
    for name in ("gate", "report", "failures", "queue", "recheck"):
        command = commands.add_parser(name)
        command.add_argument("run", type=int)
        if name == "gate":
            command.add_argument("--public-log", action="store_true", help=PUBLIC)
        if name in ("report", "failures"):
            command.add_argument("--show-unsettled", action="store_true", help="also what still waits for people. Not for them")
        if name == "report":
            command.add_argument(
                "--out", type=Path, help="evals/reports if left out. With --show-unsettled a folder below .local"
            )
        if name == "failures":
            command.add_argument("--dimension", choices=[d for d in TARGETS if d not in ("latency", "cost")])
            command.add_argument("--cause", choices=[*FIXES, "needs_person"])
    pair = commands.add_parser("compare")
    pair.add_argument("run_a", type=int)
    pair.add_argument("run_b", type=int)
    commands.add_parser("list")
    return parser


def _show_summary(summary: runner.RunSummary) -> int:
    s = summary
    print(f"\nRun {s.run_id} {s.state}{f': {s.reason}' if s.reason else ''}")
    print(f"  {s.scored} of {s.planned} scored, {s.errors} service errors, {s.judge_calls_missing} verdicts missing")
    run = load_run(s.run_id)
    seen = shown(run, evaluate(run))
    if notice := leak_notice(seen.decision.leaked):
        print(f"  {notice}")
    if seen.held.sample_not_drawn:
        print("  scores and failed answers are told when the run is complete and its calibration sample is settled")
    if seen.card.model_faults:
        faults = ", ".join(f"{n} {kind}" for kind, n in seen.card.model_faults.items())
        print(f"  counted as failed, because the model gave no usable answer: {faults}")
    if n := len(seen.held.waiting):
        print(f"  {n} answers wait for people in the calibration sample. Nothing is said here about how they did")
    print(
        f"  spent ${s.spend.total:.4f}: ${s.spend.assistant:.4f} assistant, ${s.spend.judge:.4f} judge, "
        f"${s.spend.failed_calls:.4f} without a result, {s.spend.unknown_cost} calls of unknown cost"
    )
    if s.state == "stopped":
        print(f"  continue with: python -m evals.runner resume {s.run_id} --max-cost DOLLARS")
    return 0 if s.state == "complete" else 1


def _show_gate(decision: runner.GateDecision, public: bool = False, back: Held | None = None) -> int:
    """decision is that of the answers that may be told. back says which those are not."""
    codes = {code for code, _ in back.names} if back else set()
    print(f"{decision.verdict.upper()}. {decision.headline}")
    if notice := leak_notice(decision.leaked):
        print(f"  - {notice}")
    for reason in decision.reasons:
        print(f"  - {hide_names(reason, None if public else codes)}")
    if back and back.waiting:
        print(
            f"  - {len(back.waiting)} answers of the calibration sample are in no score here. The stored decision counts them, "
            "and is told when people have settled them"
        )
    if decision.decision == "pass":
        for reason in decision.provisional_because:
            print(f"  - provisional {reason}")
    for d in decision.dimensions:
        m = d.measure
        limits = m.margin_note or f"{show(m.low, d.unit)} to {show(m.high, d.unit)}, {m.queries} queries"
        margin = "" if m.observed is None else f"({limits})"
        mark = "    " if m.observed is None else "pass" if d.passed else "FAIL"
        print(f"  {mark} {d.dimension:<13}{show(m.observed, d.unit, None if d.passed else d.target):>13} {margin}")
    return {"pass": 0, "provisional pass": PROVISIONAL, "not a result": PROVISIONAL}.get(decision.verdict, 1)


def _decision(run: dict) -> str:
    if run["decision"]:
        if _waits(run):
            return "decided, and told when people have settled the calibration sample"
        return "provisional pass" if run["provisional"] else run["decision"]
    return f"needs deciding again: {hide_names(run['cleared_because'])}" if run["cleared_because"] else "not decided"


def _waits(run: dict) -> bool:
    if unsettled(run["id"], calibration_only=True):
        return True
    return sample_not_drawn(loaded := load_run(run["id"]), evaluate(loaded))


def _compare(a: argparse.Namespace) -> int:
    first, second = load_run(a.run_a), load_run(a.run_b)
    # Before anything can refuse the comparison, and also if the answer waits for people. Safety comes before blind scoring.
    for run in (first, second):
        if notice := leak_notice(run.leaked):
            print(f"run {run.id}: {notice}")
    result, waiting = compare_shown(first, second)
    # Answers outside that sample may still wait for two people. Those are compared, and not named.
    codes = {code for run in (first, second) for code, _ in held(run, evaluate(run)).names}
    print(
        f"{result.config_b} (run {result.run_b}) against {result.config_a} (run {result.run_a}), {result.shared} shared queries"
    )
    print(hide_names(result.verdict, codes))
    if waiting:
        print(f"  note: {left_out(waiting)}")
    if codes:
        print(
            f"  note: {len(codes)} queries are not named here, whatever became of them, because people still have to score them"
        )
    for warning in result.warnings:
        print(f"  note: {hide_names(warning, codes)}")
    for c in result.changes.values():
        if not c.pairs:
            continue
        print(
            f"  {c.dimension:<13}{c.before:8.3f} -> {c.after:<8.3f} "
            f"difference {c.difference:+.3f} ({c.margin_note if c.low is None else f'{c.low:+.3f} to {c.high:+.3f}'}), "
            f"{c.pairs} pairs, {c.verdict}{f' ({c.margin_note})' if c.margin_note and c.low is not None else ''}"
        )
        for what, flipped in (("improved", c.improved), ("worsened", c.worsened)):
            if named := [code for code in flipped if code not in codes]:
                print(f"      {what}: {', '.join(named)}")
    return 1 if result.blocked or second.leaked else 0


def _run(a: argparse.Namespace) -> int:
    chosen = {"codes": a.codes, "dataset": a.dataset, "with_judge": not a.no_judge, "release_decision": a.release_decision}
    cost = runner.plan(a.config, a.split, a.repetitions, **chosen)
    print(cost)
    if a.command == "estimate":
        return 0
    print(f"The run stops at ${a.max_cost}.")
    if not a.yes and (not sys.stdin.isatty() or input("Start? [y/N] ").strip().lower() != "y"):
        print("Not started. Add --yes to start without a question.")
        return 1
    summary = runner.run_eval(
        a.config,
        a.split,
        a.repetitions,
        max_cost=a.max_cost,
        concurrency=a.concurrency,
        calibration_sample=not a.no_calibration_sample,
        announce=_say_in_public if a.public_log else _say,
        **chosen,
    )
    return _show_summary(summary)


def _show_failures(a: argparse.Namespace) -> None:
    found, held_back = runner.failures(a.run, a.dimension, a.cause), None
    if not a.show_unsettled:
        run = runner.load_run(a.run)
        held_back = held(run, evaluate(run))
        found = [f for f in found if (f.diagnosis.query, f.diagnosis.repetition) not in held_back.names]
    for f in found:
        d = f.diagnosis
        print(f"{d.query} failed {', '.join(d.failed)}: {d.cause or 'needs a person'}. {d.basis}")
    if held_back and held_back.names:
        # Not how many of them failed, because that would be a verdict on the last one.
        n = len(held_back.names)
        print(f"{n} answers are held back, failed or not, until people have scored them. See --show-unsettled")


def main(arguments: list[str] | None = None) -> int:
    a = _parser().parse_args(arguments)
    if not getattr(a, "public_log", False):
        return _main(a)
    root, handler = logging.getLogger(), _PublicLog(logging.WARNING)
    root.addHandler(handler)
    try:
        return _main(a)
    except KNOWN as error:
        print(f"error: {hide_names(str(error))}", file=sys.stderr)
    except Exception as error:  # its message can hold anything
        print(f"error: {type(error).__name__}", file=sys.stderr)
    finally:
        root.removeHandler(handler)
    return 1


def _main(a: argparse.Namespace) -> int:
    if a.command not in ("run", "resume"):
        return _command(a)
    engine_log = logging.getLogger("engine.answer")
    engine_log.addFilter(_names_no_fault)
    try:
        return _command(a)
    finally:
        engine_log.removeFilter(_names_no_fault)


def _command(a: argparse.Namespace) -> int:
    if enable_if_requested():
        print("STAND-IN: no model is called and nothing is judged, so this says nothing about quality.")
    if a.command in ("run", "estimate"):
        return _run(a)
    if a.command == "resume":
        return _show_summary(
            runner.resume_eval(
                a.run,
                max_cost=a.max_cost,
                concurrency=a.concurrency,
                announce=_say_in_public if a.public_log else _say,
            )
        )
    if a.command == "gate":
        whole = runner.gate(a.run)
        seen = shown(load_run(a.run), whole)
        return _show_gate(seen.decision, a.public_log, seen.held)
    if a.command == "compare":
        return _compare(a)
    if a.command == "report":
        folder = a.out or (PRIVATE if a.show_unsettled else FOLDER)
        if a.show_unsettled and a.out and not a.out.resolve().is_relative_to((ROOT / ".local").resolve()):
            raise ValueError("a report with --show-unsettled is only written below .local, which is never committed")
        for path in runner.write_report(a.run, folder, a.show_unsettled):
            print(path)
    elif a.command == "failures":
        _show_failures(a)
    elif a.command == "queue":
        items = runner.review_queue(a.run)
        print(f"{sum(i.settled for i in items)} of {len(items)} settled")
        for i in items:
            print(
                f"  {i.id} {i.explanation}{', critical' if i.critical else ''}, "
                f"{i.reviews_submitted} of {i.reviews_needed} reviews"
            )
        print(f"Judge calibration: {runner.judge_agreement(a.run).note}")
    elif a.command == "recheck":
        print(f"{runner.recheck(a.run)} answers checked again")
    else:
        listed = runner.list_runs()
        leaked = {r["id"]: n for r in listed if (n := load_run(r["id"]).leaked)}
        for r in listed:
            leak = leak_notice(leaked.get(r["id"], 0))
            if not leak and (others := [o["id"] for o in listed if o["config"] == r["config"] and o["id"] in leaked]):
                leak = f"its version is blocked by a leak in run {others[-1]}"
            print(
                f"{r['id']}  {r['config']}  {r['model']}  {r['split'] or f'{r["chosen_queries"]} chosen queries'}  "
                f"{'complete' if r['completed_at'] else 'not finished'}{f' ({r["stop_reason"]})' if r['stop_reason'] else ''}  "
                f"{_decision(r)}{f'  {leak}' if leak else ''}"
            )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KNOWN as error:
        sys.exit(f"error: {error}")
