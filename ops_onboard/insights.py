"""Onboarding measures, computed in SQL from the recorded history.

"Usable" means the row ended up in accepted history: imported now, or already there. The share of
usable rows on an airline's first file shows how good the first setup was; the change between
files shows whether the fixes are working. Counts are as of each import and exclude later recovery.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ops_onboard.assessment import readiness
from ops_onboard.configuration import get_config
from ops_onboard.db import Certification, Customer

# Runs on both SQLite and PostgreSQL.
FIRST_AND_LATEST = text("""
    WITH numbered AS (
        SELECT customer_id,
               created_at,
               1.0 * (accepted + duplicates) / NULLIF(total, 0) AS usable,
               ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY id)      AS from_first,
               ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY id DESC) AS from_latest
        FROM runs
    )
    SELECT customer_id,
           COUNT(*)                                       AS imports,
           MIN(created_at)                                AS first_import_at,
           MAX(CASE WHEN from_first  = 1 THEN usable END) AS first_file_usable,
           MAX(CASE WHEN from_latest = 1 THEN usable END) AS latest_file_usable
    FROM numbered
    GROUP BY customer_id
""")

IMPORT_TREND = text("""
    WITH scored AS (
        SELECT id, filename, created_at, config_version, total,
               1.0 * (accepted + duplicates) / NULLIF(total, 0) AS usable
        FROM runs
        WHERE customer_id = :customer_id
    )
    SELECT scored.*, usable - LAG(usable) OVER (ORDER BY id) AS change_from_previous
    FROM scored
    ORDER BY id
""")

PROBLEM_CAUSES = text("""
    WITH causes AS (
        SELECT category,
               COUNT(*)                                          AS occurrences,
               SUM(CASE WHEN state = 'open' THEN 1 ELSE 0 END)   AS still_open,
               COUNT(DISTINCT run_id)                            AS imports_affected
        FROM issues
        WHERE customer_id = :customer_id
        GROUP BY category
    )
    SELECT category, occurrences, still_open, imports_affected,
           1.0 * SUM(occurrences) OVER (ORDER BY occurrences DESC, category
                                        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW)
               / SUM(occurrences) OVER () AS cumulative_share
    FROM causes
    ORDER BY occurrences DESC, category
""")


def share(value) -> float | None:
    return None if value is None else round(float(value), 4)


def first_ready_at(session: Session, customer_id: str) -> str | None:
    """When the acceptance checks first passed outright: the moment onboarding could finish."""
    for created_at, checks in session.execute(select(Certification.created_at, Certification.checks).where(Certification.customer_id == customer_id).order_by(Certification.id)):
        results = {check["name"]: check["status"] for check in checks}
        if results.get("Referential integrity") == "Passed" and set(results.values()) <= {"Passed", "Warning"}:
            return created_at
    return None


def overview(session: Session) -> list[dict]:
    """One row per airline: where it stands, what blocks it and how its data quality has moved."""
    measured = {row["customer_id"]: row for row in session.execute(FIRST_AND_LATEST).mappings()}
    result = []
    for customer_id in session.scalars(select(Customer.id).order_by(Customer.id)):
        state, history = readiness(session, customer_id), measured.get(customer_id, {})
        ready_at, started_at = first_ready_at(session, customer_id), history.get("first_import_at")
        elapsed = datetime.fromisoformat(ready_at) - datetime.fromisoformat(started_at) if ready_at and started_at else None
        result.append({field: state[field] for field in ("customer_id", "name", "status", "accepted_events", "open_errors", "pending_records", "blockers", "next_actions")} | {
            "imports": history.get("imports", 0),
            "first_file_usable": share(history.get("first_file_usable")),
            "latest_file_usable": share(history.get("latest_file_usable")),
            "minutes_to_ready": round(max(elapsed.total_seconds(), 0) / 60, 1) if elapsed is not None else None,
        })
    return result


def quality(session: Session, customer_id: str) -> dict:
    """How one airline's files have improved, and which few causes account for most problems."""
    get_config(session, customer_id)
    trend = [dict(row) | {"usable": share(row["usable"]), "change_from_previous": share(row["change_from_previous"])} for row in session.execute(IMPORT_TREND, {"customer_id": customer_id}).mappings()]
    causes = [dict(row) | {"cumulative_share": share(row["cumulative_share"])} for row in session.execute(PROBLEM_CAUSES, {"customer_id": customer_id}).mappings()]
    return {"customer_id": customer_id, "imports": trend, "causes": causes}
