"""Load the policy corpus into sections. Standard library only."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Section:
    id: str  # for example "hr-01#3"
    doc_id: str
    doc_title: str
    heading: str
    text: str
    status: str
    audience: str
    effective: str


def load_sections(root: Path = ROOT / "corpus") -> dict[str, Section]:
    sections: dict[str, Section] = {}
    for path in sorted(root.glob("*/*.md")):
        _, front, body = path.read_text(encoding="utf-8").split("---\n", 2)
        meta = dict(line.split(": ", 1) for line in front.strip().splitlines())
        for number, heading, text in re.findall(
            r"^## (\d+)\. (.+?)\n(.*?)(?=^## |\Z)", body, re.M | re.S
        ):
            section = Section(
                id=f"{meta['id']}#{number}",
                doc_id=meta["id"],
                doc_title=meta["title"],
                heading=heading,
                text=text.strip(),
                status=meta["status"],
                audience=meta["audience"],
                effective=meta["effective"],
            )
            if section.id in sections:
                raise ValueError(f"duplicate section id {section.id}")
            sections[section.id] = section
    return sections
