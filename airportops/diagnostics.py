# Diagnostics separate confirmed validation evidence from hypothetical causes. A rule catalog
# supplies consistent corrective guidance without a language model. Add a rule here when adding
# a new finding category in a validator.

"""Evidence is supplied by validators; possible causes remain explicitly hypothetical."""
from __future__ import annotations

from dataclasses import dataclass, field


GUIDANCE = {
    "MISSING_REQUIRED_FIELD": (["A required source value is empty.", "A configured field name may no longer match the source."], "Supply the missing value or approve the correct source-field mapping, then retry."),
    "INVALID_DATA_TYPE": (["A scalar field contains a nested object, list, or incompatible value."], "Flatten the source value to the required scalar type; inspect the original payload."),
    "INVALID_TIMESTAMP": (["The source format may differ from timestamp_format.", "A local time may be ambiguous or nonexistent during daylight saving changes."], "Correct the timestamp or configured format/timezone. Include an explicit UTC offset for DST ambiguity."),
    "UNKNOWN_EVENT_TYPE": (["The customer introduced a new operation code."], "Review the operation and add an explicit event_types translation in the customer configuration."),
    "UNKNOWN_STATUS": (["The customer added a status code.", "A status mapping may target the wrong event family."], "Review the source status and add a compatible canonical status translation."),
    "INVALID_FIELD_COMBINATION": (["The event is missing a family-specific value or contains an incompatible status or gate."], "Inspect the event requirements and correct the source fields or configuration."),
    "UNKNOWN_FLIGHT_REFERENCE": (["Flight identifiers may use different conventions.", "The relevant flight source may not have been processed.", "The flight mapping may be incorrect."], "Verify flight identifier normalization and ingest the flight source, then reconcile pending records."),
    "UNKNOWN_VEHICLE_REFERENCE": (["A vehicle registration/status event may not have arrived.", "The vehicle identifier mapping may differ between sources."], "Ingest the vehicle status source or fix its identifier mapping, then reconcile."),
    "UNKNOWN_MISSION_REFERENCE": (["A mission assignment may not have arrived yet."], "Ingest the mission assignment and reconcile pending completions."),
    "CONFLICTING_EVENT_ID": (["The source changed an existing event.", "A new configuration produces a different canonical event."], "Compare the original and incoming records. Use a new correction event ID after review; accepted history is immutable."),
    "SCHEMA_DRIFT": (["The customer supplied fields outside the approved mapping contract."], "Profile the extra fields. Approve a mapping if needed; otherwise document that they are intentionally ignored."),
    "MALFORMED_RECORD": (["A row is not an object or its CSV column count differs from the header."], "Correct the input structure and retry this record."),
    "CONFIG_MAPPING_MISSING": (["An enabled event family has no mapping for a required canonical field."], "Add and approve the missing configuration mappings before technical review."),
}


# A validator supplies the observed category, message, fields, and severity. Keeping findings
# independent of database rows makes normalization testable and reusable in previews.
@dataclass
class Finding:
    category: str
    message: str
    fields: list[str] = field(default_factory=list)
    severity: str = "error"

    # Join observed evidence to the category's possible causes and action. The resulting
    # dictionary matches the persisted Issue fields; hypotheses are never promoted to confirmed
    # facts.
    def diagnostic(self) -> dict:
        causes, action = GUIDANCE[self.category]
        return {"category": self.category, "severity": self.severity, "message": self.message, "source_fields": self.fields, "possible_causes": causes, "action": action}
