"""Smoke-check a running stack over real HTTP: scripts/verify_http.py [api URL] [workspace URL].

Everything is read-only except the push, which sends an event that is already in the demo data and
must therefore come back as a duplicate.
"""
import json
import sys
from urllib.request import Request, urlopen

API = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
WORKSPACE = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:8501"


def call(url: str, body: dict | None = None) -> str:
    request = Request(url, json.dumps(body).encode() if body else None, {"Content-Type": "application/json"})
    with urlopen(request, timeout=10) as response:
        print(f"PASS {request.get_method()} {url}")
        return response.read().decode()


def main() -> None:
    call(f"{WORKSPACE}/_stcore/health")
    call(f"{WORKSPACE}/")
    assert json.loads(call(f"{API}/health")) == {"status": "ok"}
    assert json.loads(call(f"{API}/ready")) == {"status": "ready"}
    assert "Offline API explorer" in call(f"{API}/docs")
    assert "/customers/{customer_id}/events" in json.loads(call(f"{API}/openapi.json"))["paths"]
    assert {"alpha", "bravo"} <= {row["customer_id"] for row in json.loads(call(f"{API}/overview"))}
    page = json.loads(call(f"{API}/customers/alpha/events?limit=1"))
    event = page["events"][0]
    record = next(r for r in json.loads(call(f"{API}/customers/alpha"))["records"] if r["id"] == event["source_record_id"])
    report = json.loads(call(f"{API}/customers/alpha/events", {"events": [record["payload"]]}))
    assert (report["accepted"], report["duplicates"]) == (0, 1), report
    assert "ops_onboard_records_total" in call(f"{API}/metrics")


if __name__ == "__main__":
    main()
