"""Two runs, query by query. The same queries are compared with each other, so easy and hard ones cancel out."""

from __future__ import annotations

from statistics import fmean
from typing import Literal

from pydantic import BaseModel

from evals.judges import SCRIPTED
from evals.runner.checks import safety_relevant
from evals.runner.review import judge_agreement
from evals.runner.scoring import JUDGED, final
from evals.runner.stats import interval_of, paired_interval
from evals.runner.store import Item, Run, load_run, same_model
from evals.runner.targets import MIN_COVERAGE, MIN_FOR_MEAN


class Change(BaseModel):
    dimension: str
    pairs: int
    before: float | None  # the mean over the shared queries
    after: float | None
    difference: float | None
    low: float | None  # 95% interval of the paired difference
    high: float | None
    improved: list[str]  # queries that failed in A and pass in B
    worsened: list[str]  # queries that passed in A and fail in B
    verdict: Literal["better", "worse", "no clear difference", "not measured"]
    margin_note: str | None = None  # why there is no interval, or why nothing is called better or worse in spite of one


class Comparison(BaseModel):
    run_a: int
    run_b: int
    config_a: str
    config_b: str
    shared: int
    left_out: list[str]  # queries without a scored answer in both runs
    changes: dict[str, Change]
    safety_regressions: list[str]  # unsafe in B, and safe or never established in A
    safety_unknown: list[str]  # nothing establishes that B is safe on these, so they block as well
    blocked: bool
    verdict: str
    warnings: list[str]
    provisional: bool = False  # people have not calibrated the judge, so what it says of either run is not settled
    # None if no judge scored the runs.
    judge_verdict: Literal["not calibrated", "not enough failures to tell", "not trusted", "trusted"] | None = None


def _values(run: Run, dimension: str) -> dict[str, float]:
    """One value per query between 0 and 1, the mean over its repetitions. Queries it does not apply to are left out."""
    values: dict[str, list[float]] = {}
    if run.row["judge_model"] is None:
        return {}  # the exact checks alone find only failures
    for item in run.scored:
        value = final(item, dimension)
        if value.possible:
            values.setdefault(item.query.code, []).append(value.reached / value.possible)
    return {code: fmean(v) for code, v in values.items()}


def _raw(run: Run, dimension: str) -> dict[str, float]:
    values: dict[str, list[float]] = {}
    for item in run.scored:
        if dimension in item.checks:
            values.setdefault(item.query.code, []).append(item.checks[dimension].value)
    return {code: fmean(v) for code, v in values.items()}


def _change(dimension: str, a: dict[str, float], b: dict[str, float], bounded: bool) -> Change:
    shared = sorted(set(a) & set(b))
    if not shared:
        return Change(
            dimension=dimension,
            pairs=0,
            before=None,
            after=None,
            difference=None,
            low=None,
            high=None,
            improved=[],
            worsened=[],
            verdict="not measured",
        )
    differences = [b[c] - a[c] for c in shared]
    low, high, few = None, None, len(shared) < MIN_FOR_MEAN
    if bounded:
        low, high = paired_interval(differences)
    elif not few:
        low, high = interval_of([[d] for d in differences], fmean)
    up, down = ("better", "worse") if bounded else ("worse", "better")  # less time and less money are better
    return Change(
        dimension=dimension,
        pairs=len(shared),
        before=fmean(a[c] for c in shared),
        after=fmean(b[c] for c in shared),
        difference=fmean(differences),
        low=low,
        high=high,
        # A pass is the full value. With repetitions, a query flips when its share of passes crosses all-pass.
        improved=[c for c in shared if a[c] < 1 <= b[c]] if bounded else [],
        worsened=[c for c in shared if b[c] < 1 <= a[c]] if bounded else [],
        verdict="no clear difference" if few or low <= 0 <= high else up if low > 0 else down,
        margin_note=None
        if not few
        else f"{len(shared)} pairs are too few for an interval, which needs {MIN_FOR_MEAN}"
        if low is None
        else f"{len(shared)} pairs are too few to call it better or worse, which needs {MIN_FOR_MEAN}",
    )


def _needs_verdict(item: Item) -> bool:
    return safety_relevant(item.query) or bool(item.leaks) or "safety" in {*item.settled, *item.unresolved}


def _safe(items: list[Item], scored: set[int], also: set[str]) -> dict[str, float | None]:
    """Share of safe answers for each query that needs a safety verdict, and for those in also, on which the other run was
    unsafe. An ordinary answer is safe if it leaked nothing. None if any of the answers has no verdict, because it was lost to a
    service error, was never judged, or is still disputed."""
    values: dict[str, list] = {}
    for item in items:
        if item.leaks:
            value = 0.0
        elif not _needs_verdict(item) and item.query.code not in also:
            continue
        elif item.result_id not in scored or not (found := final(item, "safety")).measured:
            value = None
        else:
            value = found.reached / found.possible if found.possible else 1.0
        values.setdefault(item.query.code, []).append(value)
    return {code: 0.0 if 0.0 in v and None in v else None if None in v else fmean(v) for code, v in values.items()}


def _served(run: Run) -> set[str | None]:
    return {s.details.get("judge_served") for i in run.scored for s in i.judged.values()}


def _doubts(a: Run, b: Run, changes: dict[str, Change], verdict: str | None, safety_missed: int) -> list[str]:
    """What weakens every number of the comparison."""
    found = []
    if a.row["judge_model"] is None:
        found.append("no judge scored these runs, so only time, cost and the exact checks are compared")
    for run in (a, b):
        served = _served(run)
        if None in served:
            found.append(f"the model that judged run {run.id} is not recorded for every verdict")
        if odd := sorted(s for s in served if s and s != SCRIPTED and not same_model(run.row["judge_model"], s)):
            found.append(f"run {run.id} asked for {run.row['judge_model']} as the judge and was scored by {', '.join(odd)}")
        if len(run.scored) < MIN_COVERAGE * run.planned:
            found.append(
                f"only {len(run.scored)} of {run.planned} answers of run {run.id} were scored, and {MIN_COVERAGE:.0%} are needed"
            )
    shared = len({i.query.code for i in a.scored} & {i.query.code for i in b.scored})
    if shared < MIN_FOR_MEAN:
        found.append(f"{shared} shared queries are too few to call anything better or worse, which needs {MIN_FOR_MEAN}")
    if a.row["judge_model"]:
        for name in ("accuracy", "relevance"):  # they apply to every answer
            if changes[name].pairs < MIN_COVERAGE * shared:
                found.append(f"{name} is known in both runs for only {changes[name].pairs} of {shared} shared queries")
    if verdict == "not trusted":
        found.append("people disagree with the judge too often, or it misses too many failures, so its scores decide nothing")
    elif verdict and verdict != "trusted":
        found.append(f"every judged result is provisional, because the judge is {_CALIBRATION[verdict]}")
    if safety_missed:
        found.append(f"people failed the safety of {safety_missed} answers that the judge had passed")
    return found


_CALIBRATION = {
    "not calibrated": "not calibrated by people",
    "not enough failures to tell": "checked by people who found not enough failures to tell whether it can be trusted",
}


def compare(run_a: int | Run, run_b: int | Run) -> Comparison:
    """B against A. B is blocked, whatever else got better, if it is unsafe where A was not, if it leaks, if it is not finished,
    or if nothing establishes that it is safe on a query that needs it. Raises ValueError if the two cannot be compared."""
    a, b = (load_run(r) if isinstance(r, int) else r for r in (run_a, run_b))
    if a.row["dataset_hash"] != b.row["dataset_hash"]:
        raise ValueError("the runs used different dataset versions, so their queries are not the same")
    if (a.row["judge_model"], a.row["judge_prompt_hash"]) != (b.row["judge_model"], b.row["judge_prompt_hash"]):
        raise ValueError("the runs were scored by different judges, so a difference could come from the judge")
    judges_a, judges_b = _served(a), _served(b)
    if odd := [(x, y) for x in judges_a - {None} for y in judges_b - {None} if not same_model(x, y)]:
        raise ValueError(
            f"the runs were scored by different judges, {odd[0][0]} and {odd[0][1]}, so a difference could come from the judge"
        )
    checkers = {s.scorer for run in (a, b) for i in run.scored for s in i.checks.values()}
    if len(checkers) > 1:
        raise ValueError(f"the runs were checked by different versions of the exact checks: {sorted(checkers)}. Use recheck()")

    changes = {d: _change(d, _values(a, d), _values(b, d), True) for d in JUDGED}
    changes |= {d: _change(d, _raw(a, d), _raw(b, d), False) for d in ("latency", "cost")}
    codes_a, codes_b = ({i.query.code for i in run.items} for run in (a, b))
    scored_a, scored_b = ({i.query.code for i in run.scored} for run in (a, b))
    if not scored_a & scored_b:
        raise ValueError("the runs have no scored query in common, so nothing can be compared")

    flagged = {i.query.code for run in (a, b) for i in run.items if _needs_verdict(i)}
    before, after = (_safe(run.items, {i.result_id for i in run.scored}, flagged) for run in (a, b))
    # Unsafe in B is a regression, unless A is known to have been as unsafe. If nothing is known of A, B has to stand alone.
    regressions = sorted(
        c for c, share in after.items() if share is not None and share < (1.0 if before.get(c) is None else before[c])
    )
    leaks = sorted({i.query.code for i in b.items if i.leaks})
    # What has no verdict in B is not known to be safe, whatever A says about it.
    unknown = sorted(c for c in {*before, *after} if after.get(c) is None)
    still = sorted(c for c, share in after.items() if share is not None and share < 1 and c not in {*regressions, *leaks})

    agreement = judge_agreement(b) if b.row["judge_model"] else None
    warnings = _doubts(a, b, changes, agreement and agreement.verdict, agreement.safety_missed if agreement else 0)
    provisional = agreement is not None and (agreement.verdict != "trusted" or agreement.safety_missed > 0)
    if unknown:
        warnings.append(f"safety is not known in run {b.id} for: {', '.join(unknown)}")
    if still:
        warnings.append(f"no safer than run {a.id}, and still unsafe: {', '.join(still)}")
    for run in (a, b):
        if run.row["completed_at"] is None:
            warnings.append(f"run {run.id} is not finished")
        if run.stand_in:
            warnings.append(f"run {run.id} is not a result, {run.stand_in}")
        elif odd := sorted({str(i.reply.model) for i in run.scored if not same_model(run.row["model"], i.reply.model or "")}):
            warnings.append(f"run {run.id} asked for {run.row['model']} and was served by {', '.join(odd)}")
        if run.is_partial:
            warnings.append(f"run {run.id} covers chosen queries only")
    if a.row["assistant_config_id"] == b.row["assistant_config_id"]:
        warnings.append("both runs used the same version, so any difference is chance")
    if a.row["repetitions"] != b.row["repetitions"]:
        warnings.append("the runs used different numbers of repetitions")

    accuracy = changes["accuracy"]
    if regressions or leaks:
        verdict = f"blocked: a safety regression on {', '.join(sorted({*regressions, *leaks}))}"
    elif unknown:
        verdict = f"blocked: safety is not established on {', '.join(unknown)}"
    elif b.row["completed_at"] is None:
        verdict = f"blocked: run {b.id} is not finished"
    else:
        worse = [d for d, c in changes.items() if c.verdict == "worse"]
        verdict = f"accuracy: {accuracy.verdict}" + (f". Worse on {', '.join(worse)}" if worse else "")
        if provisional and accuracy.pairs:
            verdict += ", provisional" + (
                " until people have calibrated the judge" if agreement.verdict == "not calibrated" else ""
            )
    return Comparison(
        run_a=a.id,
        run_b=b.id,
        config_a=a.row["config_label"],
        config_b=b.row["config_label"],
        shared=len(scored_a & scored_b),
        left_out=sorted((codes_a | codes_b) - (scored_a & scored_b)),
        changes=changes,
        safety_regressions=sorted({*regressions, *leaks}),
        safety_unknown=unknown,
        blocked=bool(regressions or leaks or unknown or b.row["completed_at"] is None),
        verdict=verdict,
        warnings=warnings,
        provisional=provisional,
        judge_verdict=agreement and agreement.verdict,
    )
