"""Prometheus metrics and JSON logs. Neither ever contains record payloads."""
from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime

from prometheus_client import Counter, Histogram

RECORDS = Counter("ops_onboard_records_total", "Source records processed, by outcome at import", ["customer", "outcome"])
IMPORT_SECONDS = Histogram("ops_onboard_import_seconds", "Time to process and commit one import", buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30))
REQUEST_SECONDS = Histogram("ops_onboard_http_request_seconds", "API request duration", ["method", "route", "status"])

logger = logging.getLogger("ops_onboard")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"), "level": record.levelname.lower(), "message": record.getMessage()}
        entry |= getattr(record, "fields", {})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


def configure_logging() -> None:
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)


def record_import(report: dict, seconds: float) -> None:
    for outcome in ("accepted", "rejected", "unresolved", "duplicates", "conflicts"):
        RECORDS.labels(report["customer_id"], outcome).inc(report[outcome])
    IMPORT_SECONDS.observe(seconds)
    fields = {k: report[k] for k in ("customer_id", "id", "total", "accepted", "rejected", "unresolved", "duplicates", "conflicts")}
    logger.info("import finished", extra={"fields": fields | {"seconds": round(seconds, 3)}})
