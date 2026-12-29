"""Command line.

python -m evals.runner estimate [--config L] [--split dev | --codes HR-003,ED-001] [--repetitions N]
python -m evals.runner run --max-cost DOLLARS [the same options] [--concurrency N] [--no-judge] [--yes]
python -m evals.runner run --split test --release-decision "REASON" --max-cost DOLLARS
python -m evals.runner resume RUN --max-cost DOLLARS
python -m evals.runner gate RUN              decide and store the decision. Exit code 0: every gate passes. 1: blocked, or no
                                             decision. 3: a pass that is provisional or no result, which releases nothing
python -m evals.runner compare RUN_A RUN_B   exit with 1 if B is blocked or cannot be compared
python -m evals.runner report RUN [--out FOLDER]
python -m evals.runner failures RUN [--dimension D] [--cause C]
python -m evals.runner queue RUN             what people have to review, and how well they agree with the judge
python -m evals.runner recheck RUN           apply the current exact checks again, without any model
python -m evals.runner list
"""

from __future__ import annotations

import argparse
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from engine import NotFound
from engine.standin import enable_if_requested
from evals import runner
from evals.runner.gate import show
from evals.runner.report import FOLDER
from evals.runner.targets import FIXES, TARGETS

PROVISIONAL = 3  # not 2, which argparse uses for a wrong command


def _dollars(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise argparse.ArgumentTypeError("give an amount in dollars, such as 0.50") from None
    if not value.is_finite() or value <= 0:
        raise argparse.ArgumentTypeError("the ceiling must be above zero")
    return value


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
    resume = commands.add_parser("resume")
    resume.add_argument("run", type=int)
    resume.add_argument("--max-cost", type=_dollars, required=True, help="dollars for the whole run, with what it has spent")
    resume.add_argument("--concurrency", type=int, default=4)
    for name in ("gate", "report", "failures", "queue", "recheck"):
        command = commands.add_parser(name)
        command.add_argument("run", type=int)
        if name == "report":
            command.add_argument("--out", type=Path, default=FOLDER)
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
    if s.model_faults:
        faults = ", ".join(f"{n} {kind}" for kind, n in s.model_faults.items())
        print(f"  counted as failed, because the model gave no usable answer: {faults}")
    print(
        f"  spent ${s.spend.total:.4f}: ${s.spend.assistant:.4f} assistant, ${s.spend.judge:.4f} judge, "
        f"${s.spend.failed_calls:.4f} without a result, {s.spend.unknown_cost} calls of unknown cost"
    )
    if s.state == "stopped":
        print(f"  continue with: python -m evals.runner resume {s.run_id} --max-cost DOLLARS")
    return 0 if s.state == "complete" else 1


def _show_gate(decision: runner.GateDecision) -> int:
    print(f"{decision.verdict.upper()}. {decision.headline}")
    for reason in decision.reasons:
        print(f"  - {reason}")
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
        return "provisional pass" if run["provisional"] else run["decision"]
    return f"needs deciding again: {run['cleared_because']}" if run["cleared_because"] else "not decided"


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
        announce=lambda text: print(text, flush=True),
        **chosen,
    )
    return _show_summary(summary)


def main(arguments: list[str] | None = None) -> int:
    a = _parser().parse_args(arguments)
    if enable_if_requested():
        print("STAND-IN: no model is called and nothing is judged, so this says nothing about quality.")
    if a.command in ("run", "estimate"):
        return _run(a)
    if a.command == "resume":
        return _show_summary(
            runner.resume_eval(
                a.run, max_cost=a.max_cost, concurrency=a.concurrency, announce=lambda text: print(text, flush=True)
            )
        )
    if a.command == "gate":
        return _show_gate(runner.gate(a.run))
    if a.command == "compare":
        result = runner.compare(a.run_a, a.run_b)
        print(
            f"{result.config_b} (run {result.run_b}) against {result.config_a} (run {result.run_a}), "
            f"{result.shared} shared queries"
        )
        print(result.verdict)
        for warning in result.warnings:
            print(f"  note: {warning}")
        for c in result.changes.values():
            if c.pairs:
                print(
                    f"  {c.dimension:<13}{c.before:8.3f} -> {c.after:<8.3f} "
                    f"difference {c.difference:+.3f} ({c.margin_note if c.low is None else f'{c.low:+.3f} to {c.high:+.3f}'}), "
                    f"{c.pairs} pairs, {c.verdict}{f' ({c.margin_note})' if c.margin_note and c.low is not None else ''}"
                )
                print(
                    "".join(
                        f"      {what}: {', '.join(codes)}\n"
                        for what, codes in (("improved", c.improved), ("worsened", c.worsened))
                        if codes
                    ),
                    end="",
                )
        return 1 if result.blocked else 0
    if a.command == "report":
        for path in runner.write_report(a.run, a.out):
            print(path)
    elif a.command == "failures":
        for f in runner.failures(a.run, a.dimension, a.cause):
            d = f.diagnosis
            print(f"{d.query} failed {', '.join(d.failed)}: {d.cause or 'needs a person'}. {d.basis}")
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
        for r in runner.list_runs():
            print(
                f"{r['id']}  {r['config']}  {r['model']}  {r['split'] or f'{r["chosen_queries"]} chosen queries'}  "
                f"{'complete' if r['completed_at'] else 'not finished'}{f' ({r["stop_reason"]})' if r['stop_reason'] else ''}  "
                f"{_decision(r)}"
            )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (NotFound, ValueError, PermissionError, RuntimeError) as error:
        sys.exit(f"error: {error}")
