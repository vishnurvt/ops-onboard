# Ops Onboard

[![Tests](../../actions/workflows/tests.yml/badge.svg)](../../actions/workflows/tests.yml)

**Turn a new customer's messy operational data into a feed you can trust, and know exactly what is still blocking go-live.**

Every new customer names, formats and times their data differently. Ops Onboard is an engine for getting that data live: it suggests how to map it, explains every bad row, recovers late records and checks when the feed is ready. It comes with a complete worked example, **airport operations**.

*10,000-row imports cut from 91 s to 2.7 s, with identical results across 600 randomized imports.*

Python · FastAPI · PostgreSQL · SQLAlchemy · Pydantic · pandas · Streamlit · Docker · Prometheus · GitHub Actions

![Demo: an unfamiliar file is mapped, a blocked airline's failures are explained and corrected, and the airline becomes ready for technical review](docs/images/demo.gif)

## Measured results

| | First version | Now |
|---|---|---|
| Import 10,000 rows on top of 6,000 existing | 91 s | **2.7 s** |
| Fields pre-filled correctly on unseen feeds | 35% | **54%** |
| Pre-filled fields that were wrong on those feeds | 0 | **0** |

Import times are on SQLite. The mapping figures come from five hand-labelled fictional feeds held out from tuning, so read them as a regression check, not a forecast. [How these were measured](docs/ENGINEERING.md#evidence).

## What it does

- **Maps unfamiliar data.** It ranks likely matches from column names and sample values, and pre-fills only the clear ones. An engineer approves each versioned setup, so the next customer with the same kinds of records needs no new code.
- **Explains every failure.** A bad row never sinks the file. It keeps its original data, the reason it failed and what to do next.
- **Handles real delivery problems.** Repeated files are safe, changed records are flagged instead of overwritten, and early rows wait for the data they depend on.
- **Proves readiness.** Checks run the customer's own setup against replayed, malformed, out-of-order and conflicting data. Any later change marks the result as stale.
- **Connects both ends.** Customers push records over HTTP, and downstream systems read one clean, ordered feed. [See the API examples](docs/ENGINEERING.md#using-the-api).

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

## One engine, different onboardings

| Onboarding | Records coming in | What has to line up | Status |
|---|---|---|---|
| **Airlines to an airport platform** | Flights, bags, gates, vehicles | A bag scan needs its flight | **Included** |
| Carriers to a logistics platform | Pickups, scans, deliveries | A delivery needs its shipment | Needs its own definitions |
| Businesses to a finance platform | Invoices, payments, credits | A payment needs its invoice | Needs its own definitions |

The engine stays the same: versioned setups, safe replays, recovery, readiness checks and the event feed. The record definitions change. Airports are the only ones included today, and they are written in Python. [What a new kind of onboarding needs](docs/ENGINEERING.md#adding-another-kind-of-onboarding).

## Try it

```sh
docker compose up --build
```

Or with Python 3.11+ and no Docker:

```sh
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt    # Windows: .venv\Scripts\python.exe
.venv/bin/python run.py
```

Open the [workspace](http://localhost:8501) or the [API explorer](http://localhost:8000/docs). Two fictional airlines are loaded, and no account is needed. The [five-minute tour](docs/GUIDED-UI.md#a-five-minute-tour) takes one of them from blocked to ready.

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

The workspace, API and command line share one service, so a rule behaves the same everywhere. The [engineering notes](docs/ENGINEERING.md) explain the main decisions and guarantees, and [how to run the tests](docs/ENGINEERING.md#development).

## Limits

- The airlines and records are fictional. Readiness means technical acceptance, not aviation safety certification.
- The API supports keys, but the workspace has no sign-in. Run it on a trusted machine or behind an authenticating proxy.
- Files are flat CSV or JSON, up to 5 MB and 10,000 rows, and are processed during the request.

[MIT licence](LICENSE)
