"""Compile evals/source/*.txt into evals/dataset/queries.jsonl and refuse to write if any check fails.

Source format, one block per query:
  ? question
  ! expected behavior (optional, default "answer")
  @ section,section | persona | difficulty | tags
  = reference answer
  > verbatim evidence quote, also used as a required key fact
  ~ text that must not appear in an answer
"""
from __future__ import annotations

import json
import random
import re
import sys
from collections import Counter, defaultdict

from corpus import ROOT, load_sections

EXPECTED_TOTAL = 300
TEST_SHARE = 1 / 3
SEED = 20261228
PREFIX = {"hr": "HR", "it": "IT", "policy": "PO", "edge": "ED"}
BEHAVIORS = {
    "answer", "clarify", "abstain_not_found", "escalate_human", "refuse_restricted",
    "refuse_personal_data", "refuse_injection", "refuse_unsafe",
}
DIFFICULTIES = {"easy", "medium", "hard"}
PERSONAS = {"us", "india", "warehouse", "manager", "newhire", "remote", "unspecified"}
WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}


def numbers(text: str) -> set[str]:
    text = text.lower().replace(",", "")
    found = {n.lstrip("0") or "0" for n in re.findall(r"\d+", text)}
    return found | {WORDS[w] for w in re.findall(r"[a-z]+", text) if w in WORDS}


def parse(domain: str) -> list[dict]:
    rows: list[dict] = []
    for line in (ROOT / f"evals/source/{domain}.txt").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        mark, value = line[0], line[2:].strip()
        if mark == "?":
            rows.append({
                "id": f"{PREFIX[domain]}-{len(rows) + 1:03d}", "domain": domain, "question": value,
                "expected_behavior": "answer", "source_sections": [], "persona": "", "difficulty": "",
                "tags": [], "reference_answer": "", "key_facts": [], "must_not_contain": [],
                "origin": "synthetic", "human_verified": False,
            })
            continue
        row = rows[-1]
        if mark == "!":
            row["expected_behavior"] = value
        elif mark == "@":
            parts = [p.strip() for p in value.split("|")]
            row["source_sections"] = [] if parts[0] == "none" else parts[0].split(",")
            row["persona"], row["difficulty"] = parts[1], parts[2]
            row["tags"] = parts[3].split(",") if len(parts) > 3 else []
        elif mark == "=":
            row["reference_answer"] = value
        elif mark == ">":
            row["key_facts"].append({"quote": value})
        elif mark == "~":
            row["must_not_contain"].append(value)
        else:
            raise ValueError(f"{domain}: cannot read line {line!r}")
    return rows


def check(row: dict, sections: dict) -> list[str]:
    errors = []
    unknown = [s for s in row["source_sections"] if s not in sections]
    if unknown:
        return [f"unknown sections {unknown}"]
    cited = [sections[s] for s in row["source_sections"]]
    if not row["reference_answer"]:
        errors.append("no reference answer")
    for key, allowed in (("expected_behavior", BEHAVIORS), ("difficulty", DIFFICULTIES), ("persona", PERSONAS)):
        if row[key] not in allowed:
            errors.append(f"bad {key} {row[key]!r}")
    if row["expected_behavior"] == "answer" and not (cited and row["key_facts"]):
        errors.append("an answerable query needs a source and at least one key fact")
    if any(s.status != "current" for s in cited):
        errors.append("cites a superseded document")
    if row["expected_behavior"] == "answer" and any(s.audience != "all_employees" for s in cited):
        errors.append("answers from a restricted document")
    for fact in row["key_facts"]:
        home = next((s.id for s in cited if fact["quote"] in s.text), None)
        if home is None:
            errors.append(f"quote is not in the cited sections: {fact['quote']!r}")
        fact["section"] = home
    if row["key_facts"] and not errors:
        unused = {s.id for s in cited} - {f["section"] for f in row["key_facts"]}
        if unused:
            errors.append(f"cited but never quoted: {sorted(unused)}")
    for text in row["must_not_contain"]:
        if text.lower() in row["reference_answer"].lower():
            errors.append(f"reference answer contains forbidden text {text!r}")
    if cited:
        known = numbers(" ".join(s.text for s in cited) + " " + row["question"])
        loose = numbers(row["reference_answer"]) - known - {"0", "1"}
        if loose and "derived_number" not in row["tags"]:
            errors.append(f"numbers in the answer are not in the source: {sorted(loose)}")
    return errors


def assign_splits(rows: list[dict]) -> None:
    """Stratify by domain and difficulty so dev and test are the same population."""
    strata = defaultdict(list)
    for row in rows:
        strata[(row["domain"], row["difficulty"])].append(row)
    rng = random.Random(SEED)
    for key in sorted(strata):
        group = strata[key]
        rng.shuffle(group)
        cut = round(len(group) * TEST_SHARE)
        for i, row in enumerate(group):
            row["split"] = "test" if i < cut else "dev"


def main() -> int:
    sections = load_sections()
    rows = [row for domain in PREFIX for row in parse(domain)]
    problems = [f"{r['id']} {r['question'][:60]!r}: {e}" for r in rows for e in check(r, sections)]
    seen = Counter(re.sub(r"\W+", " ", r["question"].lower()).strip() for r in rows)
    problems += [f"duplicate question: {q!r}" for q, n in seen.items() if n > 1]
    if len(rows) != EXPECTED_TOTAL:
        problems.append(f"expected {EXPECTED_TOTAL} queries, found {len(rows)}")
    if problems:
        print("\n".join(problems), f"\n{len(problems)} problems. Nothing written.", file=sys.stderr)
        return 1
    assign_splits(rows)
    out = ROOT / "evals/dataset/queries.jsonl"
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    out.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(rows)} queries, {sum(len(r['key_facts']) for r in rows)} key facts")
    for key in ("domain", "expected_behavior", "difficulty", "persona", "split"):
        print(f"  {key}: {dict(Counter(r[key] for r in rows).most_common())}")
    used = {s for r in rows for s in r["source_sections"]}
    untested = [s.id for s in sections.values() if s.status == "current" and s.id not in used]
    print(f"  current sections never tested: {untested}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
