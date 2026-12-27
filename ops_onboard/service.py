# Platform is the application boundary shared by Streamlit, REST, and CLI. It owns sessions and
# transaction scope, while pure normalization and profiling remain reusable below it. Tenant
# checks and version checks stay here rather than relying on UI controls.

"""One application service for Streamlit, REST and CLI; no server-to-server calls."""
from __future__ import annotations

import time
from contextlib import contextmanager

from sqlalchemy import select, text

from ops_onboard import insights
from ops_onboard.assessment import certify, readiness, readiness_markdown
from ops_onboard.configuration import get_config, parse_config, save_config, seed_configs
from ops_onboard.db import ROOT, Certification, ConfigVersion, Customer, Event, Issue, Record, Run, session_factory
from ops_onboard.demo import generate
from ops_onboard.domain import CustomerConfig, digest
from ops_onboard.errors import NotFound, StaleVersion
from ops_onboard.ingestion import ingest, ingest_rows, parse_source, reconcile, run_dict
from ops_onboard.telemetry import record_import


# Coordinate customer setup, ingestion, recovery, assessment and traceable reads. All write
# operations use the same transaction wrapper so different interfaces obey the same consistency
# rules.
class Platform:
    # Accept an alternate database URL for isolated workspaces/tests while using the standard
    # local database by default.
    def __init__(self, url: str | None = None):
        self.factory = session_factory(url)

    # Take the write lock before reading versions or checking accepted IDs, then commit once or
    # roll back. SQLite allows one writer per database, so the lock covers everything. PostgreSQL
    # locks one airline, so a large import for one does not hold up another. The lock is the first
    # statement and isolation is READ COMMITTED, so reads after it see the previous writer's commit.
    @contextmanager
    def transaction(self, customer_id: str = "*"):
        with self.factory() as session:
            if session.get_bind().dialect.name == "postgresql":
                session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:scope, 0))"), {"scope": f"ops_onboard:customer:{customer_id}"})
            else:
                session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            try:
                yield session
                session.commit()
            except Exception:
                session.rollback()
                raise

    # Reports combine several queries. One PostgreSQL snapshot keeps a concurrent import from
    # producing counts that never existed together.
    @contextmanager
    def reading(self):
        with self.factory() as session:
            if session.get_bind().dialect.name == "postgresql":
                session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
            yield session

    # Prove the database answers, for readiness probes.
    def ping(self) -> None:
        with self.factory() as session:
            session.execute(text("SELECT 1"))

    # Create missing seed customers and optionally import/check demo sources only when a
    # customer has no runs. Repeat startup preserves user edits and accumulated history.
    def initialize(self, demo: bool = False):
        with self.transaction() as session:
            seed_configs(session)
        if demo:
            generate()
            for cid, ext in (("alpha", "json"), ("bravo", "csv")):
                with self.transaction(cid) as session:
                    if not session.scalar(select(Run.id).where(Run.customer_id == cid).limit(1)):
                        path = ROOT / "samples" / f"{cid}_operations.{ext}"
                        ingest(session, cid, path.read_bytes(), path.name)
                        certify(session, cid)

    # Read the customer selector projection in a predictable order. No operational payloads are
    # needed for this lightweight lookup.
    def customers(self) -> list[dict]:
        with self.factory() as session:
            return [{"id": c.id, "name": c.name, "active_version": c.active_version} for c in session.scalars(select(Customer).order_by(Customer.id))]

    # Return the active validated adapter and its version for review. The version is carried
    # with the draft to detect a concurrent change at save time.
    def config(self, customer_id: str):
        with self.reading() as session:
            return get_config(session, customer_id)

    # Validate supplied YAML and require its customer identity to match the requested scope.
    # Save a new approved version inside a write transaction.
    def save_configuration(self, text: str, customer_id: str, expected_version: int | None = None) -> int:
        config = parse_config(text)
        if config.customer_id != customer_id:
            raise ValueError("The configuration customer_id must match the selected customer")
        with self.transaction(customer_id) as session:
            return save_config(session, config, expected_version)

    # Offer the existing-config import path used by REST/CLI integrations. The engine returns a
    # compact completed run report after transaction success.
    def ingest(self, customer_id: str, content: bytes, filename: str) -> dict:
        started = time.perf_counter()
        with self.transaction(customer_id) as session:
            report = run_dict(ingest(session, customer_id, content, filename))
        record_import(report, time.perf_counter() - started)
        return report

    # Accept a JSON push from an airline's own system. Senders that cannot see the UI need to know
    # which rows failed, so every problem comes back with its row, reason and fix. Event IDs make a
    # retried push safe: rows already accepted are counted as duplicates.
    def push(self, customer_id: str, content: bytes) -> dict:
        started = time.perf_counter()
        with self.transaction(customer_id) as session:
            rows = parse_source(content, "json")
            run = ingest_rows(session, customer_id, rows, "API push", digest(content.decode("utf-8-sig")))
            issues = session.execute(
                select(Issue, Record).join(Record, Issue.record_id == Record.id, isouter=True).where(Issue.run_id == run.id).order_by(Record.row_number, Issue.id)
            )
            problems = [{"row": record.row_number if record else None, "event_id": record.source_event_id if record else None, "outcome": record.outcome if record else None, "category": issue.category, "message": issue.message, "action": issue.action} for issue, record in issues]
            report = run_dict(run)
        record_import(report, time.perf_counter() - started)
        return report | {"problems": problems}

    # Page through accepted events for downstream systems. IDs only grow within one airline because
    # its writes are serialized, so a consumer that stores the last cursor misses nothing.
    def events_after(self, customer_id: str, after: int = 0, limit: int = 500, event_type: str | None = None) -> dict:
        with self.reading() as session:
            get_config(session, customer_id)
            query = select(Event).where(Event.customer_id == customer_id, Event.id > after).order_by(Event.id).limit(limit + 1)
            if event_type:
                query = query.where(Event.event_type == event_type)
            events = session.scalars(query).all()
        page = events[:limit]
        return {"events": [e.normalized | {"cursor": e.id, "source_record_id": e.record_id} for e in page], "next_after": page[-1].id if page else after, "has_more": len(events) > limit}

    # Compare every airline's progress, blockers and data quality.
    def overview(self) -> list[dict]:
        with self.reading() as session:
            return insights.overview(session)

    # Show one airline's import-over-import trend and its main causes of failure.
    def quality(self, customer_id: str) -> dict:
        with self.reading() as session:
            return insights.quality(session, customer_id)

    # Save approved setup, process its file, and persist technical checks in one transaction.
    # Reuse an unchanged setup without creating redundant versions. If setup is stale or file
    # parsing fails, roll back customer creation and all partial writes.
    def import_reviewed(self, config: CustomerConfig, expected_version: int, content: bytes, filename: str) -> dict:
        """Save reviewed setup and import atomically; stale browser drafts cannot overwrite it."""
        started = time.perf_counter()
        with self.transaction(config.customer_id) as session:
            customer = session.get(Customer, config.customer_id)
            if customer:
                active, version = get_config(session, config.customer_id)
                if version != expected_version:
                    raise StaleVersion("This airline's setup changed. Return to Upload and review the file again.")
                # Version only meaningful setup changes. A duplicate-file replay
                # should create a run, not a new identical configuration version.
                if active.model_dump(mode="json") != config.model_dump(mode="json"):
                    save_config(session, config, expected_version)
            else:
                if expected_version != 0:
                    raise ValueError("Airline no longer exists. Start a new import.")
                save_config(session, config)
            # Registration/setup, source attempts and the generated report share
            # this commit boundary, including failures raised by certification.
            report = run_dict(ingest(session, config.customer_id, content, filename))
            certificate = certify(session, config.customer_id)
        record_import(report, time.perf_counter() - started)
        return report | {"certification_id": certificate.id}

    # Run tenant-scoped dependency recovery in one transaction. The original per-record setup
    # snapshot governs interpretation.
    def reconcile(self, customer_id: str) -> dict:
        with self.transaction(customer_id) as session:
            return reconcile(session, customer_id)

    # Read the current assessment without modifying operational state or creating a new
    # certification report.
    def readiness(self, customer_id: str) -> dict:
        with self.reading() as session:
            return readiness(session, customer_id)

    # Export the same assessment criteria and customer evidence as human-readable Markdown.
    def report(self, customer_id: str) -> str:
        with self.reading() as session:
            return readiness_markdown(session, customer_id)

    # Persist a new customer-specific check report atomically and return its evidence for
    # display or JSON export.
    def certify(self, customer_id: str) -> dict:
        with self.transaction(customer_id) as session:
            c = certify(session, customer_id)
            return {"id": c.id, "created_at": c.created_at, "checks": c.checks}

    # Materialize a tenant-scoped view for the local workspace: events, source records, issues,
    # runs, setup versions, checks and readiness. Explicit projections avoid leaking ORM state
    # and preserve source trace identifiers. Pagination is a natural extension for larger
    # histories.
    def snapshot(self, customer_id: str) -> dict:
        with self.reading() as session:
            config, version = get_config(session, customer_id)
            events = session.scalars(select(Event).where(Event.customer_id == customer_id).order_by(Event.occurred_at)).all()
            runs = session.scalars(select(Run).where(Run.customer_id == customer_id).order_by(Run.id.desc())).all()
            issues = session.scalars(select(Issue).where(Issue.customer_id == customer_id).order_by(Issue.id.desc())).all()
            records = session.scalars(select(Record).where(Record.customer_id == customer_id).order_by(Record.id)).all()
            certs = session.scalars(select(Certification).where(Certification.customer_id == customer_id).order_by(Certification.id.desc())).all()
            versions = session.scalars(select(ConfigVersion).where(ConfigVersion.customer_id == customer_id).order_by(ConfigVersion.version.desc())).all()
            return {
                "readiness": readiness(session, customer_id),
                "config": config.model_dump(mode="json"), "version": version,
                "events": [e.normalized | {"source_record_id": e.record_id} for e in events],
                "runs": [run_dict(r) for r in runs],
                "records": [{"id": r.id, "run_id": r.run_id, "row": r.row_number, "source_event_id": r.source_event_id, "outcome": r.outcome, "payload": r.payload, "normalized": r.normalized} for r in records],
                "issues": [{f: getattr(i, f) for f in ("id", "run_id", "record_id", "category", "severity", "message", "source_fields", "possible_causes", "action", "state", "resolution")} for i in issues],
                "certifications": [{"id": c.id, "created_at": c.created_at, "checks": c.checks} for c in certs],
                "versions": [{"version": v.version, "created_at": v.created_at, "config": v.config} for v in versions],
            }

    # Record an explained engineering exception after validating customer ownership and note
    # length. A still-unresolved dependency cannot be dismissed through a note, and reviewing an
    # error does not repair its source record.
    def disposition(self, customer_id: str, issue_id: int, note: str) -> None:
        if len(note.strip()) < 12:
            raise ValueError("Provide an audit note of at least 12 characters")
        with self.transaction(customer_id) as session:
            issue = session.scalar(select(Issue).where(Issue.customer_id == customer_id, Issue.id == issue_id))
            if not issue:
                raise NotFound("Issue not found for the selected customer")
            if issue.category.startswith("UNKNOWN_") and issue.record_id:
                record = session.get(Record, issue.record_id)
                if record.outcome == "unresolved":
                    raise ValueError("Reconcile pending dependency records instead of dismissing them")
            issue.state, issue.resolution = "reviewed", note.strip()
