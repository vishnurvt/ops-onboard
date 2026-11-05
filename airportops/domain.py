# The domain contract is independent of airline formats. Pydantic validates adapter
# configuration and normalized events, so the UI, API, and certification probes enforce the same
# rules. Adding an airline changes configuration; adding a genuinely new event family extends
# this contract deliberately.

"""Canonical schema and validated adapter contract; no airline-specific code."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from enum import StrEnum
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# These are the eight supported operational activities. String enum values serialize directly
# into JSON and database rows, keeping reports understandable across both customer integrations.
class EventType(StrEnum):
    ARRIVAL = "flight_arrival"
    DEPARTURE = "flight_departure"
    GATE = "gate_change"
    SCAN = "baggage_scan"
    TRANSFER = "baggage_transfer"
    VEHICLE = "vehicle_status"
    ASSIGNED = "mission_assigned"
    COMPLETED = "mission_completed"


REQUIRED = {
    "flight_arrival": ["flight_id", "gate"],
    "flight_departure": ["flight_id", "gate"],
    "gate_change": ["flight_id", "gate"],
    "baggage_scan": ["flight_id", "baggage_id"],
    "baggage_transfer": ["flight_id", "baggage_id", "vehicle_id"],
    "vehicle_status": ["vehicle_id"],
    "mission_assigned": ["mission_id", "flight_id", "vehicle_id"],
    "mission_completed": ["mission_id", "flight_id", "vehicle_id"],
}
STATUSES = {
    "flight_arrival": {"scheduled", "arrived", "delayed"},
    "flight_departure": {"scheduled", "departed", "delayed"},
    "gate_change": {"changed"},
    "baggage_scan": {"scanned", "loaded", "unloaded"},
    "baggage_transfer": {"in_transit", "delivered"},
    "vehicle_status": {"available", "busy", "offline"},
    "mission_assigned": {"assigned"},
    "mission_completed": {"completed"},
}
CANONICAL_FIELDS = ["event_id", "event_type", "occurred_at", "status", "flight_id", "gate", "baggage_id", "vehicle_id", "mission_id"]
BASE_FIELDS = {"event_id", "event_type", "occurred_at", "status"}


# Stable JSON ordering makes equivalent dictionaries hash identically. These SHA-256 digests
# identify canonical content, setup evidence, or file drafts; they are comparison fingerprints,
# not encryption or authentication.
def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


# A flight identifier cleanup rule consists of a regex and replacement. Keeping this rule
# declarative lets airlines normalize identifiers without executing arbitrary adapter scripts.
class Rewrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    pattern: str = Field(max_length=120)
    replacement: str = Field(max_length=120)

    # Validate cleanup patterns when setup is saved. Simple patterns cover identifier cleanup
    # while rejecting several complex regex constructs; this is a restricted trusted
    # configuration interface, not a general regex security sandbox.
    @field_validator("pattern")
    @classmethod
    def valid_regex(cls, value: str) -> str:
        # Only identifier cleanup patterns: no nested groups/backrefs/lookarounds.
        if any(c in value for c in ("(", ")", "\\1", "{", "|")):
            raise ValueError("Use simple bounded identifier cleanup patterns; groups, alternation and counted repeats are unsupported")
        try:
            re.compile(value)
        except re.error as exc:
            raise ValueError(f"Invalid identifier rewrite pattern: {exc}") from exc
        return value

    # Check replacement syntax before processing any records. A nonexistent capture-group
    # reference must become a readable configuration error instead of aborting an ingestion
    # batch.
    @model_validator(mode="after")
    def valid_replacement(self) -> Rewrite:
        try:
            re.sub(self.pattern, self.replacement, "")
        except (re.error, IndexError) as exc:
            raise ValueError(f"Invalid identifier rewrite replacement: {exc}") from exc
        return self


# This is the adapter contract: source format, columns, aliases, explicit code translations,
# timestamp policy, identifier cleanup, and reference enforcement. Extra properties are rejected
# so a misspelled setting cannot silently go unused.
class CustomerConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    customer_id: str = Field(pattern=r"^[a-z][a-z0-9_-]{1,39}$")
    name: str = Field(min_length=1, max_length=100)
    source_format: str = Field(pattern="^(json|csv)$")
    timezone: str = "UTC"
    timestamp_format: str | None = None
    require_timezone: bool = True
    mappings: dict[str, str]
    aliases: dict[str, list[str]] = Field(default_factory=dict)
    event_types: dict[str, EventType]
    statuses: dict[str, str]
    flight_rewrites: list[Rewrite] = Field(default_factory=list)
    strict_references: bool = True
    description: str = ""

    # Validate IANA timezone names through zoneinfo. The bundled tzdata dependency supports the
    # same timezone rules on Windows and on machines without a system timezone database.
    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (KeyError, ValueError) as exc:
            raise ValueError(f"Unknown IANA timezone: {value}") from exc
        return value

    # Every adapter needs the four base fields, distinct primary source columns, and explicit
    # activity/status translations. Event-family mapping completeness is reported separately,
    # allowing an incomplete setup to be inspected without treating it as review-ready.
    @model_validator(mode="after")
    def validate_mapping(self) -> CustomerConfig:
        missing = BASE_FIELDS - self.mappings.keys()
        unknown = (self.mappings.keys() | self.aliases.keys()) - set(CANONICAL_FIELDS)
        if missing or unknown:
            raise ValueError(f"Missing base mappings: {sorted(missing)}; unknown canonical fields: {sorted(unknown)}")
        sources = list(self.mappings.values())
        if any(not x.strip() for x in sources) or len(sources) != len(set(sources)):
            raise ValueError("Mappings must use nonempty, distinct source fields")
        if not self.event_types or not self.statuses:
            raise ValueError("Event type and status translations must be explicit")
        supported_statuses = set().union(*STATUSES.values())
        if set(self.statuses.values()) - supported_statuses:
            raise ValueError("Status translations must target a canonical status")
        return self

    # Compute required mappings from the activities enabled in this adapter. A baggage-only
    # integration and a vehicle integration have different additional requirements; this
    # calculation keeps UI guidance and readiness consistent.
    def coverage(self) -> dict[str, list[str]]:
        needed = set(BASE_FIELDS)
        for kind in self.event_types.values():
            needed.update(REQUIRED[kind])
        return {"required": sorted(needed), "missing": sorted(needed - self.mappings.keys())}


# An accepted event always has an identity, activity type, UTC-aware time, and compatible
# status. Identifier fields are strings so baggage tags retain leading zeros. Family-specific
# requirements are checked after basic type validation.
class CanonicalEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    event_id: str = Field(min_length=1, max_length=160)
    event_type: EventType
    occurred_at: datetime
    status: str
    flight_id: str | None = Field(default=None, max_length=80)
    gate: str | None = Field(default=None, max_length=30)
    baggage_id: str | None = Field(default=None, max_length=80)
    vehicle_id: str | None = Field(default=None, max_length=80)
    mission_id: str | None = Field(default=None, max_length=80)

    # Validate relationships within one event: required family identifiers, allowed status
    # combinations, and representative gate syntax. Database reference checks happen later
    # because they need other accepted events.
    @model_validator(mode="after")
    def validate_event(self) -> CanonicalEvent:
        if self.occurred_at.tzinfo is None:
            raise ValueError("occurred_at must have a timezone")
        for field in REQUIRED[self.event_type]:
            if not getattr(self, field):
                raise ValueError(f"{field} is required for {self.event_type}")
        if self.status not in STATUSES[self.event_type]:
            raise ValueError(f"Status {self.status!r} is incompatible with {self.event_type}")
        if self.gate and not re.fullmatch(r"[A-Z][0-9]{1,3}", self.gate):
            raise ValueError("gate must use a terminal letter and 1–3 digits, e.g. A12")
        return self
