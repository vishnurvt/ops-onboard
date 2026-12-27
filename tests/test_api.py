import yaml
from fastapi.testclient import TestClient

from ops_onboard.api import create_app
from ops_onboard.demo import encode, sample_rows


# Exercise real HTTP routing against an isolated service: discovery, upload, certification,
# readiness, tenant isolation and readable validation responses must agree with the direct
# service flow.
def test_api_full_customer_flow_and_error_responses(platform):
    with TestClient(create_app(platform)) as client:
        assert client.get("/health").json() == {"status": "ok"}
        assert "Offline API explorer" in client.get("/docs").text
        assert "cdn.jsdelivr" not in client.get("/docs").text
        assert len(client.get("/customers").json()) == 2
        payload = encode(sample_rows("alpha", False), "json")
        assert client.post("/profile?source_format=json", files={"file": ("a.json", payload)}).json()["records"] == 96
        result = client.post("/customers/alpha/ingest", files={"file": ("a.json", payload)})
        assert result.status_code == 200 and result.json()["accepted"] == 96
        assert client.post("/customers/alpha/certify").status_code == 200
        assert client.get("/customers/alpha/readiness").json()["status"] == "READY FOR TECHNICAL REVIEW"
        assert client.get("/customers/bravo").json()["events"] == []
        assert client.get("/customers/alpha/report").status_code == 200
        assert client.post("/customers/alpha/ingest", files={"file": ("bad.json", b"oops")}).status_code == 422
        assert client.get("/customers/missing").status_code == 404
        cfg, _ = platform.config("alpha")
        assert client.put("/customers/alpha/config", json={"yaml": yaml.safe_dump(cfg.model_dump(mode="json")), "expected_version": 1}).json()["version"] == 2
        assert client.put("/customers/alpha/config", json={"yaml": "[bad]", "expected_version": 2}).status_code == 422
        assert client.put("/customers/alpha/config", json={"yaml": "mappings: [", "expected_version": 2}).status_code == 422
