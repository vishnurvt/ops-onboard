# Ops Onboard

[![Tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

**Turn a new customer's messy operational data into a feed you can trust, and know exactly what is still blocking go-live.**

Python · FastAPI · PostgreSQL · SQLAlchemy · Pydantic · pandas · Streamlit · Docker · Prometheus · GitHub Actions

Products that run on their customers' data share a slow step before go-live. Each customer names, formats and times things differently, so someone has to work out what every column means, find the rows that are wrong, explain them to the customer, and decide when the feed can be trusted.

Ops Onboard is an engine for that work, with a workspace for the people doing it and an API for the systems on either side. Every onboarding follows the same path:

**suggest a mapping → approve it → import → explain failures → recover late data → prove readiness**

It comes with a complete worked example, **airport operations**, which puts all of this to the test. One airline sends JSON with `flightNumber: "AL-100"` in UTC. The next sends CSV with `flight_no: B_0200` in Chicago local time. Bags get scanned before their flight exists in the data. Both feeds come out as the same clean, traceable events.

![Onboarding overview: one airline blocked and one ready for review, with the next actions and main causes of problems](docs/images/overview.png)

## What it does

- **Maps unfamiliar data.** It ranks likely matches from column names and sample values, shows its reasons, and pre-fills only the clear ones. An engineer approves the setup, which is saved as a new version. The next customer with the same kinds of records needs a setup, not code.
- **Explains every failure.** A bad row never sinks the file. Each one keeps its original data, the reason it failed and what to do next.
- **Handles real delivery problems.** Repeated files are safe, changed records are flagged instead of overwritten, and rows that arrive before the data they depend on wait and are recovered later.
- **Proves readiness.** Acceptance checks run the customer's own setup through replayed, malformed, out-of-order and conflicting data. Any later change marks the result as stale.
- **Connects both ends.** Customers can push records over HTTP, and downstream systems read one clean, ordered feed.

| Review the suggested mapping | See what failed and why |
|---|---|
| ![Suggested mappings for an unfamiliar airline, with example values](docs/images/review.png) | ![A bag scan held back because its flight has not arrived, with the next step, possible causes and original record](docs/images/results.png) |

## One engine, different onboardings

| Onboarding | Records coming in | What has to line up | Status |
|---|---|---|---|
| **Airlines to an airport platform** | Flights, bags, gates, vehicles | A bag scan needs its flight | **Included** |
| Carriers to a logistics platform | Pickups, scans, deliveries | A delivery needs its shipment | Needs its own definitions |
| Businesses to a finance platform | Invoices, payments, credits | A payment needs its invoice | Needs its own definitions |
| Providers to a healthcare platform | Claims, remittances | A remittance needs its claim | Needs its own definitions |

What stays the same is the engine: versioned setups, safe replays, conflict detection, recovery, issue tracking, readiness checks, access control and the event feed. What changes is the definition of a record: its types, required fields, vocabulary and dependencies.

Airports are the only definitions included today, and they are written in Python rather than configuration. The engineering notes show [where that line falls and what a new kind of onboarding needs](docs/ENGINEERING.md#adding-another-kind-of-onboarding).

## Measured results

| | First version | Now |
|---|---|---|
| Import 10,000 rows on top of 6,000 existing | 91 s | **2.7 s** |
| Fields pre-filled correctly on unseen feeds | 35% | **54%** |
| Pre-filled fields that were wrong on those feeds | 0 | **0** |

The rewritten importer was checked against the first version on 600 randomized imports (19,877 rows, on both databases) and produced identical results. The mapping figures come from five hand-labelled fictional feeds held out from tuning, so read them as a regression check rather than a forecast. [How these were measured](docs/ENGINEERING.md#evidence).

## What's inside

| Area | In this project | Where |
|---|---|---|
| Schema mapping | Ranked, explained suggestions, scored against labelled feeds | [`matching.py`](ops_onboard/matching.py), [`evals/`](evals/mapping_feeds.yaml) |
| Data pipeline (ETL) | Parse, normalize and validate, then load in one transaction; safe to replay | [`ingestion.py`](ops_onboard/ingestion.py) |
| Data contracts | Validated, versioned setup for each customer; stale edits are refused | [`domain.py`](ops_onboard/domain.py), [`configuration.py`](ops_onboard/configuration.py) |
| Data quality and lineage | Every event traces to its source row, and every failure has a cause and a fix | [`diagnostics.py`](ops_onboard/diagnostics.py), [`assessment.py`](ops_onboard/assessment.py) |
| SQL | Window functions for quality trends, first-to-latest change and main causes | [`insights.py`](ops_onboard/insights.py) |
| PostgreSQL | Locking per customer, consistent report snapshots, bulk writes | [`service.py`](ops_onboard/service.py), [`db.py`](ops_onboard/db.py) |
| REST API | HTTP push, resumable event feed, useful status codes, OpenAPI schema | [`api.py`](ops_onboard/api.py) |
| Multi-tenant access | Keys limited to one customer; customers cannot approve themselves | [`auth.py`](ops_onboard/auth.py) |
| Observability | Prometheus metrics, JSON logs with request IDs, health and readiness probes | [`telemetry.py`](ops_onboard/telemetry.py) |
| Delivery | Docker Compose stack; CI covers SQLite, PostgreSQL and the running stack | [`compose.yaml`](compose.yaml), [`tests.yml`](.github/workflows/tests.yml) |

## Try it

With Docker:

```sh
docker compose up --build
```

Or with Python 3.11+:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt    # Windows: .venv\Scripts\python.exe
.venv/bin/python run.py
```

Open the [workspace](http://localhost:8501) or the [API explorer](http://localhost:8000/docs). Both options load the airport example with two fictional airlines, and neither needs an account or outside service. Docker uses PostgreSQL; Python on its own uses a local SQLite file. If a port is taken, set `API_PORT` or `WORKSPACE_PORT`.

**A five-minute tour of the airport example:** both airlines start out blocked. Get Bravo to ready:

1. Open **Onboarding overview** to see what is blocking Bravo, then choose **Import a file for this airline**.
2. Under **Try an example instead**, pick *Bravo · corrections and missing flight*, review the setup and import it.
3. Choose **Retry waiting records**. The bag scan that was waiting for its flight is recovered.
4. Under **Needs attention**, show **All airline imports**. Add a review note to the two errors that remain: a row with no ID and a conflicting duplicate.
5. Open **Integration checks** and refresh them. Bravo is now ready for technical review.

To see mapping suggestions, add a new airline and use the *Unfamiliar fields* example.

## Use it from another system

A customer pushes records under its own field names. In the airport example, that is an airline:

```sh
curl -X POST localhost:8000/customers/alpha/events -H 'Content-Type: application/json' -d '{"events": [
  {"eventId": "EVT-9001", "eventType": "FlightArrived", "eventTime": "2026-10-20T14:00:00Z",
   "operationalStatus": "Arrived", "flightNumber": "AL-900", "gateCode": "A1"},
  {"eventId": "EVT-9002", "eventType": "BagScanned", "eventTime": "20 Oct, 2pm",
   "operationalStatus": "Scanned", "flightNumber": "AL-900", "bagTag": "0012349001"}]}'
```

```jsonc
{ "total": 2, "accepted": 1, "rejected": 1,   // some fields omitted
  "problems": [{ "row": 2, "event_id": "EVT-9002", "category": "INVALID_TIMESTAMP",
                 "message": "Invalid isoformat string: '20 Oct, 2pm'",
                 "action": "Correct the timestamp or configured format/timezone. ..." }] }
```

The response explains each problem row, and sending the same batch again is safe.

Downstream, every customer's events have the same shape. A reader resumes from the last cursor it stored:

```sh
curl 'localhost:8000/customers/alpha/events?after=0&limit=500'
```

Set `OPS_ONBOARD_API_KEYS` to require keys. A customer's key can send and read only its own data, and it cannot approve its own integration.

## How it works

```mermaid
flowchart LR
    F[CSV / JSON file] --> W[Streamlit workspace]
    A[Customer system] -->|push| API[FastAPI]
    W --> S[Shared service]
    API --> S
    S --> M[Suggest mapping] --> C[(Approved, versioned setup)]
    S --> N[Normalize and validate] --> D[(SQLite or PostgreSQL)]
    C --> N
    D --> R[Acceptance checks and readiness]
    D -->|cursor feed| X[Downstream systems]
```

The workspace, API and command line call the same service, so a rule behaves the same wherever it is used. [Engineering notes](docs/ENGINEERING.md) cover the event model, the consistency guarantees and the reasons behind the main decisions. The [workflow guide](docs/GUIDED-UI.md) covers the workspace.

## Limits

- Airport operations is the only example included. Its airlines and records are fictional, and its checks are technical acceptance only, not aviation safety certification.
- The API supports keys, but the workspace has no sign-in. Run it on a trusted machine or behind an authenticating proxy.
- Files are flat CSV or JSON, up to 5 MB and 10,000 rows, and are processed during the request.
- The workspace loads a customer's full history to display it. The API's event feed is paged.

## Development

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check .
python -m ops_onboard eval          # mapping quality
python scripts/benchmark.py        # import speed
```

Set `OPS_ONBOARD_TEST_POSTGRES_URL` to run the same tests on PostgreSQL. CI runs them with SQLite on Linux and Windows and with PostgreSQL on Linux, then starts the Docker stack and checks it over HTTP.

[MIT licence](LICENSE)
