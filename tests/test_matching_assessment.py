import pytest
import yaml

from ops_onboard.demo import encode, sample_rows
from ops_onboard.matching import profile


# Recognize representative synonyms and value patterns while flagging competing flight columns
# and incompatible values. Require ranked explanations rather than opaque scores alone.
def test_explainable_schema_matching_and_ambiguity():
    rows = [{"fltNum": "AL100", "flight_no": "AL100", "flightNumber": "AL100", "event_ts": "2026-10-20T14:00:00Z", "bagTag": "0012340001", "stand": "A12", "opaque": "unknown", "bad": {"id": 1}}]
    result = profile(rows)
    mapping = {s["source_field"]: s for s in result["suggestions"]}
    for name in ("fltNum", "flight_no", "flightNumber"):
        assert mapping[name]["candidates"][0]["canonical_field"] == "flight_id"
        assert mapping[name]["candidates"][0]["score"] >= 90
        assert any("Competing" in note for note in mapping[name]["warnings"])
    assert mapping["event_ts"]["candidates"][0]["canonical_field"] == "occurred_at"
    assert mapping["stand"]["candidates"][0]["canonical_field"] == "gate"
    assert mapping["bagTag"]["candidates"][0]["canonical_field"] == "baggage_id"
    assert mapping["bad"]["warnings"] and mapping["opaque"]["warnings"]
    assert all(len(s["candidates"]) == 3 and s["candidates"][0]["explanation"] for s in mapping.values())


# Follow each customer from no data through accepted ingestion and current passed checks to
# technical review. A replay must stale the saved assessment until checks are run again.
@pytest.mark.parametrize("customer,ext", [("alpha", "json"), ("bravo", "csv")])
def test_end_to_end_clean_ingestion_certification_readiness(platform, customer, ext):
    assert platform.readiness(customer)["status"] == "NOT STARTED"
    before = platform.certify(customer)
    assert any(c["status"] == "Not evaluated" for c in before["checks"])
    report = platform.ingest(customer, encode(sample_rows(customer, False), ext), "clean")
    assert report["accepted"] == 96
    assert platform.readiness(customer)["status"] == "IN PROGRESS"
    certification = platform.certify(customer)
    assert all(c["status"] == "Passed" for c in certification["checks"]), certification
    assert platform.readiness(customer)["status"] == "READY FOR TECHNICAL REVIEW"
    assert "aviation safety" in platform.report(customer)
    platform.ingest(customer, encode(sample_rows(customer, False), ext), "replay")
    assert platform.readiness(customer)["certification_stale"]
    platform.certify(customer)
    assert platform.readiness(customer)["status"] == "READY FOR TECHNICAL REVIEW"


# Engine safeguards may pass while customer data remains blocked. Removing a required mapping
# must create a concrete blocker and invalidate previous check evidence.
def test_config_changes_and_diagnostics_block_readiness(platform):
    platform.ingest("alpha", encode(sample_rows("alpha"), "json"), "bad")
    report = platform.certify("alpha")
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["Referential integrity"]["status"] == "Failed"
    assert checks["Open diagnostics"]["status"] == "Failed"
    assert checks["Batch recovery"]["status"] == "Passed"
    config, version = platform.config("alpha")
    updated = config.model_dump(mode="json")
    del updated["mappings"]["baggage_id"]
    platform.save_configuration(yaml.safe_dump(updated), "alpha", version)
    result = platform.readiness("alpha")
    assert result["status"] == "BLOCKED" and result["certification_stale"]
    assert any("baggage_id" in b for b in result["blockers"])


# Turning off dependency enforcement cannot earn readiness merely because records were accepted.
# The acceptance framework requires the policy to be enabled.
def test_reference_policy_cannot_bypass_readiness(platform):
    config, version = platform.config("alpha")
    updated = config.model_dump(mode="json") | {"strict_references": False}
    platform.save_configuration(yaml.safe_dump(updated), "alpha", version)
    platform.ingest("alpha", encode(sample_rows("alpha", False), "json"), "clean")
    platform.certify("alpha")
    assert platform.readiness("alpha")["status"] == "BLOCKED"


# Review notes cannot dismiss waiting dependencies or convert a malformed latest batch into a
# clean one. Readiness continues to reflect actual record outcomes.
def test_review_audit_does_not_repair_latest_bad_run(platform):
    platform.ingest("alpha", encode(sample_rows("alpha"), "json"), "bad")
    issues = platform.snapshot("alpha")["issues"]
    for issue in issues:
        if issue["category"] == "UNKNOWN_FLIGHT_REFERENCE":
            with pytest.raises(ValueError, match="Reconcile"):
                platform.disposition("alpha", issue["id"], "Intentional source exclusion")
        else:
            platform.disposition("alpha", issue["id"], "Reviewed synthetic fixture exclusion")
    platform.certify("alpha")
    assert platform.readiness("alpha")["status"] == "BLOCKED"


# Demonstrate the full correction path for both airlines: five fixes, one recovered dependency
# and explained exclusions. Assert both technical readiness and retained source/accepted
# inventory counts.
@pytest.mark.parametrize("customer,ext", [("alpha", "json"), ("bravo", "csv")])
def test_demo_recovery_reaches_review_without_erasing_history(platform, tmp_path, customer, ext):
    from ops_onboard.demo import generate
    generate(tmp_path)
    platform.ingest(customer, encode(sample_rows(customer), ext), "dirty")
    recovery = (tmp_path / f"{customer}_recovery.{ext}").read_bytes()
    assert platform.ingest(customer, recovery, "recovery")["accepted"] == 5
    assert platform.reconcile(customer)["accepted"] == 1
    for issue in platform.snapshot(customer)["issues"]:
        if issue["state"] == "open" and issue["severity"] == "error":
            platform.disposition(customer, issue["id"], "Verified correction record and intentional conflict fixture exclusion")
    platform.certify(customer)
    snapshot = platform.snapshot(customer)
    assert snapshot["readiness"]["status"] == "READY FOR TECHNICAL REVIEW"
    assert len(snapshot["records"]) == 108
    assert len(snapshot["events"]) == 102
    assert any(i["state"] == "reviewed" for i in snapshot["issues"])


# Records accepted while reference checks were disabled must still be checked when the policy is
# restored. Replaying them does not conceal dangling accepted references.
def test_reenabling_references_checks_already_accepted_inventory(platform):
    config, version = platform.config("alpha")
    updated = config.model_dump(mode="json") | {"strict_references": False}
    platform.save_configuration(yaml.safe_dump(updated), "alpha", version)
    scan = next(r for r in sample_rows("alpha", False) if r["eventType"] == "BagScanned")
    platform.ingest("alpha", encode([scan], "json"), "unsafe-policy")
    platform.save_configuration(yaml.safe_dump(config.model_dump(mode="json")), "alpha", 2)
    platform.ingest("alpha", encode([scan], "json"), "replay-with-enforcement")
    cert = platform.certify("alpha")
    reference_check = next(c for c in cert["checks"] if c["name"] == "Referential integrity")
    assert reference_check["status"] == "Failed"
    assert "1 accepted events" in reference_check["evidence"]
    assert platform.readiness("alpha")["status"] != "READY FOR TECHNICAL REVIEW"
