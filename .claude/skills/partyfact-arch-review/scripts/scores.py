#!/usr/bin/env python3
"""Read the scores out of a PartyFact architecture review report, and optionally compare two.

Usage:
    scores.py <report.md>
    scores.py <new.md> --compare <old.md>

Headings follow references/review-brief.md:
    **Overall: 6.5 / 10.**
    ## 1. End-user delight: 6.5 / 10
Exits 1 when the overall score or any of the three lenses is missing.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

OVERALL = re.compile(r"^\*\*Overall:\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*10", re.MULTILINE)
LENS = re.compile(r"^##\s*([123])\.\s*([^:\n]+):\s*([0-9]+(?:\.[0-9]+)?)\s*/\s*10", re.MULTILINE)


def read_scores(path: str) -> dict[str, float]:
    text = Path(path).read_text(encoding="utf-8")
    scores: dict[str, float] = {}
    if m := OVERALL.search(text):
        scores["Overall"] = float(m.group(1))
    for _, name, score in LENS.findall(text):
        scores[name.strip()] = float(score)
    return scores


def main(argv: list[str]) -> int:
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 0
    new = read_scores(argv[0])
    old = read_scores(argv[2]) if len(argv) >= 3 and argv[1] == "--compare" else {}
    if "Overall" not in new or len(new) < 4:
        print(f"Could not find the overall score and all three lenses in {argv[0]}: {new}")
        return 1
    width = max(len(k) for k in new)
    for name, score in new.items():
        if name in old:
            delta = score - old[name]
            sign = "+" if delta > 0 else ""
            print(f"{name:<{width}}  {old[name]:>4} -> {score:<4} ({sign}{delta:.1f})")
        else:
            print(f"{name:<{width}}  {score}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
