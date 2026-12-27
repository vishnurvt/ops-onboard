import json
from concurrent.futures import ThreadPoolExecutor

import pytest
import yaml

from ops_onboard.demo import encode, sample_rows
from ops_onboard.ingestion import normalize, normalize_timestamp, parse_source


# Both source formats must yield the same supported canonical activities and expected UTC
# values. Replaying the full file must leave accepted inventory unchanged and classify every row
# as a duplicate.
@pytest.mark.parametrize("customer,ext,flight", [("alpha", "json", "AL100"), ("bravo", "csv", "BR200")])
def test_both_adapters_normalize_and_replay(platform, customer, ext, flight):
    payload = encode(sample_rows(customer, False), ext)
    result = platform.ingest(customer, payload, "clean." + ext)
    assert result["accepted"] == 96
    assert result["total"] == sum(result[k] for k in ("accepted", "duplicates", "conflicts", "unresolved", "rejected"))
    snapshot = platform.snapshot(customer)
    assert len(snapshot["events"]) == 96
    assert {e["event_type"] for e in snapshot["events"]} == {"flight_arrival", "flight_departure", "gate_change", "baggage_scan", "baggage_transfer", "vehicle_status", "mission_assigned", "mission_completed"}
    first = next(e for e in snapshot["events"] if e["event_id"] == "EVT-0001")
    assert first["flight_id"] == flight
    assert first["occurred_at"] in ("2026-10-20T14:00:00Z", "2026-10-20T14:00:00+00:00")
    assert first["gate"] == "A1"
    replay = platform.ingest(customer, payload, "replay")
    assert replay["accepted"] == 0 and replay["duplicates"] == 96
    assert len(platform.snapshot(customer)["events"]) == 96


# The deterministic mixed batch has exact expected outcome counts. Assert actionable diagnostics
# and accepted-event source links so error handling cannot masquerade as silently dropping bad
# rows.
@pytest.mark.parametrize("customer,ext", [("alpha", "json"), ("bravo", "csv")])
def test_bad_records_are_explained_and_batch_continues(platform, customer, ext):
    report = platform.ingest(customer, encode(sample_rows(customer), ext), "dirty")
    assert {k: report[k] for k in ("total", "accepted", "rejected", "unresolved", "duplicates", "conflicts")} == {"total": 103, "accepted": 96, "rejected": 4, "unresolved": 1, "duplicates": 1, "conflicts": 1}
    snapshot = platform.snapshot(customer)
    categories = {i["category"] for i in snapshot["issues"]}
    assert {"INVALID_TIMESTAMP", "UNKNOWN_FLIGHT_REFERENCE", "UNKNOWN_STATUS", "UNKNOWN_EVENT_TYPE", "SCHEMA_DRIFT", "CONFLICTING_EVENT_ID", "MISSING_REQUIRED_FIELD"} <= categories
    for issue in snapshot["issues"]:
        assert issue["message"] and issue["action"] and issue["possible_causes"]
    source_ids = {r["id"] for r in snapshot["records"]}
    assert all(e["source_record_id"] in source_ids for e in snapshot["events"])
    assert platform.readiness(customer)["status"] == "BLOCKED"


# Identical identifiers in another tenant must not satisfy references or permit reviewing that
# tenant's issues. Supply the dependency under the correct customer and verify recovery there
# only.
def test_tenant_isolation_including_references_and_reviews(platform):
    alpha = sample_rows("alpha", False)
    platform.ingest("alpha", encode(alpha, "json"), "alpha")
    config, _ = platform.config("alpha")
    other = config.model_dump(mode="json") | {"customer_id": "charlie", "name": "Airline Charlie"}
    platform.save_configuration(yaml.safe_dump(other), "charlie")
    scan = next(r for r in alpha if r["eventType"] == "BagScanned")
    report = platform.ingest("charlie", encode([scan], "json"), "scan")
    assert report["unresolved"] == 1 and report["accepted"] == 0
    flight = next(r for r in alpha if r["eventType"] == "FlightArrived")
    assert platform.ingest("charlie", encode([flight], "json"), "flight")["accepted"] == 1
    assert platform.reconcile("charlie")["accepted"] == 1
    assert len(platform.snapshot("alpha")["events"]) == 96
    issue = platform.snapshot("charlie")["issues"][0]
    with pytest.raises(ValueError, match="not found"):
        platform.disposition("alpha", issue["id"], "Verified intentional exclusion")


# Persist a completion before its dependencies, ingest those dependencies in reverse order, then
# recover it exactly once with resolved diagnostics.
def test_out_of_order_and_later_recovery(platform):
    rows = sample_rows("alpha", False)
    completion = next(r for r in rows if r["eventType"] == "MissionCompleted")
    assert platform.ingest("alpha", encode([completion], "json"), "early")["unresolved"] == 1
    dependencies = [r for r in rows if r["eventType"] in ("FlightArrived", "VehicleUpdated", "MissionAssigned")]
    platform.ingest("alpha", encode(list(reversed(dependencies)), "json"), "dependencies")
    result = platform.reconcile("alpha")
    assert result == {"accepted": 1, "duplicates": 0, "conflicts": 0, "remaining": 0}
    assert all(i["state"] == "resolved" for i in platform.snapshot("alpha")["issues"])
    assert platform.reconcile("alpha")["accepted"] == 0


# Changing only configuration must change future normalization without overwriting an accepted
# event ID. A new correction ID can be accepted, and stale setup versions must be rejected.
def test_conflict_preserves_history_and_mapping_version(platform):
    row = next(r for r in sample_rows("alpha", False) if r["eventType"] == "FlightArrived")
    row["alternateGate"] = "B22"
    platform.ingest("alpha", encode([row], "json"), "before")
    config, version = platform.config("alpha")
    updated = config.model_dump(mode="json")
    updated["mappings"]["gate"] = "alternateGate"
    assert platform.save_configuration(yaml.safe_dump(updated), "alpha", version) == 2
    changed = platform.ingest("alpha", encode([row], "json"), "after")
    assert changed["conflicts"] == 1
    row["eventId"] = "NEW-CORRECTION"
    assert platform.ingest("alpha", encode([row], "json"), "new-id")["accepted"] == 1
    snapshot = platform.snapshot("alpha")
    assert {e["gate"] for e in snapshot["events"]} == {"A1", "B22"}
    assert {r["config_version"] for r in snapshot["runs"]} == {1, 2}
    with pytest.raises(ValueError, match="reload"):
        platform.save_configuration(yaml.safe_dump(updated), "alpha", 1)


# Submit the same batch from two threads. SQLite transaction ownership and unique accepted IDs
# must produce one accepting run and one duplicate run, with only one inventory copy.
def test_concurrent_replay_is_idempotent(platform):
    payload = encode(sample_rows("alpha", False), "json")
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(lambda _: platform.ingest("alpha", payload, "parallel"), range(2)))
    assert sorted(r["accepted"] for r in reports) == [0, 96]
    assert len(platform.snapshot("alpha")["events"]) == 96


# Check expected Chicago-to-UTC conversion, reject daylight-saving folds/gaps, require explicit
# offsets when configured, and reject nested objects where scalar identifiers are required.
def test_timezone_rules_dst_and_type_validation(platform):
    bravo, _ = platform.config("bravo")
    assert normalize_timestamp("20/10/2026 09:00:00", bravo) == "2026-10-20T14:00:00+00:00"
    for ambiguous in ["01/11/2026 01:30:00", "08/03/2026 02:30:00"]:
        with pytest.raises(ValueError):
            normalize_timestamp(ambiguous, bravo)
    alpha, _ = platform.config("alpha")
    with pytest.raises(ValueError, match="offset"):
        normalize_timestamp("2026-10-20T14:00:00", alpha)
    row = sample_rows("alpha", False)[0] | {"flightNumber": {"nested": True}}
    event, issues = normalize(row, alpha)
    assert event is None and "INVALID_DATA_TYPE" in {i.category for i in issues}


# Unreadable documents fail explicitly, while a malformed individual row does not prevent valid
# siblings from importing. Short CSV rows must retain a rejected outcome.
def test_parser_and_malformed_record_resilience(platform):
    for content, ext in [(b"not json", "json"), (b"a,a\n1,2", "csv"), (b"[]", "json"), (b"\xff", "csv")]:
        with pytest.raises(ValueError):
            parse_source(content, ext)
    rows = sample_rows("alpha", False)
    report = platform.ingest("alpha", json.dumps([42, *rows]).encode(), "mixed")
    assert report["rejected"] == 1 and report["accepted"] == 96
    bad_csv = b"record_key,op_code,local_time,state_cd\nx,ARR,20/10/2026 09:00:00\n"
    assert platform.ingest("bravo", bad_csv, "short.csv")["rejected"] == 1


# A flight arrival with a bad gate, missing flight ID or vehicle-only status must fail canonical
# semantic validation.
def test_event_specific_rules(platform):
    config, _ = platform.config("alpha")
    flight = next(r for r in sample_rows("alpha", False) if r["eventType"] == "FlightArrived")
    for changed in ({"gateCode": "nonsense"}, {"operationalStatus": "Available"}, {"flightNumber": ""}):
        event, findings = normalize(flight | changed, config)
        assert event is None and findings[0].category == "INVALID_FIELD_COMBINATION"


# A successful corrected retry must supersede the earlier waiting copy so readiness no longer
# counts it as unresolved, while source history remains intact.
def test_corrected_pending_retry_supersedes_old_pending_records(platform):
    rows = sample_rows("alpha", False)
    scan = next(r for r in rows if r["eventType"] == "BagScanned")
    platform.ingest("alpha", encode([scan], "json"), "early")
    flight = next(r for r in rows if r["eventType"] == "FlightArrived")
    platform.ingest("alpha", encode([flight, scan], "json"), "retry")
    assert platform.readiness("alpha")["pending_records"] == 0
    assert platform.snapshot("alpha")["records"][0]["outcome"] == "superseded"


# Bad YAML, invalid timezone names, malformed regex patterns and invalid replacements must fail
# as readable setup errors before ingestion.
def test_invalid_customer_contracts_raise_readable_errors(platform):
    from ops_onboard.configuration import parse_config
    for invalid in ("mappings: [", "timezone: [", "[not, a, contract]"):
        with pytest.raises(ValueError):
            parse_config(invalid)
    config, _ = platform.config("alpha")
    for change in ({"timezone": "Mars/Olympus"}, {"flight_rewrites": [{"pattern": "[", "replacement": ""}]}, {"flight_rewrites": [{"pattern": "A", "replacement": "\\g<bad>"}]}):
        with pytest.raises(ValueError):
            parse_config(yaml.safe_dump(config.model_dump(mode="json") | change))
