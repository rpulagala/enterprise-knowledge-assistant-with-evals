"""Measure how hard the dataset is for plain keyword search (BM25). No model and no key needed.

This is a health check on the dataset, not a score for the assistant.
If keyword search already finds everything, the dataset cannot show that better retrieval helps.
It reads the dev split only, so nothing is tuned against the test split.
"""
from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict

from corpus import ROOT, Section, load_sections

STOP = set("a an and are as at be been but by can did do does for from get had has have how i if im in is it "
           "its ive me my need of on or our so that the their them there they this to up was we what when where "
           "which who will with would you your".split())


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower().replace("'", ""))
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in words if w not in STOP]


class BM25:
    def __init__(self, sections: list[Section], k1: float = 1.5, b: float = 0.75) -> None:
        self.ids = [s.id for s in sections]
        self.docs = [Counter(tokens(f"{s.doc_title} {s.heading} {s.text}")) for s in sections]
        self.k1, self.b = k1, b
        self.avg = sum(d.total() for d in self.docs) / len(self.docs)
        self.df = Counter(t for d in self.docs for t in d)

    def search(self, query: str, k: int) -> list[str]:
        scored = []
        for sid, doc in zip(self.ids, self.docs):
            score = 0.0
            for t in tokens(query):
                if tf := doc[t]:
                    idf = math.log(1 + (len(self.docs) - self.df[t] + 0.5) / (self.df[t] + 0.5))
                    score += idf * tf * (self.k1 + 1) / (tf + self.k1 * (1 - self.b + self.b * doc.total() / self.avg))
            scored.append((-score, sid))
        return [sid for _, sid in sorted(scored)[:k]]


def recall(rows: list[dict], index: BM25, k: int) -> float:
    """Share of queries for which every needed section is in the top k."""
    hits = sum(set(r["source_sections"]) <= set(index.search(r["question"], k)) for r in rows)
    return hits / len(rows)


def main() -> None:
    sections = list(load_sections().values())
    lines = (ROOT / "evals/dataset/queries.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [r for r in map(json.loads, lines) if r["split"] == "dev" and r["expected_behavior"] == "answer"]
    everything = BM25(sections)
    filtered = BM25([s for s in sections if s.status == "current" and s.audience == "all_employees"])

    print(f"{len(rows)} answerable dev queries, {len(sections)} sections")
    print("all needed sections retrieved, keyword search only:")
    for k in (1, 3, 5, 10):
        print(f"  top {k:>2}: no filter {recall(rows, everything, k):6.1%}   "
              f"current and permitted only {recall(rows, filtered, k):6.1%}")
    by_level = defaultdict(list)
    for r in rows:
        by_level[r["difficulty"]].append(r)
    for level in ("easy", "medium", "hard"):
        group = by_level[level]
        print(f"  {level:<6} top 5: {recall(group, filtered, 5):6.1%} of {len(group)}")

    hits = [everything.search(r["question"], 5) for r in rows]
    stale = sum(any(s.startswith("hr-04-v1") for s in top) for top in hits)
    restricted = sum(any(s.startswith("hr-09") for s in top) for top in hits)
    print(f"without a filter, top 5 includes the superseded policy for {stale} queries "
          f"and the restricted pay bands for {restricted}")


if __name__ == "__main__":
    main()
