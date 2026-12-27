# Preparation connects file discovery to the guided UI without writing operational state. Labels
# explain canonical concepts; outcome names translate storage terminology into user-facing
# results. A draft remains local until explicit approval.

"""UI-independent preparation for the guided import workflow."""
from __future__ import annotations

import re

from ops_onboard.domain import CustomerConfig, digest
from ops_onboard.ingestion import parse_source
from ops_onboard.matching import profile, propose

LABELS = {"event_id": "Event identifier", "event_type": "Type of activity", "occurred_at": "Time of activity", "status": "Activity status", "flight_id": "Flight identifier", "gate": "Gate", "baggage_id": "Baggage identifier", "vehicle_id": "Vehicle identifier", "mission_id": "Mission identifier"}
HELP = {"event_id": "A unique ID for each event. Repeated IDs are checked for duplicates or conflicts.", "event_type": "The column describing what happened, such as a flight arrival or baggage scan.", "occurred_at": "When the activity happened. Review the time format below.", "status": "The activity's state, such as arrived, scanned, or completed.", "flight_id": "Connects baggage and missions to a flight.", "gate": "A terminal letter and gate number, such as A12.", "baggage_id": "The bag tag or luggage reference. Leading zeros are preserved.", "vehicle_id": "Connects transfers and missions to a vehicle status record.", "mission_id": "Connects a mission completion to its assignment."}
OUTCOMES = {"accepted": "Imported", "duplicate": "Already imported", "rejected": "Needs correction", "unresolved": "Waiting for related records", "conflict": "Conflicting versions", "superseded": "Replaced by a corrected retry"}


# Generate a bounded customer ID from the entered name. The UI and transactional service check
# collisions; the hash fallback handles names without ASCII identifier characters.
def customer_slug(name: str) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:28]
    return "airline-" + (stem or digest(name)[:8])


# Parse and profile the selected bytes once, preserving original content for import. Keep
# existing approved mappings and suggest unclaimed targets only with sufficient name evidence.
# Bind widget state to customer, filename and content so same-named replacement files cannot
# inherit unrelated choices.
def prepare(content: bytes, filename: str, customer_id: str, config: CustomerConfig | None = None) -> dict:
    ext = filename.rsplit(".", 1)[-1].lower()
    rows = parse_source(content, ext)
    report = profile(rows, config.aliases if config else None)
    fields = [f["source_field"] for f in report["fields"]]
    mappings = propose(report, config.mappings if config else None)
    return {"key": digest([customer_id, filename, content.hex()])[:16], "customer_id": customer_id, "filename": filename, "content": content, "format": ext, "rows": rows, "profile": report, "fields": fields, "mappings": mappings}
