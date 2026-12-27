# This is the shared processing engine for every airline. Parsing checks the file boundary;
# normalization applies approved configuration; canonical validation checks each record; tenant-
# scoped reference resolution and storage decide final outcomes. The caller owns the surrounding
# transaction.

"""The single ingestion pipeline used by every customer, API, UI and certification."""
from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ops_onboard.configuration import get_config
from ops_onboard.db import Event, Issue, Record, Run
from ops_onboard.diagnostics import Finding
from ops_onboard.domain import CanonicalEvent, CustomerConfig, digest

MAX_BYTES = 5 * 1024 * 1024
# Bound synchronous work at both the transport and record-count boundaries.
# Large histories can grow on disk, but an individual import stays reviewable.
MAX_RECORDS = 10000


# Accept bounded UTF-8 JSON or CSV and return source rows without losing their payloads.
# Entirely unreadable files fail before a run exists; malformed individual JSON entries and CSV
# rows are left for record-level diagnostics. The limits keep synchronous local processing
# predictable.
def reject_constant(name: str):
    # NaN and Infinity are not JSON, and PostgreSQL refuses to store them.
    raise ValueError(f"Cannot parse JSON: {name} is not a valid JSON value")


def parse_source(content: bytes, source_format: str) -> list[Any]:
    if len(content) > MAX_BYTES:
        raise ValueError("Source exceeds the 5 MB limit")
    try:
        text = content.decode("utf-8-sig")
        if source_format == "json":
            rows = json.loads(text, parse_constant=reject_constant)
            if isinstance(rows, dict):
                rows = rows.get("events", [rows])
            if not isinstance(rows, list):
                raise ValueError("JSON must be an event array, object, or {events: [...]} envelope")
        elif source_format == "csv":
            reader = csv.DictReader(io.StringIO(text), strict=True)
            if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)) or any(not h.strip() for h in reader.fieldnames):
                raise ValueError("CSV requires unique, nonempty headers")
            rows = list(reader)
        else:
            raise ValueError("Only JSON and CSV inputs are supported")
    except (UnicodeError, json.JSONDecodeError, csv.Error) as exc:
        raise ValueError(f"Cannot parse {source_format.upper()}: {exc}") from exc
    if not rows:
        raise ValueError("The source contains no records")
    if len(rows) > MAX_RECORDS:
        raise ValueError("Source exceeds the 10,000 record limit")
    return rows


# Interpret offsets directly, or attach the configured timezone only when local times are
# allowed. Round-tripping through UTC detects daylight-saving gaps; comparing fold offsets
# detects ambiguous times. Both are rejected rather than guessed.
def normalize_timestamp(raw: str, config: CustomerConfig) -> str:
    stamp = datetime.strptime(raw, config.timestamp_format) if config.timestamp_format else datetime.fromisoformat(raw.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        if config.require_timezone:
            raise ValueError("An explicit timezone offset is required by this customer")
        zone = ZoneInfo(config.timezone)
        first, second = stamp.replace(tzinfo=zone, fold=0), stamp.replace(tzinfo=zone, fold=1)
        # Reject DST gaps and folds rather than choosing a silent interpretation.
        if first.astimezone(UTC).astimezone(zone).replace(tzinfo=None) != stamp:
            raise ValueError("Nonexistent local time during daylight saving transition")
        if first.utcoffset() != second.utcoffset():
            raise ValueError("Ambiguous local time; provide an explicit offset")
        stamp = first
    return stamp.astimezone(UTC).isoformat()


# JSON can carry NUL characters and unpaired surrogates that a database text column cannot hold.
# One such value must reject its own row, never the batch around it.
def storable(value: str) -> bool:
    return printable(value) == value


def printable(value: str) -> str:
    return value.replace("\x00", "\ufffd").encode("utf-8", "replace").decode("utf-8")


# Convert one source record without touching the database. Approved column mappings and aliases
# select string scalars; explicit dictionaries translate codes; timestamp and identifier rules
# normalize values. Return findings instead of throwing row-level failures so good records in
# the same batch can continue.
def normalize(raw: Any, config: CustomerConfig) -> tuple[dict | None, list[Finding]]:
    if not isinstance(raw, dict) or None in raw:
        return None, [Finding("MALFORMED_RECORD", "Expected an object with the declared source columns")]
    # Aliases are fallback source names, not fuzzy guesses. Matching suggestions
    # become operational rules only after the engineer has approved configuration.
    values: dict[str, Any] = {}
    findings: list[Finding] = []
    for target, source in config.mappings.items():
        value = raw.get(source)
        if value in (None, ""):
            value = next((raw.get(a) for a in config.aliases.get(target, []) if raw.get(a) not in (None, "")), None)
        if value is None or value == "":
            continue
        if not isinstance(value, str):
            findings.append(Finding("INVALID_DATA_TYPE", f"{source} must be a string, received {type(value).__name__}", [source]))
            continue
        if not storable(value):
            findings.append(Finding("INVALID_DATA_TYPE", f"{source} contains characters that cannot be stored as text", [source]))
            continue
        if value.strip():
            values[target] = value.strip()
    for required in ("event_id", "event_type", "occurred_at", "status"):
        if required not in values:
            findings.append(Finding("MISSING_REQUIRED_FIELD", f"Missing {required}", [config.mappings.get(required, required)]))
    if findings:
        return None, findings
    # Case-sensitive source dictionaries make the approved semantics explicit.
    # An unfamiliar code must produce a diagnostic instead of being guessed.
    source_type = values["event_type"]
    values["event_type"] = config.event_types.get(source_type)
    if values["event_type"] is None:
        findings.append(Finding("UNKNOWN_EVENT_TYPE", f"No approved event type translation for {source_type!r}", [config.mappings["event_type"]]))
    source_status = values["status"]
    values["status"] = config.statuses.get(source_status)
    if values["status"] is None:
        findings.append(Finding("UNKNOWN_STATUS", f"No approved status translation for {source_status!r}", [config.mappings["status"]]))
    try:
        values["occurred_at"] = normalize_timestamp(values["occurred_at"], config)
    except (ValueError, OverflowError) as exc:
        findings.append(Finding("INVALID_TIMESTAMP", str(exc), [config.mappings["occurred_at"]]))
    # Normalize identifier casing while preserving strings and leading zeros.
    # Only flight IDs receive configured regex cleanup; other IDs retain punctuation.
    for field in ("flight_id", "gate", "vehicle_id", "baggage_id", "mission_id"):
        if field in values:
            values[field] = values[field].upper()
    if values.get("flight_id"):
        for rewrite in config.flight_rewrites:
            values["flight_id"] = re.sub(rewrite.pattern, rewrite.replacement, values["flight_id"])
    if findings:
        return None, findings
    try:
        return CanonicalEvent.model_validate(values).model_dump(mode="json"), []
    except ValidationError as exc:
        return None, [Finding("INVALID_FIELD_COMBINATION", error["msg"], [config.mappings.get(str(error["loc"][0]), str(error["loc"][0]))] if error["loc"] else list(config.mappings.values())) for error in exc.errors()]


# Attach a structured finding to its customer, run, and optional source record. File-level setup
# or schema-drift findings have no single affected record.
def add_issue(session: Session, run: Run, record: Record | None, finding: Finding) -> None:
    details = finding.diagnostic()
    details["message"] = printable(details["message"])
    session.add(Issue(customer_id=run.customer_id, run_id=run.id, record_id=record.id if record else None, **details))


# Build flight, vehicle, and assigned-mission lookup sets using only this customer's accepted
# events. Flights come from arrival/departure events; identifiers appearing on baggage rows do
# not establish their own dependencies.
def references(session: Session, customer_id: str) -> tuple[set, set, set]:
    def distinct(column, *kinds: str) -> set:
        return set(session.scalars(select(column).where(Event.customer_id == customer_id, Event.event_type.in_(kinds)).distinct()))

    return (
        distinct(Event.flight_id, "flight_arrival", "flight_departure"),
        distinct(Event.vehicle_id, "vehicle_status"),
        distinct(Event.mission_id, "mission_assigned"),
    )


# Check whether a valid event's dependencies have been established. Missing references are
# recoverable warnings with unresolved record outcomes; those outcomes still block readiness.
# Optional enforcement is explicit and is itself assessed by readiness.
def missing_references(data: dict, known: tuple[set, set, set], strict: bool) -> list[Finding]:
    if not strict:
        return []
    flights, vehicles, missions = known
    missing = []
    if data.get("flight_id") and data["event_type"] not in ("flight_arrival", "flight_departure") and data["flight_id"] not in flights:
        missing.append(Finding("UNKNOWN_FLIGHT_REFERENCE", f"Flight {data['flight_id']} has no accepted flight event", ["flight_id"], "warning"))
    if data.get("vehicle_id") and data["event_type"] != "vehicle_status" and data["vehicle_id"] not in vehicles:
        missing.append(Finding("UNKNOWN_VEHICLE_REFERENCE", f"Vehicle {data['vehicle_id']} has no accepted status event", ["vehicle_id"], "warning"))
    if data["event_type"] == "mission_completed" and data["mission_id"] not in missions:
        missing.append(Finding("UNKNOWN_MISSION_REFERENCE", f"Mission {data['mission_id']} has no accepted assignment", ["mission_id"], "warning"))
    return missing


# Keep each IN list well under the bound-parameter limits of both supported databases.
def chunks(values: Iterable[Any], size: int = 500) -> Iterator[list[Any]]:
    items = list(values)
    for start in range(0, len(items), size):
        yield items[start:start + size]


# Everything a batch needs to know about accepted history, read once and then kept current as the
# batch adds events. Looking this up per record made import time grow with the square of history.
class Inventory:
    def __init__(self, session: Session, customer_id: str, records: list[Record]):
        self.session = session
        self.customer_id = customer_id
        self.known = references(session, customer_id)
        self.established: tuple[set, set, set] = (set(), set(), set())
        self.hashes: dict[str, str] = {}
        for ids in chunks({r.normalized["event_id"] for r in records}):
            rows = session.execute(select(Event.event_id, Event.canonical_hash).where(Event.customer_id == customer_id, Event.event_id.in_(ids)))
            self.hashes.update(tuple(row) for row in rows)

    def missing(self, data: dict, strict: bool) -> list[Finding]:
        return missing_references(data, self.known, strict)

    # Same event ID and content is a duplicate; same ID with different content is a conflict.
    # Accepted rows are never overwritten.
    def store(self, record: Record) -> str:
        data, content_hash = record.normalized, digest(record.normalized)
        existing = self.hashes.get(data["event_id"])
        if existing:
            return "duplicate" if existing == content_hash else "conflict"
        self.session.add(Event(customer_id=self.customer_id, event_id=data["event_id"], event_type=data["event_type"], occurred_at=data["occurred_at"], flight_id=data.get("flight_id"), vehicle_id=data.get("vehicle_id"), mission_id=data.get("mission_id"), normalized=data, canonical_hash=content_hash, source_hash=digest(record.payload), record_id=record.id))
        self.hashes[data["event_id"]] = content_hash
        flights, vehicles, missions = self.established
        if data["event_type"] in ("flight_arrival", "flight_departure"):
            flights.add(data["flight_id"])
        elif data["event_type"] == "vehicle_status":
            vehicles.add(data["vehicle_id"])
        elif data["event_type"] == "mission_assigned":
            missions.add(data["mission_id"])
        return "accepted"

    # References accepted during a pass only count from the next pass. When two rows share an event
    # ID, which one is accepted then depends on dependency depth, not on where the rows sit.
    def next_pass(self) -> None:
        for known, established in zip(self.known, self.established, strict=True):
            known |= established
            established.clear()


# A corrected retry resolves the earlier rejection or reference issue for the same source ID.
# Conflicts stay open because a retry does not settle which version was right.
def resolve_earlier_attempts(session: Session, run: Run, source_ids: set[str]) -> None:
    for ids in chunks(source_ids):
        prior = select(Record.id).where(Record.customer_id == run.customer_id, Record.source_event_id.in_(ids))
        for issue in session.scalars(select(Issue).where(Issue.customer_id == run.customer_id, Issue.record_id.in_(prior), Issue.state == "open", Issue.category != "CONFLICTING_EVENT_ID")):
            issue.state, issue.resolution = "resolved", f"Corrected/accepted retry in run {run.id}"
        for record in session.scalars(select(Record).where(Record.customer_id == run.customer_id, Record.source_event_id.in_(ids), Record.outcome == "unresolved")):
            record.outcome = "superseded"


# Process one uploaded file under the approved setup. The service commits the whole operation.
def ingest(session: Session, customer_id: str, content: bytes, filename: str) -> Run:
    config, _ = get_config(session, customer_id)
    rows = parse_source(content, config.source_format)
    return ingest_rows(session, customer_id, rows, filename, digest(content.decode("utf-8-sig")))


# Process parsed rows from a file or an API push. Persist every source attempt, reject individual
# bad rows, and repeatedly accept records whose dependencies are satisfied. Stop when no progress
# is possible, retaining the remaining records for later recovery.
def ingest_rows(session: Session, customer_id: str, rows: list[Any], filename: str, source_hash: str) -> Run:
    config, version = get_config(session, customer_id)
    run = Run(customer_id=customer_id, filename=printable(filename)[:200], source_hash=source_hash, config_version=version, config_snapshot=config.model_dump(mode="json"), total=len(rows), accepted=0, rejected=0, unresolved=0, duplicates=0, conflicts=0)
    session.add(run)
    session.flush()
    for field in config.coverage()["missing"]:
        add_issue(session, run, None, Finding("CONFIG_MAPPING_MISSING", f"No mapping for {field}", [field]))
    # Extra source fields are retained in payloads and reported once per file.
    # They are a contract-review warning rather than automatic rejection of good rows.
    declared = set(config.mappings.values()) | {a for aliases in config.aliases.values() for a in aliases}
    extras = sorted({str(k) for raw in rows if isinstance(raw, dict) for k in raw if k is not None and k not in declared})
    if extras:
        add_issue(session, run, None, Finding("SCHEMA_DRIFT", f"Unmapped source fields: {', '.join(extras)}", extras, "warning"))
    # Store every source attempt before deciding whether it can be accepted.
    # This is why failed, duplicate and conflicting records remain traceable.
    attempts: list[tuple[Record, list[Finding]]] = []
    for number, raw in enumerate(rows, 1):
        data, findings = normalize(raw, config)
        if config.source_format == "csv" and isinstance(raw, dict) and any(v is None for v in raw.values()):
            data, findings = None, [Finding("MALFORMED_RECORD", "CSV row contains fewer columns than its header")]
        candidate_id = raw.get(config.mappings["event_id"]) if isinstance(raw, dict) else None
        source_id = printable(str(candidate_id)).strip()[:160] if candidate_id is not None else None
        attempts.append((Record(customer_id=customer_id, run_id=run.id, row_number=number, source_event_id=source_id, payload=raw, normalized=data, outcome="rejected" if findings else "pending"), findings))
    session.add_all(record for record, _ in attempts)
    session.flush()
    for record, findings in attempts:
        for finding in findings:
            add_issue(session, run, record, finding)
        run.rejected += bool(findings)
    # Fixed-point processing accepts dependencies wherever they appear in the batch.
    pending = [record for record, findings in attempts if not findings]
    inventory = Inventory(session, customer_id, pending)
    settled: set[str] = set()
    while pending:
        waiting = []
        for record in pending:
            if record.normalized["event_id"] not in inventory.hashes and inventory.missing(record.normalized, config.strict_references):
                waiting.append(record)
                continue
            record.outcome = inventory.store(record)
            if record.outcome == "accepted":
                run.accepted += 1
            elif record.outcome == "duplicate":
                run.duplicates += 1
            else:
                run.conflicts += 1
                add_issue(session, run, record, Finding("CONFLICTING_EVENT_ID", f"Event {record.normalized['event_id']} differs from immutable accepted history", [config.mappings["event_id"]]))
            if record.outcome in ("accepted", "duplicate") and record.source_event_id:
                settled.add(record.source_event_id)
        # No accepted dependency was added in this pass: another pass cannot help.
        # Breaking here guarantees termination even when references never arrive.
        if len(waiting) == len(pending):
            break
        pending = waiting
        inventory.next_pass()
    session.flush()
    resolve_earlier_attempts(session, run, settled)
    for record in pending:
        record.outcome = "unresolved"
        run.unresolved += 1
        for finding in inventory.missing(record.normalized, config.strict_references):
            finding.fields = [config.mappings.get(field, field) for field in finding.fields]
            add_issue(session, run, record, finding)
    session.flush()
    return run


# Revisit normalized unresolved records after related sources arrive. Each record retains its
# original run's policy so a later setup edit does not silently reinterpret it. Repeat
# dependency passes, resolve associated warnings, and preserve historical run counters.
def reconcile(session: Session, customer_id: str) -> dict:
    """Replay only normalized pending records under their original run's policy."""
    get_config(session, customer_id)
    records = list(session.scalars(select(Record).where(Record.customer_id == customer_id, Record.outcome == "unresolved").order_by(Record.id)))
    runs = {run.id: run for run in session.scalars(select(Run).where(Run.id.in_(select(Record.run_id).where(Record.customer_id == customer_id, Record.outcome == "unresolved"))))}
    policies = {run.id: CustomerConfig.model_validate(run.config_snapshot) for run in runs.values()}
    result = {"accepted": 0, "duplicates": 0, "conflicts": 0, "remaining": 0}
    counter = {"accepted": "accepted", "duplicate": "duplicates", "conflict": "conflicts"}
    inventory = Inventory(session, customer_id, records)
    recovered: dict[int, str] = {}
    while records:
        waiting = []
        for record in records:
            config = policies[record.run_id]
            if inventory.missing(record.normalized, config.strict_references):
                waiting.append(record)
                continue
            record.outcome = recovered[record.id] = inventory.store(record)
            # Run counters describe the original ingestion; recovery lives in record outcomes.
            result[counter[record.outcome]] += 1
        if len(waiting) == len(records):
            break
        records = waiting
        inventory.next_pass()
    for ids in chunks(recovered):
        for issue in session.scalars(select(Issue).where(Issue.customer_id == customer_id, Issue.record_id.in_(ids), Issue.state == "open")):
            issue.state, issue.resolution = "resolved", f"Dependency reconciliation: {recovered[issue.record_id]}"
        for record in session.scalars(select(Record).where(Record.id.in_(ids), Record.outcome == "conflict")):
            add_issue(session, runs[record.run_id], record, Finding("CONFLICTING_EVENT_ID", "Recovered record conflicts with accepted history", [policies[record.run_id].mappings["event_id"]]))
    result["remaining"] = len(records)
    session.flush()
    return result


# Expose a deliberate report projection rather than serializing ORM internals. The full setup
# snapshot and original payloads remain available through the trace/history interface.
def run_dict(run: Run) -> dict:
    return {field: getattr(run, field) for field in ("id", "customer_id", "filename", "config_version", "created_at", "total", "accepted", "rejected", "unresolved", "duplicates", "conflicts")}
