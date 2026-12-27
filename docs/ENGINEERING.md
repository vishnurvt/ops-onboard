# Engineering notes

Ops Onboard is a customer data onboarding engine. These notes explain it through the included example, airport operations, where each customer is an airline.

## The airport event model

Every accepted event has an ID, a type, a UTC time and a status. Each type then needs its own identifiers:

| Type | Also required |
|---|---|
| `flight_arrival`, `flight_departure`, `gate_change` | flight, gate |
| `baggage_scan` | flight, bag |
| `baggage_transfer` | flight, bag, vehicle |
| `vehicle_status` | vehicle |
| `mission_assigned`, `mission_completed` | mission, flight, vehicle |

An airline's setup is a validated YAML document: column mappings, code translations, time format and zone, and identifier cleanup rules. It cannot contain code. Adding an airline that uses these types needs only a setup; a new type means extending `domain.py`.

## What happens to a row

| Outcome | Meaning |
|---|---|
| accepted | Valid, and saved as a normalized event |
| duplicate | Same ID and same content as an accepted event |
| conflict | Same ID but different content; the accepted event is kept |
| rejected | Failed validation; the reason and next step are recorded |
| unresolved | Valid, but refers to a flight, vehicle or mission not seen yet |
| superseded | Was unresolved, and a corrected copy has since been accepted |

Every row is stored with its original payload whatever its outcome, and each accepted event links back to its source row.

## Decisions

**Good rows import even when others fail.** Airlines cannot always resend a file quickly. The whole batch is still one transaction, so a crash leaves nothing half-written.

**Accepted events never change.** A changed event under the same ID is reported as a conflict, because the sender and the setup are both possible causes and guessing would hide the problem. Corrections use a new ID.

**Rows may arrive in any order.** The importer repeats passes over waiting rows until one adds nothing. References accepted during a pass count from the next pass, so when two rows share an ID the winner depends on their dependencies, not on their position in the file.

**Ambiguous local times are rejected.** When clocks go back, 01:30 happens twice. The importer asks for an offset instead of picking one.

**A tie is not a suggestion.** If two columns fit a field about equally well, neither is pre-filled. A confident wrong guess is worse than a blank, because a reviewer is likely to accept it.

**Mapping is rule-based.** The rules run offline, give the same answer every time, and can state their reasons. `ops_onboard eval` scores any matcher that returns the same suggestions, so a model-based one could be compared on the same feeds.

**One writer at a time, per customer on PostgreSQL.** Checking for a duplicate and then inserting must not race. SQLite locks the database with `BEGIN IMMEDIATE`. PostgreSQL takes an advisory lock for one customer, so a large import does not hold up the others. The lock has to be the first statement under READ COMMITTED: under REPEATABLE READ the snapshot would predate the wait and miss the previous writer's commit. Reports do use REPEATABLE READ, so their totals agree with each other.

**The event cursor is the row ID.** Sequence IDs are normally unsafe as cursors, because a lower ID can commit after a higher one. Here each customer's writes are serialized, so within one customer that cannot happen.

**A customer cannot approve itself.** Its key can push events and read results. Changing a setup, reviewing an issue and running acceptance checks need an operator key. The Docker image will not start without keys unless told to; the local Compose file does so and publishes ports on this machine only.

**Liveness and readiness are separate.** `/health` ignores the database, so an outage does not cause healthy API processes to be restarted. `/ready` checks it.

## Readiness

| Status | When |
|---|---|
| Not started | Nothing imported |
| Blocked | Open errors, waiting rows, missing mappings, reference checks turned off, or a latest import with rejected or conflicting rows |
| In progress | None of the above, but the current setup lacks an import or passing, up-to-date checks |
| Ready for technical review | Everything passes for the current setup and data |

Checks combine the airline's stored history with live tests of its setup in a throwaway in-memory database: rows in reverse dependency order, a full replay, a malformed row beside a valid one, and a changed event under an existing ID. Each result stores a fingerprint of the setup, events, row outcomes and issues. If any of them changes, the result is stale.

A review note records why an issue was accepted. It cannot clear a waiting row or make a bad import pass.

## Evidence

**Import speed.** `python scripts/benchmark.py`, SQLite, same machine:

| Rows | Already stored | Original | Now |
|---|---|---|---|
| 1,000 | 0 | 1.70 s | 0.24 s |
| 5,000 | 1,000 | 16.62 s | 1.26 s |
| 10,000 | 6,000 | 90.71 s | 2.69 s |

The original looked up each row separately and reloaded all accepted events on every pass, so time grew with history. The importer now reads what a batch needs once, keeps it current in memory and writes in bulk. On a local PostgreSQL container the last case took 8.4 s.

**Same results.** Tests alone did not show the rewrite was safe. 600 randomized imports with duplicates, conflicts, bad values and missing references went through both versions. The first attempt handled four of 19,877 rows differently, which led to the pass rule described above. After the fix, all records, events, issues and checks matched on SQLite and PostgreSQL.

**Mapping quality.** `python -m ops_onboard eval`, on the fictional feeds in [`evals/mapping_feeds.yaml`](../evals/mapping_feeds.yaml):

| | Tuning (3 feeds, 22 fields) | Held out (5 feeds, 37 fields) |
|---|---|---|
| Right field ranked first | 86% → 95% | 84% → 86% |
| Fields pre-filled correctly | 23% → 86% | 35% → 54% |
| Pre-filled fields that were right | 100% → 100% | 100% → 100% |

The gap between the two groups is the honest part: vocabulary learned from a few feeds carries over only partly. Most remaining misses are left blank for the engineer, such as `BAY` for gate or `OPCD` for event type. The set is small and was written alongside the matcher, not collected from real airlines. The held-out feeds have now been looked at, so further tuning needs new ones.

**Tests.** The suite uses real databases, HTTP routing and the Streamlit script runner. It covers both airline formats, daylight-saving edge cases, concurrent and parallel imports, tenant isolation, key scopes on every route, values a database cannot store, stale edits, recovery and the path from first import to ready.

## Adding another kind of onboarding

The lifecycle carries over: propose a mapping, approve it, import, explain, recover, prove readiness. What a record means does not, so today a new kind of onboarding is a code change in known places rather than a setting.

| The engine, reusable as it is | The airport definitions, to replace |
|---|---|
| Transactions, locking and storage of runs, rows, issues and checks | Event types, statuses and required fields in `domain.py` |
| Versioned setups and stale-edit protection | Synonyms, telling words and value patterns in `matching.py` |
| Outcomes, duplicate and conflict handling, repeated passes | Which record depends on which, and identifier cleanup, in `ingestion.py` |
| Readiness rules, fingerprints and review notes | Sample identifiers in `assessment.py`, and advice text in `diagnostics.py` |
| API keys, event feed, metrics, logs and quality queries | Three lookup columns on the events table in `db.py` |
| Upload, review and results flow | Labels and help text in `workflow.py` and `guided_ui.py`, plus the demo data |

The dependency rules are the part most worth generalizing first. They are written as code for flights, vehicles and missions; declaring them beside the event types would let the importer and the checks work from one description. A second real example should drive that design, because one is not enough to know the right shape.

## Using the API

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

## Operating it

| Setting | Purpose |
|---|---|
| `OPS_ONBOARD_DB_URL` | `sqlite:///path.db` or `postgresql://user:password@host/db`. Defaults to `data/ops_onboard.db` |
| `OPS_ONBOARD_API_KEYS` | Comma-separated `scope=key` pairs. The scope is a customer ID, or `*` for operators |
| `OPS_ONBOARD_REQUIRE_AUTH` | Set to `1` to refuse to start without keys. The Docker image does this |

`/metrics` exposes row outcomes by airline, import time and request time by route. Logs are JSON lines carrying a request ID, taken from `X-Request-ID` when the caller sends one. Neither includes record contents.

`/overview` and `/customers/{id}/quality` report how usable each airline's first and latest files were, the time from first import to ready, and the causes behind most problems. The queries are in [`insights.py`](../ops_onboard/insights.py).

## Code map

| Module | Responsibility |
|---|---|
| `domain.py` | Event model and customer setup contract |
| `matching.py`, `evaluation.py` | Mapping suggestions, and scoring them |
| `ingestion.py`, `diagnostics.py` | Parse, normalize, validate, recover and explain |
| `assessment.py`, `insights.py` | Acceptance checks, readiness and onboarding measures |
| `service.py`, `db.py`, `configuration.py` | Transactions, storage and versioned setups |
| `api.py`, `auth.py`, `telemetry.py` | HTTP interface, keys, metrics and logs |
| `guided_ui.py`, `workflow.py` | Workspace screens and draft preparation |

## Development

```sh
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m ruff check .
python -m ops_onboard eval          # mapping quality
python scripts/benchmark.py        # import speed
```

Set `OPS_ONBOARD_TEST_POSTGRES_URL` to run the same tests on PostgreSQL. CI runs them with SQLite on Linux and Windows and with PostgreSQL on Linux, then starts the Docker stack and checks it over HTTP.

## What I would do next

1. Move the record definitions and dependency rules out of code, and prove it with a second kind of onboarding.
1. Add sign-in to the workspace and record who approved each setup.
1. Move large imports to a background worker, and page the workspace's history.
1. Add nested JSON and scheduled SFTP or API pulls, driven by a real feed that needs them.
1. Adopt schema migrations before the first change to an existing column. Today only new tables and indexes are added automatically.
