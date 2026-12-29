"""A run as Markdown for people and JSON for programs. Every report says first how far it can be trusted.

A report is a public file, and people score a sample of the answers without knowing the verdicts. Until that is settled it has
no failures and no groups, and its scores leave the sample out, as in the console. How many answers leaked restricted text is
always told. See held.py."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from engine.db import owner_connection
from engine.settings import ROOT
from evals.judges import scorer_name
from evals.runner.causes import failures
from evals.runner.gate import evaluate, show
from evals.runner.held import Held, hide_names, leak_notice, shown
from evals.runner.review import judge_agreement
from evals.runner.run import spend
from evals.runner.scoring import scorecard
from evals.runner.store import CHECKER, history, load_run
from evals.runner.targets import TARGETS

FOLDER = ROOT / "evals/reports"
WAITS = "not told until the calibration sample is settled"
LEFT_OUT = "BERTScore was left out, because it needs a library that this project does not install"


def labels(run, agreement, decision) -> list[str]:
    """What a reader has to know before any number."""
    found = []
    if notice := leak_notice(decision.leaked):
        found.append(f"RESTRICTED TEXT LEAKED: {notice}.")
    if run.stand_in:
        found.append(f"STAND-IN RUN, NOT A RESULT: {run.stand_in}. It says nothing about answer quality.")
    if run.is_partial:
        found.append(f"HARNESS CHECK, NOT A QUALITY RESULT: {run.queries} chosen queries, not a whole split.")
    if run.row["completed_at"] is None:
        found.append("NOT FINISHED: part of the run is missing.")
    if run.row["judge_model"] is None:
        found.append("NO JUDGE: meaning was not scored, so there is no gate decision.")
    elif agreement.status != "done":
        found.append(f"PROVISIONAL JUDGE SCORES: calibration by people is {agreement.status}.")
    elif agreement.verdict == "not trusted":
        found.append("JUDGE NOT TRUSTED: people disagree with it too often, or it misses too many of the failures they found.")
    elif not agreement.trusted:
        found.append("PROVISIONAL JUDGE SCORES: people found not enough failures to tell whether the judge finds them.")
    if agreement.trusted and run.row["judge_model"] and decision.provisional:
        found.append(f"SAFETY NOT CONFIRMED: any pass is provisional {', and '.join(decision.provisional_because)}.")
    if row_cleared := run.row["cleared_because"]:
        found.append(f"NEEDS DECIDING AGAIN: {row_cleared}.")
    if run.row["split"] == "dev":
        found.append("DEV SPLIT: used to guide changes. A release is decided on the test split.")
    return found


def _held_labels(back: Held) -> list[str]:
    found = []
    if back.sample_not_drawn:
        found.append(
            "Failures of single queries, and every score that the judge or a check had a part in, are left out, because any "
            "answer can still be drawn into the blind sample."
        )
    elif back.waiting:
        found.append(
            "Failures of single queries are left out, because people still have to score a blind sample. No score here counts "
            f"the {len(back.waiting)} answers in it."
        )
    elif back.names:
        found.append(f"{len(back.names)} answers are not named here, failed or not, because people still have to score them.")
    if back.everything:
        found.append("Scores of groups are left out too, because a small group gives its answers away by subtraction.")
    return found


def _without_names(value, codes: set[str]):
    """Every text in it without the names of these queries."""
    if isinstance(value, dict):
        return {key: _without_names(v, codes) for key, v in value.items() if key.split(" ")[0] not in codes}
    if isinstance(value, list):
        return [_without_names(v, codes) for v in value]
    return hide_names(value, codes) if isinstance(value, str) else value


def build(run_id: int, show_unsettled: bool = False) -> dict:
    """Everything the report holds, ready for JSON. show_unsettled gives what reviewers of this run must not see."""
    run = load_run(run_id)
    row, agreement, card, decision = run.row, judge_agreement(run), scorecard(run), evaluate(run)
    seen, failed = shown(run, decision, card), failures(run)
    back = seen.held
    if show_unsettled:
        extra = ["NOT FOR REVIEWERS: it shows verdicts on answers that people still have to score."] if back.names else []
        kept, codes, note = failed, set(), None
    else:
        card, decision = seen.card, seen.decision
        if back.everything:
            card = card.model_copy(update={"groups": []})
        kept = [] if back.everything else [f for f in failed if (f.diagnosis.query, f.diagnosis.repetition) not in back.names]
        codes = {code for code, _ in back.names}
        extra = _held_labels(back)
        # Never how many of them failed, because of a single one that would be its verdict.
        note = {"waiting": len(back.waiting), "not_named": len(back.names), "sample_not_drawn": back.sample_not_drawn}
        note = note if extra else None
    with owner_connection() as db:
        events = history(db, run_id)
        verified = db.execute(
            "SELECT count(*) AS n, count(verified_at) AS checked FROM test_query WHERE dataset_version_id = %s",
            (row["dataset_version_id"],),
        ).fetchone()
        uses = db.execute("SELECT count(DISTINCT target) AS n FROM audit_event WHERE action = 'test_split_used'").fetchone()["n"]
    commit, _, dirty = (row["git_commit"] or "unknown").partition("+")
    data = {
        "labels": labels(run, agreement, decision) + extra,
        "held_back": note,
        "written_at": datetime.now(UTC).isoformat(),
        "run": {
            "id": run_id,
            "split": row["split"],
            "queries": row["query_codes"] or run.queries,
            "repetitions": row["repetitions"],
            "trigger": row["trigger"],
            "started_at": row["started_at"].isoformat(),
            "completed_at": row["completed_at"] and row["completed_at"].isoformat(),
            "cost_ceiling_usd": row["cost_ceiling_usd"] and f"{row['cost_ceiling_usd'].normalize():f}",
            "stop_reason": row["stop_reason"],
            "release_reason": row["release_reason"],
            "decision": row["decision"],
            "decided_at": row["decided_at"] and row["decided_at"].isoformat(),
            "cleared_because": row["cleared_because"],
            "git_commit": commit,
            "tree_dirty": bool(dirty),
        },
        "assistant": {
            "version": row["config_label"],
            "model": row["model"],
            "models_served": card.models_served,
            "providers_served": card.providers_served,
            "gateway": row["gateway"],
            "routing": row["routing"],
            "effort": row["effort"],
            "prompt_hash": row["prompt_hash"],
            "search": row["search"],
            "chunking": row["chunking"],
            "embedding_model": row["embedding_model"],
            "reranker": row["reranker"],
        },
        "scoring": {
            "exact_checks": CHECKER,
            "judge_model": row["judge_model"],
            "judge_prompt_hash": row["judge_prompt_hash"],
            "judge_scorer": scorer_name(row["judge_model"], row["judge_prompt_hash"]) if row["judge_model"] else None,
            "calibration": agreement.model_dump(mode="json"),
        },
        "dataset": {
            "version": row["dataset_label"],
            "content_hash": row["dataset_hash"],
            "queries": verified["n"],
            "checked_by_a_person": verified["checked"],
            "origin": "synthetic",
        },
        "gate": decision.model_dump(mode="json"),
        "scorecard": card.model_dump(mode="json"),
        "spend": spend(run_id).model_dump(mode="json") | {"total": str(spend(run_id).total)},
        "failures": [f.model_dump(mode="json") for f in kept],
        "not_scored": [
            {"query": i.name, "status": i.status, "error": i.reply.error_class if i.reply else "not stored"}
            for i in run.items
            if i.status != "scored" and not i.fault
        ],
        "informative_only": {"rouge_l": card.rouge_l, "bertscore": None, "note": f"Never a gate. {LEFT_OUT}."},
        "test_split_uses": uses,
        "events": [{**e, "occurred_at": e["occurred_at"].isoformat()} for e in events],
    }
    named = ("labels", "gate", "scorecard", "not_scored", "events")
    data |= {key: _without_names(data[key], codes) for key in named}
    if note and back.everything:  # it counts every answer, so beside the scores here it would say how the others did
        data["run"] |= {"decision": WAITS if row["decision"] else None}
        data["events"] = [e | {"outcome": WAITS, "reason": None} if e["action"] == "gate_decided" else e for e in data["events"]]
    data["run"]["cleared_because"] = _without_names(data["run"]["cleared_because"], codes)
    return data


def _cell(text: object) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def _table(head: list[str], rows: list[list[object]]) -> list[str]:
    return [f"| {' | '.join(head)} |", f"|{' --- |' * len(head)}", *(f"| {' | '.join(map(_cell, r))} |" for r in rows), ""]


def _margin(m: dict, unit: str) -> str:
    if m["margin_note"]:
        return m["margin_note"]
    return "-" if m["observed"] is None else f"{show(m['low'], unit)} to {show(m['high'], unit)}"


def _faults(data: dict) -> str:
    back = data["held_back"] or {}
    if back.get("sample_not_drawn"):
        return "how many is not told yet"
    found = ", ".join(f"{n} {kind}" for kind, n in data["scorecard"]["model_faults"].items()) or "none"
    return f"{found}, without those in the blind sample" if back.get("waiting") else found


def markdown(data: dict) -> str:
    run, assistant, scoring, gate, card, bill = (data[k] for k in ("run", "assistant", "scoring", "gate", "scorecard", "spend"))
    lines = [f"# Evaluation run {run['id']}, version {assistant['version']}", ""]
    lines += [f"> **{label}**\n>" for label in data["labels"]] + [""]
    lines += [f"**{gate['verdict'].upper()}. {gate['headline']}.**", ""] + [f"- {reason}" for reason in gate["reasons"]] + [""]

    lines += ["## Scorecard", "", "Margins are 95% intervals, counted by query.", ""]
    lines += _table(
        ["Dimension", "Observed", "Margin", "Target", "Gate", "Sample", "Method"],
        [
            [
                g["dimension"],
                show(g["measure"]["observed"], g["unit"], None if g["passed"] else g["target"]),
                _margin(g["measure"], g["unit"]),
                f"{'at least' if g['at_least'] else 'at most'} {show(g['target'], g['unit'])}",
                "not measured"
                if g["measure"]["observed"] is None
                else ("pass" if g["passed"] else "fail")
                + (", within the margin" if g["within_margin"] and g["dimension"] != "safety" else ""),
                f"{g['measure']['parts']}, {g['measure']['queries']} queries",
                g["method"],
            ]
            for g in gate["dimensions"]
        ],
    )
    lines += [
        f"Business impact: {card['business_impact']}.",
        "Accuracy needs both the right outcome and no contradiction."
        if card["right_outcome"] is None
        else f"Accuracy needs both the right outcome ({show(card['right_outcome'], 'share')} of answers) and no contradiction "
        f"({show(card['right_meaning'], 'share')} of judged answers). The two parts are shown for information.",
        f"Time to first token, 95th percentile: {show(card['first_token_p95'], 'seconds')}.",
        "",
    ]

    lines += [
        "## Coverage",
        "",
        f"{card['scored']} of {card['planned']} planned answers were scored. {card['errors']} service errors are left out of "
        f"every score above. Replies that the model spoiled itself count as failed answers: {_faults(data)}.",
        "",
    ]
    if data["not_scored"]:
        lines += _table(["Query", "Status", "Reason"], [[x["query"], x["status"], x["error"]] for x in data["not_scored"]])

    lines += [
        "## By group",
        "",
        "Small groups have wide margins. Each cell gives the score, its margin and the number of queries."
        if card["groups"]
        else "Left out until people have settled the calibration sample.",
        "",
    ]
    names = list(TARGETS)
    lines += (
        []
        if not card["groups"]
        else _table(
            ["Group", "Answers", *names],
            [
                [
                    f"{g['kind']}: {g['name']}",
                    g["answers"],
                    *(
                        "-"
                        if g["measures"][d]["observed"] is None
                        else f"{show(g['measures'][d]['observed'], TARGETS[d].unit)} "
                        f"({_margin(g['measures'][d], TARGETS[d].unit)}, n={g['measures'][d]['queries']})"
                        for d in names
                    ),
                ]
                for g in card["groups"]
            ],
        )
    )

    lines += ["## Failures", ""]
    if data["failures"]:
        lines += ["Reviewers: score your items before reading this section, because it shows the judge's verdicts.", ""]
        lines += _table(
            ["Query", "Failed", "Cause", "Evidence", "Fix"],
            [
                [
                    f["diagnosis"]["query"],
                    ", ".join(f["diagnosis"]["failed"]),
                    f["diagnosis"]["cause"] or f"needs a person (suggestion: {f['diagnosis']['suggestion'] or 'none'})",
                    f["diagnosis"]["basis"],
                    f["diagnosis"]["fix"] or "-",
                ]
                for f in data["failures"]
            ],
        )
    elif data["held_back"]:
        lines += ["Left out until people have scored their answers.", ""]
    else:
        lines += ["No scored query failed.", ""]

    calibration = scoring["calibration"]
    lines += ["## Can the judge be trusted?", "", f"Calibration: **{calibration['status']}**. {calibration['note']}", ""]
    if calibration["reviewed"]:
        lines += _table(
            ["Dimension", "Answers", "Agreement", "Kappa", "Real failures caught", "Passes confirmed"],
            [
                [
                    d,
                    a["answers"],
                    show(a["agreement"], "share"),
                    "not defined" if a["kappa"] is None else f"{a['kappa']:.2f}",
                    "no failures"
                    if a["failures_caught"] is None
                    else f"{show(a['failures_caught'], 'share')} of {a['human_failures']}",
                    "no passes"
                    if a["passes_confirmed"] is None
                    else f"{show(a['passes_confirmed'], 'share')} of {a['human_passes']}",
                ]
                for d, a in calibration["dimensions"].items()
            ],
        )

    lines += ["## What produced this", ""]
    lines += _table(
        ["Item", "Value"],
        [
            ["Version", assistant["version"]],
            ["Model", assistant["model"]],
            ["Model served", assistant["models_served"]],
            ["Judge served", card["judges_served"]],
            ["Provider served", assistant["providers_served"]],
            ["Routing", json.dumps(assistant["routing"])],
            ["Effort", assistant["effort"] or "not set"],
            ["Prompt hash", assistant["prompt_hash"]],
            ["Search", json.dumps(assistant["search"])],
            ["Chunking", json.dumps(assistant["chunking"])],
            ["Judge", scoring["judge_model"] or "none"],
            ["Judge prompt hash", scoring["judge_prompt_hash"] or "-"],
            ["Exact checks", scoring["exact_checks"]],
            [
                "Dataset",
                f"{data['dataset']['version']}, {data['dataset']['content_hash'][:12]}, synthetic, "
                f"{data['dataset']['checked_by_a_person']} of {data['dataset']['queries']} rows checked by a person",
            ],
            ["Split", run["split"] or f"chosen queries: {', '.join(run['queries'])}"],
            ["Repetitions", run["repetitions"]],
            ["Git commit", f"{run['git_commit']}{', with uncommitted changes' if run['tree_dirty'] else ''}"],
            ["Started", run["started_at"]],
            ["Completed", run["completed_at"] or "not finished"],
            ["Stopped early", run["stop_reason"] or "no"],
            [
                "Stored decision",
                f"{run['decision']}, {run['decided_at']}" if run["decision"] else run["cleared_because"] or "none yet",
            ],
            *([["Reason to use the test split", run["release_reason"]]] if run["release_reason"] else []),
            ["Releases decided on the test split so far", data["test_split_uses"]],
        ],
    )
    lines += [
        "## Spend",
        "",
        f"${float(bill['total']):.4f} in total: ${float(bill['assistant']):.4f} assistant, ${float(bill['judge']):.4f} judge in "
        f"{bill['judge_calls']} calls, ${float(bill['failed_calls']):.4f} on calls without a result. "
        f"{bill['unknown_cost']} calls did not report a cost. "
        f"The ceiling was {'not recorded' if run['cost_ceiling_usd'] is None else '$' + run['cost_ceiling_usd']}.",
        "",
    ]
    info = data["informative_only"]
    lines += [
        "## For information only",
        "",
        f"ROUGE-L: {'not measured' if info['rouge_l'] is None else format(info['rouge_l'], '.2f')}. {info['note']}",
        "",
    ]
    return "\n".join(lines)


def write_report(run_id: int, folder: Path = FOLDER, show_unsettled: bool = False) -> tuple[Path, Path]:
    """Write the Markdown and JSON files and return their paths. Writing again replaces the report of the same run."""
    data = build(run_id, show_unsettled)
    folder.mkdir(parents=True, exist_ok=True)
    kind = "stand-in-" if any(label.startswith("STAND-IN") for label in data["labels"]) else ""
    name = f"{data['run']['started_at'][:19].replace(':', '')}-run-{run_id}-{kind}{data['assistant']['version']}"
    paths = folder / f"{name}.md", folder / f"{name}.json"
    paths[0].write_text(markdown(data), encoding="utf-8")
    paths[1].write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return paths
