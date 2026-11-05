# Schema discovery is deterministic and offline. Names, curated synonyms, scalar types, and
# sample patterns produce explainable rankings. Suggestions never approve configuration; the
# engineer reviews them in the UI before import.

"""Explainable name + type + value-pattern ranking, without external inference."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

import pandas as pd
from rapidfuzz.fuzz import ratio

from airportops.domain import BASE_FIELDS, CANONICAL_FIELDS

# The synonym catalog is domain knowledge, not a customer-specific adapter.
# Customer aliases can add vocabulary without changing the ranking algorithm.
SYNONYMS = {
    "event_id": ["eventId", "record_key", "event_key", "message_id", "record_id"],
    "event_type": ["eventType", "op_code", "operation", "activity", "event_kind"],
    "occurred_at": ["eventTime", "local_time", "timestamp", "scan_time", "recorded_at", "event_ts", "time_stamp"],
    "flight_id": ["fltNum", "flight_no", "flightNumber", "flight", "flt_id"],
    "gate": ["gateCode", "stand", "gate_id", "stand_code"],
    "baggage_id": ["bagTag", "luggage_ref", "bag_id", "baggage_tag", "bag_ref"],
    "vehicle_id": ["vehicleId", "tug_ref", "tractor_id", "vehicle_ref"],
    "mission_id": ["missionId", "task_ref", "job_id", "mission_ref"],
    "status": ["operationalStatus", "state_cd", "state", "status_code", "state_code"],
}


# Remove case and separators for name comparisons. This makes flightNumber and flight_number
# comparable without changing source payload keys.
def key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.lower())


# Recognize ISO timestamps and the representative local-time shape for profiling. A shape match
# is evidence only; the configured parser later validates calendar correctness and timezone
# policy.
def looks_like_timestamp(value: str) -> bool:
    try:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return True
    except ValueError:
        return bool(re.fullmatch(r"\d{2}/\d{2}/\d{4} \d{2}:\d{2}:\d{2}", value))


# Measure the fraction of sampled strings matching a target's representative patterns. The
# result supports a heuristic score; it is not a statistical probability or a substitute for
# canonical validation.
def value_support(target: str, values: list[str]) -> float:
    if not values:
        return 0
    patterns = {
        "flight_id": r"(?:[A-Z]{2,3}[ -]?\d{2,5}|B_\d{3,5})",
        "gate": r"[A-Z]\d{1,3}",
        "baggage_id": r"(?:\d{10}|BAG[-_]\d+)",
        "vehicle_id": r"(?:TUG|VEH|TRACTOR)[-_]?\d+",
        "mission_id": r"(?:MSN|TASK|MISSION)[-_]?\d+",
        "event_id": r"(?:EVT|EV|REC)[-_]\d+",
    }
    if target == "occurred_at":
        return sum(looks_like_timestamp(v) for v in values) / len(values)
    if target in patterns:
        return sum(bool(re.fullmatch(patterns[target], v.upper())) for v in values) / len(values)
    if target == "status":
        statuses = {"AR", "DP", "GC", "SC", "DL", "AV", "AS", "CO", "ARRIVED", "DEPARTED", "AVAILABLE", "SCANNED", "COMPLETED", "ASSIGNED", "DELIVERED", "CHANGED"}
        return sum(v.upper() in statuses for v in values) / len(values)
    return 0


# Describe source fields and rank three canonical candidates per field. Name evidence
# contributes 70 points for an exact alias or up to 50 for fuzzy similarity; patterns add up to
# 20 and string compatibility adds 10. Weak margins and competing columns are flagged for human
# review.
def profile(rows: list[Any], aliases: dict[str, list[str]] | None = None) -> dict:
    objects = [row for row in rows if isinstance(row, dict) and None not in row]
    fields = sorted({str(field) for row in objects for field in row})
    summaries, suggestions = [], []
    for field in fields:
        raw_values = [row.get(field) for row in objects]
        present = [v for v in raw_values if v is not None and v != ""]
        samples = list(dict.fromkeys(str(v)[:100] for v in present))[:5]
        # Cap pattern evidence at 100 string values per field to keep discovery light.
        # Missingness and distinct-value summaries still describe all object rows.
        strings = [v for v in present if isinstance(v, str)][:100]
        types = sorted({type(v).__name__ for v in present})
        inferred = "empty" if not present else ("timestamp-like" if strings and all(looks_like_timestamp(v) for v in strings) else "/".join(types))
        unique = len({str(v) for v in present})
        summaries.append({"source_field": field, "inferred_type": inferred, "missing_pct": round(100 * (len(raw_values) - len(present)) / max(1, len(raw_values)), 1), "unique_values": unique, "samples": " · ".join(samples)})
        ranked = []
        for target in CANONICAL_FIELDS:
            names = [target] + SYNONYMS[target] + (aliases or {}).get(target, [])
            exact = key(field) in {key(name) for name in names}
            similarity = max(ratio(key(field), key(name)) for name in names)
            pattern = value_support(target, strings)
            compatible = len(strings) == len(present) and bool(present)
            # Evidence weights are visible and deterministic: name recognition leads,
            # with value patterns and type compatibility supporting the suggestion.
            score = min(100, (70 if exact else 0.5 * similarity) + 20 * pattern + (10 if compatible else 0))
            evidence = ["Exact normalized name/alias" if exact else f"Name similarity {similarity:.0f}/100"]
            if pattern:
                evidence.append(f"{pattern:.0%} of sampled values match {target} patterns")
            evidence.append("String scalar type is compatible" if compatible else "Empty or incompatible values require review")
            ranked.append({"canonical_field": target, "score": round(score, 1), "explanation": "; ".join(evidence)})
        ranked.sort(key=lambda x: (-x["score"], x["canonical_field"]))
        top = ranked[0]
        warnings = []
        # A strong top score alone does not resolve ambiguity: a close runner-up
        # or another source column claiming the same target still requires review.
        if top["score"] < 70:
            warnings.append("Weak evidence: choose a field or leave unmapped")
        if top["score"] - ranked[1]["score"] < 12:
            warnings.append("Ambiguous: multiple candidates have similar evidence")
        if not all(isinstance(v, str) for v in present) or not present:
            warnings.append("Canonical fields require nonempty string scalars")
        suggestions.append({"source_field": field, "candidates": ranked[:3], "warnings": warnings})
    # Mapping is one-to-one: flag two source columns competing for the same target.
    proposed: dict[str, list[str]] = {}
    for suggestion in suggestions:
        proposed.setdefault(suggestion["candidates"][0]["canonical_field"], []).append(suggestion["source_field"])
    for suggestion in suggestions:
        competing = proposed[suggestion["candidates"][0]["canonical_field"]]
        if len(competing) > 1:
            suggestion["warnings"].append(f"Competing source columns: {', '.join(competing)}; select only one")
    frame = pd.DataFrame(objects)
    duplicate_rows = int(frame.astype(str).duplicated().sum()) if not frame.empty else 0
    return {"records": len(rows), "object_records": len(objects), "malformed_records": len(rows) - len(objects), "fields": summaries, "suggestions": suggestions, "exact_duplicate_rows": duplicate_rows, "required_base_fields": sorted(BASE_FIELDS), "notice": "Scores are deterministic heuristic rankings, not probabilities. No mappings are applied until explicitly approved."}
