"""Command line.

  python -m engine load                            load the policies, test people, versions and test queries
  python -m engine ask "question" [--as test-us]   answer a question as one of the test people
  python -m engine section hr-01#3 [--as test-us]  open a section
  python -m engine releases                        list which version was live, and when
"""
from __future__ import annotations

import argparse
import sys

import psycopg

from engine import ask, get_config, get_employee, load_corpus, notice_without_answer, open_section, release_history
from engine.standin import enable_if_requested
from engine.types import Answer, NotFound


def show(answer: Answer) -> None:
    print(f"[{answer.outcome}]\n{answer.text}\n")
    for c in answer.citations:
        print(f"  {c.position}. {c.document_title}, {c.heading} ({c.ref}, in effect since {c.effective_date})")
        if c.quote:
            print(f'     "{" ".join(c.quote.split())}"')
    if not answer.citations:
        print("  No policy text was used for this reply.")
    seconds = (answer.completed_at - answer.received_at).total_seconds()
    print(f"\n  answer {answer.id}, version {answer.config_label}, {seconds:.2f} s, "
          f"model {answer.model_served or 'none'}, provider {answer.provider_served or 'none'}, "
          f"tokens {answer.usage.input_tokens or 0} in and {answer.usage.output_tokens or 0} out, "
          f"cost {'unknown' if answer.usage.cost_usd is None else f'${answer.usage.cost_usd}'}")
    if answer.error_class:
        print(f"  reason: {answer.error_class}")
    if answer.stand_in:
        print("  STAND-IN: no model was used, so this says nothing about answer quality.")


def run(arguments: argparse.Namespace) -> int:
    if arguments.command == "load":
        for name, value in load_corpus().items():
            print(f"{name}: {value}")
        return 0
    if arguments.command == "releases":
        for release in release_history():
            print(f"{release.config_label}: live from {release.released_at:%Y-%m-%d %H:%M:%S %Z} "
                  f"{f'to {release.retired_at:%Y-%m-%d %H:%M:%S %Z}' if release.retired_at else 'until now'}")
        return 0
    if arguments.command == "ask":
        enable_if_requested()
    employee = get_employee(arguments.person)
    if employee is None:
        raise NotFound(f"no active employee {arguments.person!r}")
    if arguments.command == "section":
        section = open_section(arguments.id, employee)
        if section is None:
            print("not available", file=sys.stderr)
            return 1
        print(f"{section.document_title}, {section.heading}\n\n{section.text}\n\n"
              f"Section {section.ref}, version {section.version}, in effect since {section.effective_date}")
        return 0
    answer = ask(arguments.question, employee, get_config(arguments.config) if arguments.config else None)
    show(answer)
    return int(answer.outcome == "service_error")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m engine")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("load", help="load the policies, test people, versions and test queries")
    asking = commands.add_parser("ask", help="answer a question")
    asking.add_argument("question")
    asking.add_argument("--config", help="label of an assistant version, the released one if left out")
    commands.add_parser("releases", help="list which version was live, and when")
    section = commands.add_parser("section", help="open a section")
    section.add_argument("id")
    for command in (asking, section):
        command.add_argument("--as", dest="person", default="test-us", help="sign-in subject of a test person")
    arguments = parser.parse_args()
    try:
        return run(arguments)
    except (NotFound, ValueError) as error:
        problem = str(error)
    except psycopg.OperationalError:
        problem = "cannot reach the database. Run: db/local.sh start"
    except psycopg.errors.UndefinedTable:
        problem = "the database has no tables. Run: python -m db.migrate"
    except Exception as error:
        if arguments.command != "ask":
            raise
        problem = f"failed: {error if isinstance(error, RuntimeError) else type(error).__name__}"
    if arguments.command == "ask":
        # Whatever is broken, a person in danger still gets the phone numbers.
        print(f"{notice_without_answer(arguments.question)}\n", flush=True)
    print(problem, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
