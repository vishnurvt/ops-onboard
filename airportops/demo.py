# Synthetic fixtures use fixed times and deterministic identifiers so demos and test assertions
# are reproducible. Both airline source formats represent equivalent activity families while
# exercising different configuration contracts.

"""Deterministic synthetic fixtures for two independent customer contracts."""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from airportops.configuration import parse_config
from airportops.db import ROOT
from airportops.domain import CustomerConfig


# Serialize records to the chosen source format. CSV uses the union of source keys so optional
# fields and deliberate schema drift remain visible across the file.
def encode(rows: list[dict], source_format: str) -> bytes:
    if source_format == "json":
        return json.dumps(rows, indent=2).encode()
    output = io.StringIO(newline="")
    columns = list(dict.fromkeys(k for row in rows for k in row))
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode()


# Render a canonical fixture back into the customer's source column names, operation/status
# codes, and timestamp convention. Certification uses this same adapter-driven fixture
# generation to test a real parse/normalize round trip.
def source_record(config: CustomerConfig, canonical: dict) -> dict:
    data = dict(canonical)
    data["event_type"] = next(k for k, v in config.event_types.items() if v == data["event_type"])
    data["status"] = next(k for k, v in config.statuses.items() if v == data["status"])
    stamp = datetime.fromisoformat(data["occurred_at"])
    data["occurred_at"] = stamp.astimezone(ZoneInfo(config.timezone)).strftime(config.timestamp_format) if config.timestamp_format else stamp.isoformat().replace("+00:00", "Z")
    return {source: data.get(target, "") for target, source in config.mappings.items()}


# Build twelve flights with eight operational activities each, then place some consumers before
# dependencies. The problem dataset adds malformed values, unknown references/codes, duplicates,
# conflicts, and schema drift to test actual error paths.
def sample_rows(customer_id: str, dirty: bool = True) -> list[dict]:
    config = parse_config((ROOT / "configs" / f"{customer_id}.yaml").read_text(encoding="utf-8"))
    rows = []
    baseline = datetime(2026, 10, 20, 14, 0, tzinfo=timezone.utc)
    for i in range(12):
        flight = f"AL-{100+i}" if customer_id == "alpha" else f"B_{200+i:04d}"
        vehicle, mission, bag = f"TUG-{i+1:03d}", f"MSN-{i+1:04d}", f"001234{i:04d}"
        events = [
            ("flight_arrival", "arrived", {}),
            ("vehicle_status", "available", {"flight_id": "", "gate": ""}),
            ("gate_change", "changed", {"gate": f"B{i+10}"}),
            ("baggage_scan", "scanned", {}),
            ("mission_assigned", "assigned", {}),
            ("baggage_transfer", "delivered", {}),
            ("mission_completed", "completed", {}),
            ("flight_departure", "departed", {}),
        ]
        for j, (kind, status, overrides) in enumerate(events):
            canonical = {"event_id": f"EVT-{i*8+j+1:04d}", "event_type": kind, "occurred_at": (baseline + timedelta(minutes=i*15+j)).isoformat(), "status": status, "flight_id": flight, "gate": f"A{i+1}", "baggage_id": bag if "baggage" in kind else "", "vehicle_id": vehicle if kind in ("vehicle_status", "mission_assigned", "mission_completed", "baggage_transfer") else "", "mission_id": mission if "mission" in kind else ""}
            rows.append(source_record(config, canonical | overrides))
    # Deterministically place dependencies after their consumers.
    rows = rows[3:8] + rows[:3] + rows[8:]
    if dirty:
        # Copy a representative event and replace specific canonical fields using the customer's
        # configured source names. Each defect isolates a behavior while retaining a realistic
        # surrounding payload.
        def bad(event_id: str, **overrides):
            row = dict(rows[0])
            row[config.mappings["event_id"]] = event_id
            row.update({config.mappings[k]: v for k, v in overrides.items()})
            return row
        rows += [dict(rows[0]), bad("BAD-TIME", occurred_at="yesterday at noon"), bad("", baggage_id=""), bad("PENDING-FLIGHT", flight_id="ZZ999"), bad("BAD-STATUS", status="MYSTERY"), bad("BAD-TYPE", event_type="NEW_OPERATION")]
        conflict = dict(rows[0])
        conflict[config.mappings["gate"]] = "C99"
        rows.append(conflict)
        # CSV header drift affects the batch; JSON drift affects a subset.
        rows[-1]["vendor_revision"] = "v2"
    return rows


# Write clean, problematic, recovery, unfamiliar-field, and alternate-gate fixtures. Stable
# event IDs allow recovery tests to link corrected retries to earlier evidence and demonstrate
# immutable conflicts.
def generate(directory: Path | None = None) -> list[Path]:
    directory = directory or ROOT / "samples"
    directory.mkdir(exist_ok=True)
    paths = []
    for customer_id, ext in (("alpha", "json"), ("bravo", "csv")):
        for dirty in (True, False):
            path = directory / f"{customer_id}_{'operations' if dirty else 'clean'}.{ext}"
            path.write_bytes(encode(sample_rows(customer_id, dirty), ext))
            paths.append(path)
        config = parse_config((ROOT / "configs" / f"{customer_id}.yaml").read_text(encoding="utf-8"))
        clean = sample_rows(customer_id, False)
        recovery = []
        for event_id in ("BAD-TIME", "BAD-STATUS", "BAD-TYPE", "FIXED-MISSING-ID"):
            recovery.append(dict(clean[0]) | {config.mappings["event_id"]: event_id})
        flight = next(row for row in clean if row[config.mappings["event_type"]] in [k for k, v in config.event_types.items() if v == "flight_arrival"])
        recovery.append(dict(flight) | {config.mappings["event_id"]: "DEPENDENCY-ZZ999", config.mappings["flight_id"]: "ZZ999"})
        recovery_path = directory / f"{customer_id}_recovery.{ext}"
        recovery_path.write_bytes(encode(recovery, ext))
        paths.append(recovery_path)
    unfamiliar = [{"message_id": f"EV-{i:03d}", "activity": "BSC", "event_ts": "2026-10-20T14:03:00Z", "fltNum": "AL100", "bag_ref": f"001234{i:04d}", "stand_code": "A12", "state_code": "SC", "reference": f"AL{100+i}", "alternate_flight": f"AL{100+i}"} for i in range(8)]
    path = directory / "unfamiliar.json"
    path.write_bytes(encode(unfamiliar, "json"))
    paths.append(path)
    mapping_row = next(row for row in sample_rows("alpha", False) if row["eventType"] == "FlightArrived")
    mapping_row.update(eventId="MAPPING-DEMO-1", alternateGate="C21")
    for number in (1, 2):
        mapping_row["eventId"] = f"MAPPING-DEMO-{number}"
        path = directory / f"alpha_mapping_v{number}.json"
        path.write_bytes(encode([mapping_row], "json"))
        paths.append(path)
    return paths
