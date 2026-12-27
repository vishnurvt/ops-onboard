"""The machine-facing side: keys, pushes, the event feed, status codes and telemetry."""
import json
import logging

import pytest
from fastapi.testclient import TestClient

from ops_onboard.api import MAX_REQUEST_BYTES, create_app
from ops_onboard.auth import ApiKeys
from ops_onboard.demo import sample_rows

OPERATOR = {"Authorization": "Bearer operator-key-for-tests"}
ALPHA = {"Authorization": "Bearer alpha-key-for-tests-only"}
KEYS = ApiKeys.parse("*=operator-key-for-tests, alpha=alpha-key-for-tests-only")


@pytest.fixture
def client(platform):
    with TestClient(create_app(platform, ApiKeys())) as client:
        yield client


@pytest.fixture
def secured(platform):
    with TestClient(create_app(platform, KEYS)) as client:
        yield client


def push(client, customer, rows, **kwargs):
    return client.post(f"/customers/{customer}/events", json={"events": rows}, **kwargs)


def test_push_reports_every_problem_row_and_is_safe_to_retry(client):
    rows = sample_rows("alpha", dirty=True)
    first = push(client, "alpha", rows).json()
    assert (first["accepted"], first["rejected"], first["unresolved"], first["conflicts"]) == (96, 4, 1, 1)
    bad_time = next(p for p in first["problems"] if p["event_id"] == "BAD-TIME")
    assert bad_time["category"] == "INVALID_TIMESTAMP" and bad_time["action"]
    assert rows[bad_time["row"] - 1]["eventId"] == "BAD-TIME"
    assert push(client, "alpha", rows).json()["accepted"] == 0


def test_push_works_for_an_airline_whose_files_are_csv(client):
    report = push(client, "bravo", sample_rows("bravo", dirty=False)).json()
    assert report["accepted"] == 96 and report["problems"] == []


def test_event_feed_pages_through_everything_once(client):
    push(client, "alpha", sample_rows("alpha", dirty=False))
    seen, after, more = [], 0, True
    while more:
        page = client.get("/customers/alpha/events", params={"after": after, "limit": 40}).json()
        seen += [event["event_id"] for event in page["events"]]
        after, more = page["next_after"], page["has_more"]
    assert len(seen) == len(set(seen)) == 96
    assert client.get("/customers/alpha/events", params={"after": after}).json() == {"events": [], "next_after": after, "has_more": False}
    scans = client.get("/customers/alpha/events", params={"event_type": "baggage_scan"}).json()["events"]
    assert len(scans) == 12 and {e["event_type"] for e in scans} == {"baggage_scan"}


def test_requests_without_a_valid_key_are_refused(secured):
    for headers in ({}, {"Authorization": "Bearer wrong-key-wrong-key"}):
        assert secured.get("/customers/alpha", headers=headers).status_code == 401
        assert push(secured, "alpha", [{}], headers=headers).status_code == 401
        assert secured.get("/metrics", headers=headers).status_code == 401
    assert secured.get("/health").status_code == 200


def test_airline_key_sends_and_reads_its_own_data_but_cannot_sign_itself_off(secured):
    assert push(secured, "alpha", sample_rows("alpha", dirty=False), headers=ALPHA).json()["accepted"] == 96
    assert secured.get("/customers/alpha/readiness", headers=ALPHA).status_code == 200
    assert [c["id"] for c in secured.get("/customers", headers=ALPHA).json()] == ["alpha"]
    assert secured.get("/customers/bravo/events", headers=ALPHA).status_code == 403
    assert push(secured, "bravo", [{}], headers=ALPHA).status_code == 403
    assert secured.post("/customers/alpha/certify", headers=ALPHA).status_code == 403
    assert secured.put("/customers/alpha/config", headers=ALPHA, json={"yaml": "{}"}).status_code == 403
    assert secured.post("/customers/alpha/issues/1/review", headers=ALPHA, json={"note": "x" * 20}).status_code == 403
    assert secured.get("/overview", headers=ALPHA).status_code == 403
    assert secured.post("/customers/alpha/certify", headers=OPERATOR).status_code == 200


def test_every_customer_route_requires_a_key(secured):
    open_routes = {"/health", "/ready"}
    for path, operations in secured.get("/openapi.json").json()["paths"].items():
        for method in operations:
            if path not in open_routes:
                response = secured.request(method, path.replace("{customer_id}", "alpha").replace("{issue_id}", "1"))
                assert response.status_code == 401, (method, path)


@pytest.mark.parametrize("text", ["alpha", "=long-enough-key-value", "alpha=short"])
def test_malformed_key_settings_stop_startup(text):
    with pytest.raises(RuntimeError):
        ApiKeys.parse(text)


def test_required_auth_without_keys_stops_startup(monkeypatch):
    monkeypatch.setenv("OPS_ONBOARD_REQUIRE_AUTH", "1")
    monkeypatch.delenv("OPS_ONBOARD_API_KEYS", raising=False)
    with pytest.raises(RuntimeError):
        ApiKeys.from_env()


def test_errors_use_the_status_a_client_can_act_on(client, platform):
    config = json.dumps(platform.config("alpha")[0].model_dump(mode="json"))
    assert client.get("/customers/nobody/events").status_code == 404
    assert client.post("/customers/alpha/issues/999/review", json={"note": "a long enough note"}).status_code == 404
    assert client.put("/customers/alpha/config", json={"yaml": config, "expected_version": 7}).status_code == 409
    assert client.post("/customers/alpha/events", content=b"{not json").status_code == 422
    assert client.post("/customers/alpha/events", content=b"x" * (MAX_REQUEST_BYTES + 1)).status_code == 413
    # No Content-Length: the stream itself has to be bounded.
    assert client.post("/customers/alpha/events", content=(b"x" * 1_000_000 for _ in range(6))).status_code == 413


def test_ready_fails_when_the_database_does_but_health_does_not(client, platform, monkeypatch):
    assert client.get("/ready").status_code == 200
    monkeypatch.setattr(platform, "ping", lambda: 1 / 0)
    assert client.get("/ready").status_code == 503
    assert client.get("/health").status_code == 200


def test_metrics_and_logs_describe_imports_without_payloads(client, caplog):
    logger = logging.getLogger("ops_onboard")
    logger.addHandler(caplog.handler)
    try:
        response = push(client, "alpha", sample_rows("alpha", dirty=True), headers={"X-Request-ID": "feed-42"})
    finally:
        logger.removeHandler(caplog.handler)
    assert response.headers["X-Request-ID"] == "feed-42"
    logged = [record.fields for record in caplog.records]
    assert any(f.get("request_id") == "feed-42" and f["route"] == "/customers/{customer_id}/events" for f in logged)
    assert "0012340000" not in json.dumps(logged)
    metrics = client.get("/metrics").text
    assert 'ops_onboard_records_total{customer="alpha",outcome="rejected"}' in metrics
    assert 'route="/customers/{customer_id}/events"' in metrics
