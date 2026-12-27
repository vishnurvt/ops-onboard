# The database stores accepted operational events separately from source attempts, issues, setup
# versions, and check reports. That separation preserves the original evidence even when a retry
# later succeeds. Every customer-owned table carries customer_id; services must scope all reads
# as well as writes.

"""Tenant-scoped persistence on SQLite or PostgreSQL. Each ingestion is a single transaction."""
from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import JSON, ForeignKey, Index, String, UniqueConstraint, create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

ROOT = Path(__file__).resolve().parent.parent


# Use timezone-aware UTC audit timestamps so runs and reports remain comparable regardless of
# the operating system timezone.
def now() -> str:
    return datetime.now(UTC).isoformat()


# SQLAlchemy registers all mapped tables under this common metadata object. Creating metadata
# initializes the small local database without a separate migration service.
class Base(DeclarativeBase):
    pass


# The customer row identifies a tenant and points at its active setup version. Operational
# identifiers only have meaning within this customer scope.
class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str]
    active_version: Mapped[int] = mapped_column(default=1)


# Each version preserves the full approved adapter contract. A unique customer/version pair
# prevents ambiguous history; a run also stores its own snapshot for reproducible recovery.
class ConfigVersion(Base):
    __tablename__ = "config_versions"
    __table_args__ = (UniqueConstraint("customer_id", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    version: Mapped[int]
    config: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=now)


# A run records one input-file processing attempt and the setup used. Its counters describe
# ingestion-time outcomes; reconciliation updates record outcomes rather than rewriting these
# historical totals.
class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    filename: Mapped[str]
    source_hash: Mapped[str]
    config_version: Mapped[int]
    config_snapshot: Mapped[dict[str, Any]] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=now)
    total: Mapped[int] = mapped_column(default=0)
    accepted: Mapped[int] = mapped_column(default=0)
    rejected: Mapped[int] = mapped_column(default=0)
    unresolved: Mapped[int] = mapped_column(default=0)
    duplicates: Mapped[int] = mapped_column(default=0)
    conflicts: Mapped[int] = mapped_column(default=0)


# Every input row gets an audit record, including rejected and duplicate rows. Original payload,
# source position, normalized values, and current outcome provide the source-to-result trace.
class Record(Base):
    __tablename__ = "records"
    __table_args__ = (Index("ix_records_customer_source", "customer_id", "source_event_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    row_number: Mapped[int]
    source_event_id: Mapped[str | None]
    payload: Mapped[Any] = mapped_column(JSON)
    normalized: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    outcome: Mapped[str]


# Only accepted canonical events enter this table. Customer-scoped event-ID uniqueness enforces
# idempotency; hashes distinguish unchanged canonical content from conflicting versions. The
# source-record link identifies the accepted original.
class Event(Base):
    __tablename__ = "events"
    __table_args__ = (UniqueConstraint("customer_id", "event_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    event_id: Mapped[str]
    event_type: Mapped[str]
    occurred_at: Mapped[str]
    flight_id: Mapped[str | None]
    vehicle_id: Mapped[str | None]
    mission_id: Mapped[str | None]
    normalized: Mapped[dict] = mapped_column(JSON)
    canonical_hash: Mapped[str]
    source_hash: Mapped[str]
    record_id: Mapped[int] = mapped_column(ForeignKey("records.id"))


# An issue stores validation evidence, source fields, possible causes, corrective action, and
# lifecycle. Resolving or reviewing an issue retains its original explanation and a resolution
# note.
class Issue(Base):
    __tablename__ = "issues"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    record_id: Mapped[int | None] = mapped_column(ForeignKey("records.id"), nullable=True, index=True)
    category: Mapped[str]
    severity: Mapped[str]
    message: Mapped[str]
    source_fields: Mapped[list] = mapped_column(JSON)
    possible_causes: Mapped[list] = mapped_column(JSON)
    action: Mapped[str]
    state: Mapped[str] = mapped_column(default="open")
    resolution: Mapped[str | None]


# A check report preserves its evidence and the fingerprint of the state assessed. Readiness
# compares that fingerprint to current state to detect stale results.
class Certification(Base):
    __tablename__ = "certifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True)
    created_at: Mapped[str] = mapped_column(default=now)
    fingerprint: Mapped[str]
    checks: Mapped[list] = mapped_column(JSON)


# Create the engine and schema. The default is a SQLite file under data/; tests and deployments
# supply their own URL. A plain postgresql:// URL selects the installed psycopg 3 driver.
def make_engine(url: str | None = None):
    url = url or os.environ.get("OPS_ONBOARD_DB_URL") or f"sqlite:///{ROOT / 'data' / 'ops_onboard.db'}"
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    if url.startswith("postgresql"):
        engine = create_engine(url, pool_pre_ping=True)
    else:
        (ROOT / "data").mkdir(exist_ok=True)
        # The busy timeout accommodates serialized writers; cross-thread connections support
        # Streamlit and FastAPI execution.
        engine = create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})

        # WAL lets readers proceed alongside the single writer. Foreign keys are off by default.
        @event.listens_for(engine, "connect")
        def configure_sqlite(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

    create_schema(engine)
    return engine


# Create missing tables, and missing indexes on tables that an older version created. The lock
# keeps the API and UI from racing each other when both start against an empty PostgreSQL.
def create_schema(engine) -> None:
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('ops_onboard:schema', 0))"))
        Base.metadata.create_all(connection)
        for table in Base.metadata.sorted_tables:
            for index in table.indexes:
                index.create(connection, checkfirst=True)


# Return short-lived sessions bound to one engine. Keeping attributes available after commit
# lets the service serialize completed reports without accidentally issuing detached-object
# queries.
def session_factory(url: str | None = None):
    return sessionmaker(make_engine(url), expire_on_commit=False)
