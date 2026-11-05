# Read-only smoke checks complement in-process tests by exercising actual loopback HTTP servers.
# Start both interfaces before running this script.

"""Read-only loopback smoke checks. Start run.py before executing this script."""
import json
from urllib.request import urlopen


# Check seven actual HTTP responses with timeouts and expected content. HTTP 200 alone is
# insufficient for docs and customer discovery; validate those payloads too.
def main():
    for url in (
        "http://127.0.0.1:8501/_stcore/health",
        "http://127.0.0.1:8501/",
        "http://127.0.0.1:8000/health",
        "http://127.0.0.1:8000/docs",
        "http://127.0.0.1:8000/openapi.json",
        "http://127.0.0.1:8000/customers",
        "http://127.0.0.1:8000/customers/alpha/readiness",
    ):
        with urlopen(url, timeout=10) as response:
            assert response.status == 200
            body = response.read()
            if url.endswith("/docs"):
                assert b"Offline API explorer" in body
            if url.endswith("/customers"):
                assert {"alpha", "bravo"} <= {c["id"] for c in json.loads(body)}
            print(f"PASS {url}")


if __name__ == "__main__":
    main()
