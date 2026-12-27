"""Measure field-mapping suggestions against labelled feeds.

A wrong suggestion that looks confident costs more than a missing one, because a reviewer is
likely to accept it. So alongside accuracy this reports how often a pre-filled mapping is right.
"""
from __future__ import annotations

from pathlib import Path

import yaml

from ops_onboard.db import ROOT
from ops_onboard.domain import CANONICAL_FIELDS
from ops_onboard.matching import profile, propose

FEEDS = ROOT / "evals" / "mapping_feeds.yaml"


def evaluate(split: str, path: Path = FEEDS) -> dict:
    # BaseLoader keeps every value as text, the way CSV and JSON feeds deliver identifiers and times.
    feeds = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)[split]  # noqa: S506 - builds only strings, lists and dicts
    counts = {"fields": 0, "first": 0, "top3": 0, "prefilled": 0, "prefilled_right": 0}
    mistakes = []
    for feed, columns in feeds.items():
        size = max(len(values) - 1 for values in columns.values())
        rows = [{name: values[i + 1] for name, values in columns.items()} for i in range(size)]
        report = profile(rows)
        proposed = propose(report)
        ranked = {s["source_field"]: [c["canonical_field"] for c in s["candidates"]] for s in report["suggestions"]}
        for column, (expected, *_) in columns.items():
            if expected != "null":
                counts["fields"] += 1
                counts["first"] += ranked[column][0] == expected
                counts["top3"] += expected in ranked[column]
        for target in CANONICAL_FIELDS:
            source = proposed.get(target)
            correct = next((name for name, values in columns.items() if values[0] == target), None)
            if source:
                counts["prefilled"] += 1
                counts["prefilled_right"] += source == correct
            if source != correct:
                mistakes.append({"feed": feed, "field": target, "expected": correct, "suggested": source})
    return {
        "split": split,
        "feeds": len(feeds),
        "fields": counts["fields"],
        "first_choice_correct": round(counts["first"] / counts["fields"], 3),
        "in_top_three": round(counts["top3"] / counts["fields"], 3),
        "prefilled_coverage": round(counts["prefilled_right"] / counts["fields"], 3),
        "prefilled_precision": round(counts["prefilled_right"] / max(1, counts["prefilled"]), 3),
        "mistakes": mistakes,
    }
