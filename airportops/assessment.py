# Technical acceptance combines persisted customer evidence with real shared-engine sandbox
# executions. Readiness is a transparent rule-based milestone for human review, never an
# aviation safety or production certification.

"""Transparent technical acceptance and readiness; never aviation safety certification."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from airportops.configuration import get_config, save_config
from airportops.db import Certification, Event, Issue, Record, Run, session_factory
from airportops.demo import encode, source_record
from airportops.domain import REQUIRED, CustomerConfig, digest
from airportops.ingestion import ingest, missing_references, references


# Hash approved setup plus ordered event, record-outcome, and issue-state evidence. A new
# import, recovery, or issue review invalidates an older report even if accepted inventory is
# unchanged.
def fingerprint(session: Session, customer_id: str) -> str:
    config, version = get_config(session, customer_id)
    return digest({"version": version, "config": config.model_dump(mode="json"), "events": [(e.id, e.canonical_hash) for e in session.scalars(select(Event).where(Event.customer_id == customer_id).order_by(Event.id))], "records": [(r.id, r.outcome) for r in session.scalars(select(Record).where(Record.customer_id == customer_id).order_by(Record.id))], "issues": [(i.id, i.state) for i in session.scalars(select(Issue).where(Issue.customer_id == customer_id).order_by(Issue.id))]})


# Exercise enabled activity families in a disposable in-memory database using this adapter's
# real source format. Reverse dependency order, replay, bad timestamps, valid siblings, and
# changed IDs verify the engine's safeguards without adding operational customer data.
def pipeline_probes(config: CustomerConfig) -> list[dict]:
    """Execute adversarial scenarios in an isolated, disposable in-memory database."""
    factory = session_factory("sqlite:///:memory:")
    checks = []
    baseline = datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
    try:
        with factory.begin() as sandbox:
            save_config(sandbox, config)
            canonical = []
            for i, kind in enumerate(dict.fromkeys(config.event_types.values())):
                from airportops.domain import STATUSES
                available = set(config.statuses.values()) & STATUSES[kind]
                if not available:
                    raise ValueError(f"No compatible status translation for {kind}")
                fields = {"flight_id": "QA123", "gate": "A12", "vehicle_id": "TUG-999", "baggage_id": "0099990001", "mission_id": "MSN-999"}
                canonical.append({"event_id": f"PROBE-{i}", "event_type": kind, "occurred_at": (baseline + timedelta(minutes=i)).isoformat(), "status": sorted(available)[0]} | {field: fields[field] for field in REQUIRED[kind]})
            rows = [source_record(config, event) for event in canonical]
            # Feed the actual source encoder/parser path, with consumers first.
            # This tests adapter semantics and dependency handling together.
            payload = encode(list(reversed(rows)), config.source_format)
            first = ingest(sandbox, config.customer_id, payload, "certification-probe")
            checks.append({"name": "Representative event processing", "status": "Passed" if first.accepted == len(rows) else "Failed", "evidence": f"Sandbox accepted {first.accepted}/{len(rows)} enabled event families, with dependency order reversed."})
            stored = sandbox.scalars(select(Event)).all()
            expected_times = {e["event_id"]: datetime.fromisoformat(e["occurred_at"]) for e in canonical}
            normalized_ok = bool(stored) and all(datetime.fromisoformat(e.occurred_at) == expected_times[e.event_id] for e in stored)
            checks.append({"name": "Timestamp handling", "status": "Passed" if normalized_ok else "Failed", "evidence": "Source timestamps round-tripped through the configured parser and UTC normalization in the sandbox."})
            second = ingest(sandbox, config.customer_id, payload, "certification-replay")
            checks.append({"name": "Duplicate detection", "status": "Passed" if second.accepted == 0 and second.duplicates == len(rows) else "Failed", "evidence": f"Replay accepted {second.accepted} new events and identified {second.duplicates}/{len(rows)} duplicates."})
            # A good sibling must survive a bad timestamp in the same batch.
            # Merely rejecting the entire file would not satisfy batch resilience.
            malformed = dict(rows[0])
            malformed[config.mappings["event_id"]] = "PROBE-BAD"
            malformed[config.mappings["occurred_at"]] = "not-a-timestamp"
            recovery = dict(rows[0])
            recovery[config.mappings["event_id"]] = "PROBE-RECOVERY"
            recovery_run = ingest(sandbox, config.customer_id, encode([malformed, recovery], config.source_format), "certification-recovery")
            checks.append({"name": "Batch recovery", "status": "Passed" if recovery_run.rejected == 1 and recovery_run.accepted == 1 else "Failed", "evidence": f"Mixed batch rejected {recovery_run.rejected} malformed record and accepted {recovery_run.accepted} valid record."})
            conflict = dict(rows[0])
            conflict[config.mappings["occurred_at"]] = source_record(config, canonical[0] | {"occurred_at": (baseline + timedelta(days=1)).isoformat()})[config.mappings["occurred_at"]]
            conflict_run = ingest(sandbox, config.customer_id, encode([conflict], config.source_format), "certification-conflict")
            checks.append({"name": "Conflict protection", "status": "Passed" if conflict_run.conflicts == 1 else "Failed", "evidence": f"Changed content using the same identifier produced {conflict_run.conflicts} conflict; accepted history retained."})
    except (ValueError, KeyError, StopIteration) as exc:
        checks.append({"name": "Configuration probe", "status": "Failed", "evidence": f"Sandbox could not exercise this adapter: {exc}"})
    finally:
        factory.kw["bind"].dispose()
    return checks


# Combine actual latest-run quality, configuration completeness, open issues and reference
# integrity with the sandbox probes. Recheck accepted inventory too: switching reference
# enforcement back on must not conceal previously accepted dangling references.
def certify(session: Session, customer_id: str) -> Certification:
    config, version = get_config(session, customer_id)
    runs = session.scalars(select(Run).where(Run.customer_id == customer_id).order_by(Run.id.desc())).all()
    events = session.scalars(select(Event).where(Event.customer_id == customer_id)).all()
    issues = session.scalars(select(Issue).where(Issue.customer_id == customer_id, Issue.state == "open")).all()
    pending = session.scalars(select(Record).where(Record.customer_id == customer_id, Record.outcome == "unresolved")).all()
    known = references(session, customer_id)
    dangling = sum(bool(missing_references(e.normalized, known, True)) for e in events)
    missing = config.coverage()["missing"]
    checks = [{"name": "Configuration completeness", "status": "Failed" if missing else "Passed", "evidence": f"Configuration v{version}; missing required mappings: {', '.join(missing) or 'none'}."}]
    if runs:
        latest = runs[0]
        latest_records = session.scalars(select(Record).where(Record.run_id == latest.id, Record.customer_id == customer_id)).all()
        bad = sum(r.outcome in ("rejected", "conflict") for r in latest_records)
        checks += [
            {"name": "Schema compatibility", "status": "Failed" if latest.config_version != version or bad else "Passed", "evidence": f"Latest run #{latest.id} used v{latest.config_version}; {bad} rejected/conflicting records."},
            {"name": "Data normalization", "status": "Passed" if events and not bad else "Failed", "evidence": f"{len(events)} accepted canonical events; {bad} malformed/conflicting records in latest run."},
            {"name": "Referential integrity", "status": "Warning" if not config.strict_references else ("Failed" if pending or dangling else "Passed"), "evidence": f"{len(pending)} pending records; {dangling} accepted events with missing references. Reference enforcement {'enabled' if config.strict_references else 'disabled; must be enabled before review'}."},
            {"name": "Open diagnostics", "status": "Failed" if any(i.severity == "error" for i in issues) else ("Warning" if issues else "Passed"), "evidence": f"{sum(i.severity == 'error' for i in issues)} open errors; {sum(i.severity == 'warning' for i in issues)} open warnings."},
        ]
    else:
        checks.extend({"name": name, "status": "Not evaluated", "evidence": "Ingest a customer dataset before evaluating persisted evidence."} for name in ("Schema compatibility", "Data normalization", "Referential integrity", "Open diagnostics"))
    checks.extend(pipeline_probes(config))
    report = Certification(customer_id=customer_id, fingerprint=fingerprint(session, customer_id), checks=checks)
    session.add(report)
    session.flush()
    return report


# Derive status and prioritized actions from current evidence. No run means not started;
# concrete errors/dependencies block; missing current evidence means in progress. Only complete,
# clean, enforced and currently checked integrations reach technical review.
def readiness(session: Session, customer_id: str) -> dict:
    config, version = get_config(session, customer_id)
    latest = session.scalar(select(Run).where(Run.customer_id == customer_id).order_by(Run.id.desc()))
    issues = session.scalars(select(Issue).where(Issue.customer_id == customer_id, Issue.state == "open")).all()
    pending = session.scalars(select(Record).where(Record.customer_id == customer_id, Record.outcome == "unresolved")).all()
    events = session.scalars(select(Event).where(Event.customer_id == customer_id)).all()
    certificate = session.scalar(select(Certification).where(Certification.customer_id == customer_id).order_by(Certification.id.desc()))
    stale = bool(certificate and certificate.fingerprint != fingerprint(session, customer_id))
    blockers, actions = [], []
    if config.coverage()["missing"]:
        blockers.append("Required mappings missing: " + ", ".join(config.coverage()["missing"]))
        actions.append("Complete and approve the customer mapping contract.")
    errors = sum(i.severity == "error" for i in issues)
    if errors:
        blockers.append(f"{errors} open validation errors")
        actions.append("Correct and retry invalid records; document intentional exclusions with an audit note.")
    if pending:
        blockers.append(f"{len(pending)} unresolved dependency records")
        actions.append("Ingest missing flight/vehicle/mission sources, then run reconciliation.")
    if not config.strict_references:
        blockers.append("Referential integrity enforcement is disabled")
        actions.append("Enable strict_references and rerun ingestion and certification.")
    if not events:
        blockers.append("No accepted operational events")
        actions.append("Ingest a representative customer dataset.")
    if latest and latest.config_version != version:
        blockers.append("Active configuration has not been exercised by ingestion")
        actions.append("Ingest representative source data with the active configuration.")
    if latest:
        outcomes = session.scalars(select(Record.outcome).where(Record.customer_id == customer_id, Record.run_id == latest.id)).all()
        if any(x in ("rejected", "conflict") for x in outcomes):
            blockers.append("Latest ingestion contains rejected or conflicting records")
            actions.append("Ingest the corrected source dataset; immutable conflicting IDs need reviewed correction IDs.")
    # Current evidence is a separate gate from successful engine probes.
    # An integration cannot borrow an older pass after data or setup changes.
    if not certificate or stale:
        blockers.append("Technical certification is missing" if not certificate else "Technical certification is stale")
        actions.append("Run technical certification against the current configuration and persisted evidence.")
    elif any(c["status"] in ("Failed", "Not evaluated") for c in certificate.checks):
        blockers.append("Technical acceptance requirements remain unsatisfied")
        actions.append("Address the failed or unevaluated checks and rerun certification.")
    # Status precedence makes the result predictable: no work, concrete blockers,
    # incomplete evidence, then human technical review. Warnings stay visible.
    if not latest:
        status = "NOT STARTED"
    elif errors or pending or config.coverage()["missing"] or not config.strict_references or any("rejected or conflicting" in b for b in blockers):
        status = "BLOCKED"
    elif blockers:
        status = "IN PROGRESS"
    else:
        status = "READY FOR TECHNICAL REVIEW"
    return {"customer_id": customer_id, "name": config.name, "status": status, "config_version": version, "accepted_events": len(events), "open_errors": errors, "open_warnings": sum(i.severity == "warning" for i in issues), "pending_records": len(pending), "blockers": blockers, "next_actions": list(dict.fromkeys(actions)), "certification_id": certificate.id if certificate else None, "certification_stale": stale, "criteria": "Review requires complete mappings, accepted events, an ingestion using the active configuration without rejected/conflicting records, enforced references, no open errors or pending records, and current certification with no Failed/Not evaluated checks. Warnings require human review.", "notice": "Proposed technical acceptance framework only. This is not aviation safety certification or production approval."}


# Produce a portable explanation of the same readiness decision shown by the UI. Include
# blockers, recommended actions, check evidence, and criteria so the report can support a
# customer conversation.
def readiness_markdown(session: Session, customer_id: str) -> str:
    result = readiness(session, customer_id)
    certificate = session.get(Certification, result["certification_id"]) if result["certification_id"] else None
    lines = [f"# {result['name']} — technical readiness", "", f"**{result['status']}** · configuration v{result['config_version']}", "", f"Accepted events: {result['accepted_events']} | Open errors: {result['open_errors']} | Pending: {result['pending_records']}", "", "## Outstanding blockers", ""]
    lines += [f"- {b}" for b in result["blockers"]] or ["No automated blockers. Human technical review is required."]
    lines += ["", "## Recommended next actions", ""] + [f"{i+1}. {a}" for i, a in enumerate(result["next_actions"])]
    if certificate:
        lines += ["", f"## Certification #{certificate.id}{' (stale)' if result['certification_stale'] else ''}", ""]
        lines += [f"- **{c['status']}** — {c['name']}: {c['evidence']}" for c in certificate.checks]
    lines += ["", "## Criteria", "", result["criteria"], "", result["notice"]]
    return "\n".join(lines)
