# AIRPORTOPS ONBOARD

**Intelligent Airline Integration & Customer Onboarding Platform**

A working, local-first implementation workspace for engineers onboarding airlines with incompatible operational feeds. AirportOps profiles unfamiliar data, proposes explainable field mappings, normalizes events through reusable customer configurations, and makes technical readiness traceable to actual integration evidence.

All airlines and operational records are fictional. Technical acceptance checks support integration review and are **not aviation safety certification or production approval**.

## Quick start

Python 3.11+; verified on Windows with Python 3.12. Commands execute from the repository root.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe run.py
```

The [dashboard](http://127.0.0.1:8501) and [interactive API documentation](http://127.0.0.1:8000/docs) become available after startup. `run.py` initializes deterministic demo data, starts both interfaces, and stops them on Ctrl+C. Initialization preserves existing customers, configuration versions, and history. No API keys or account setup are needed. After dependency installation, application processing works entirely offline; telemetry is disabled and no web fonts or CDN assets are used.

On macOS/Linux, the interpreter path is `.venv/bin/python`.

Independent commands:

```powershell
.\.venv\Scripts\python.exe -m airportops init
.\.venv\Scripts\python.exe -m airportops generate
.\.venv\Scripts\python.exe -m airportops demo
.\.venv\Scripts\python.exe -m streamlit run app.py
.\.venv\Scripts\python.exe -m uvicorn airportops.api:app --host 127.0.0.1 --port 8000
.\.venv\Scripts\python.exe -m airportops report --customer bravo
.\.venv\Scripts\python.exe -m pytest -q
```

`requirements-lock.txt` records the dependency snapshot verified with Python 3.12. `pip install -r requirements-lock.txt` installs that snapshot on Python 3.12; Python 3.11 installations use `requirements.txt` so the resolver selects compatible dependency versions. The optional API server and the UI each call the same Python service layer; the UI does not require an HTTP round trip to work.

## A guided three-step workflow

1. **Upload:** existing-airline selection or new-airline registration precedes CSV/JSON file selection from a local directory or drag-and-drop. A preview identifies the selected source. Alpha and Bravo datasets are available under **Try an example instead**. **Previous imports & airline comparison** provides historical results and customer comparison.
2. **Review setup:** source columns map to shared fields with supporting evidence, explicit activity/status translations, timestamp handling, and an original-versus-converted preview. Existing airline settings are reused. Uncertain codes remain **Report as unknown** and appear as errors in Results. Required mappings and translations must be supplied before import. A review acknowledgment enables **Save setup and import**.
3. **Results:** import outcomes, correction instructions, source traces, and a downloadable ZIP describe the processing result. **Retry waiting records** recovers dependencies across the airline. Technical checks run automatically after import and recovery; **Integration checks & technical review status** contains evidence, readiness and check history.

Advanced sections retain profiling/ranking evidence, identifier rewrite rules, aliases, full accepted-event tables and activity charts, configuration YAML/version history, reviewed exceptions and exports. They do not compete with the three primary steps.

The same file stays selected throughout review. Returning to Upload preserves a valid edited setup; **Clear selected file** starts over. Draft keys include customer and file contents so same-named files cannot share mapping state. Saving setup, importing records and running certification are one transaction. An unchanged setup does not create an unnecessary version; concurrent setup changes require a fresh review. Initialization preserves customer configuration and import history.

## Architecture

```mermaid
flowchart LR
    UI[Streamlit workspace] --> S[Shared Platform service]
    API[FastAPI REST API] --> S
    CLI[Demo / report CLI] --> S
    Y[Versioned customer YAML contract] --> N
    S --> P[CSV / JSON parser]
    P --> N[Config-driven normalizer]
    N --> V[Canonical & semantic validators]
    V --> DB[(SQLite / SQLAlchemy)]
    V --> D[Rule-based diagnostics]
    DB --> R[Certification & readiness]
    S --> M[Explainable schema profiler]
```

| Module | Responsibility |
|---|---|
| `airportops/domain.py` | Pydantic canonical events, family-specific requirements, adapter contract |
| `configuration.py` | YAML import, customer registration, versioned contract saves |
| `ingestion.py` | Parsing, normalization, validation, idempotency, dependency recovery |
| `db.py` | Tenant-scoped SQLAlchemy models and SQLite setup |
| `matching.py` | Pandas profiling and RapidFuzz/regex matching evidence |
| `diagnostics.py` | Extensible rule-based explanations and recommended actions |
| `assessment.py` | Sandbox probes, persisted checks, readiness rules and report |
| `service.py` | Shared transactional application operations |
| `api.py` / `app.py` | FastAPI interface / Streamlit entry point |
| `guided_ui.py` / `workflow.py` | Three-step workspace, draft preparation, contextual guidance and exports |

### Canonical event contract

Every accepted event has `event_id`, `event_type`, `occurred_at` (UTC), and `status`. Optional identifiers become required according to event family:

| Family | Additional required fields |
|---|---|
| `flight_arrival`, `flight_departure`, `gate_change` | `flight_id`, `gate` |
| `baggage_scan` | `flight_id`, `baggage_id` |
| `baggage_transfer` | `flight_id`, `baggage_id`, `vehicle_id` |
| `vehicle_status` | `vehicle_id` |
| `mission_assigned`, `mission_completed` | `mission_id`, `flight_id`, `vehicle_id` |

Statuses are validated against each event family. Gates use a representative letter + 1–3 digit convention. Identifiers are string scalars, preserving baggage leading zeros. Flight identifiers use customer-configured cleanup rules. Every input row retains its original payload, normalized representation when available, run/row identifiers and outcome. Accepted events link directly to the input record.

### Persistence and safeguards

- Default database: `data/airportops.db`, created automatically and excluded from source control. `AIRPORTOPS_DB_URL=sqlite:///...` selects an independent workspace.
- Uniqueness is `(customer_id, event_id)`; lookups and recovery remain tenant-scoped. SQLite `BEGIN IMMEDIATE` serializes writers across UI/API processes. Database uniqueness also enforces accepted-event idempotency.
- Same ID + identical canonical content is a **duplicate**. Same ID + changed canonical content is a **conflict**. Source-only metadata changes that do not affect canonical content are duplicates; both payloads remain in record history. Accepted history is immutable. Corrections use a reviewed new event ID.
- Each batch is atomic, but invalid rows are recorded rather than aborting good rows. Entirely unparsable files fail before creating a run. Inputs are limited to UTF-8 CSV/JSON, 5 MB, and 10,000 rows.
- Explicit offsets normalize to UTC. Bravo's naive local timestamps use `America/Chicago`. Ambiguous and nonexistent DST times are rejected; they are never silently guessed. Offset-aware Bravo timestamps require a corresponding offset-aware format or ISO parsing policy.
- A fixed-point pass handles dependencies anywhere within a batch. Unknown flights, vehicles and mission assignments retain normalized records as **unresolved**, with actionable warnings. Reconciliation later accepts them once dependencies arrive. A corrected retry supersedes previous pending copies of the same source ID.
- Run counters preserve original ingestion outcomes. Current record outcomes and issue lifecycle record later reconciliation. Open dependency records still block readiness even though their diagnostics have warning severity.
- Contract updates never rewrite accepted records. Every run stores an immutable full configuration snapshot. Configuration saves require the current version to prevent accidental overwrites.

## Sample integration scenarios

Initialization seeds Alpha and Bravo with 103 records each: 96 accepted, 4 rejected, 1 unresolved, 1 duplicate and 1 conflict. Eight event families cover twelve flights. Existing history and configuration versions are retained.

| Scenario | Guided workflow |
|---|---|
| Alpha JSON / Bravo CSV | Choose the airline, expand **Try an example instead**, select its clean example, and click **Use this example**. Continue, review, acknowledge and import. An initialized demo reports 96 already-imported records; a fresh airline imports new events. |
| Unfamiliar fields | Load `unfamiliar.json` and continue. Open **Why these suggestions? / File profile** for candidates and explanations. Review activity codes and timestamps in the same step. |
| Bad data | Import an operations example. **Needs attention** explains malformed timestamps, unknown references and conflicts beside their records. |
| Idempotency | Import the clean source repeatedly. Accepted inventory is unchanged; each import keeps its own traceable report. |
| Mapping change | Under Alpha, import `alpha_mapping_v1.json` with gateCode. Import `alpha_mapping_v2.json`, changing **Gate** to alternateGate during review. It produces C21 without an engine edit. Replaying the first event under the changed setup produces a conflict. |
| Certification / readiness | Open **Integration checks & technical review status** in Results. Checks run after import. Use **Refresh integration checks** after advanced setup edits or issue reviews. |
| Export | **Download results** provides a ZIP with the selected import and source records, plus airline-wide diagnostics/events, latest certification, readiness Markdown and active YAML. Source scope is explained beside the control. |

### Recover a blocked demo customer

Recovery uses the approved customer setup and the corresponding recovery sample (`alpha_recovery.json` or `bravo_recovery.csv`). After review and import, the remaining recovery actions are available in Results:

1. **Retry waiting records** processes pending events after the missing flight arrives.
2. **All airline imports** under **Needs attention** includes issues from earlier source files.
3. The missing-ID and conflicting-ID issues accept review notes documenting verified correction or intentional exclusion. Anonymous input cannot automatically link to a replacement identifier. Accepted original events remain immutable.
4. Refreshed integration checks establish **READY FOR TECHNICAL REVIEW** when all blocking criteria are satisfied. Schema-drift warnings may remain for human review.

Reviewing an issue does not repair a bad latest import or clear missing references. The successful correction import is necessary. Original run counters remain historical; Results counts reflect current record outcomes after recovery.

For a separate demo workspace without deleting history:

```powershell
$env:AIRPORTOPS_DB_URL = 'sqlite:///data/workspace.db'
.\.venv\Scripts\python.exe run.py
```

## Add another fictional airline

**Add an airline** accepts an airline name and source file. Setup review covers suggested columns, operation/status meanings, and timestamp policy without requiring YAML. The app generates a customer ID from the name and checks for collisions. Customer creation occurs only when **Save setup and import** succeeds.

**Advanced setup · aliases & identifier rules** contains additional transformation rules during review. After import, **Advanced setup & version history** provides YAML editing, export and historical inspection. Adding a new canonical event family requires a schema/validator extension; adding an airline using supported events requires configuration and data.

## How matching works

Names are lowercased and stripped of punctuation; canonical names, built-in synonyms and supplied aliases are compared. Ranking combines:

- **70 points** for an exact normalized name/alias, otherwise up to **50** from RapidFuzz name similarity.
- Up to **20** for sample-value patterns (timestamps, flights, gates, baggage tags, vehicles, missions, status codes).
- **10** for compatible nonempty string scalar types.

Scores are capped at 100 and are **heuristic rankings, not probabilities**. At most 100 nonempty string values per field support pattern checks. Low scores, small margins, incompatible values and competing source columns produce warnings. The UI shows three candidates and evidence in an expandable explanation. The selected fields, status dictionaries and timezone policy are reviewed together; nothing is saved until the acknowledgment is checked and Save setup and import is submitted. Additional domain patterns belong in `SYNONYMS` and `value_support`.

## Technical certification and readiness

Certification combines **persisted customer evidence** (mapping completeness, latest-run schema/normalization quality, actual accepted-event references, pending records, open diagnostics) with **actual shared-engine executions in an isolated in-memory SQLite database**:

- Each enabled event family is synthesized and processed in reverse dependency order.
- Customer timestamps must round-trip to the expected UTC instants.
- Replay must accept zero new events and detect every duplicate.
- A mixed malformed/valid batch must reject the bad record and accept the good one.
- A changed accepted ID must produce a conflict while preserving history.

Sandbox fixtures come from the customer contract and never modify its operational database. If the enabled event set cannot establish its own dependencies, the representative scenario fails with explicit evidence; this is a deliberately scoped flight/vehicle/mission source assumption. Reports show **Passed / Failed / Warning / Not evaluated**. A fingerprint of configuration, inventory, record outcomes and issue lifecycle marks reports stale after meaningful evidence changes, including another ingestion.

Readiness uses ordered, transparent rules:

- **NOT STARTED:** no customer ingestion run.
- **BLOCKED:** open errors, pending dependencies, missing family mappings, disabled reference enforcement, or rejected/conflicting records in the latest ingestion.
- **IN PROGRESS:** data exists but current configuration evidence or current successful certification is missing.
- **READY FOR TECHNICAL REVIEW:** complete mappings, accepted events, a clean latest ingestion using the active configuration, reference enforcement, no open errors/pending records, and current certification without Failed/Not evaluated checks.

Warnings remain visible and require human review. Automated checks never declare production readiness.

## Tests and verification

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m pip check
```

The suite uses temporary SQLite databases and real services. Coverage includes both integrations, all eight families, bad records, UTC/DST handling, schema ranking and ambiguity, malformed inputs, replay/conflicts, concurrent ingestion, customer isolation, configuration versions, dependency reconciliation, certification and an end-to-end readiness flow. FastAPI is exercised through its real test client. Streamlit AppTest exercises all three workflow steps, new-airline setup without YAML, customer switching, replay, mapping edits with back navigation, diagnostics, recovery controls, check refresh and advanced configuration. No hosted APIs or mocked success paths are involved. Windows restricted execution environments may require loopback permission for the API/Streamlit test runners.

Verification: **34 tests passed**, compilation passed, and a real directory upload completed through the live browser with correct duplicate results. The [verification record](docs/VERIFICATION.md) and [workflow guide](docs/GUIDED-UI.md) describe coverage and operation. With both servers running, `python scripts/verify_http.py` runs seven read-only HTTP checks. The `/docs` explorer is self-contained and works without CDN assets.

GitHub Actions runs dependency and test checks on Python 3.11/3.12 under Linux and Python 3.12 under Windows. Runtime databases, local environments, generated artifacts and secret files are excluded by `.gitignore`. The project runs from a source checkout, which includes the customer configurations, samples and Streamlit settings.

## Scope, limitations and future improvements

AirportOps is a complete local implementation of a focused onboarding workflow: reusable airline adapters, explainable mapping, validated ingestion, traceable recovery, and evidence-based technical review. The current scope keeps setup lightweight and the demonstration reproducible.

| Area | Current scope | Potential extension |
|---|---|---|
| Deployment | Trusted local workspace with loopback servers and customer-scoped application queries. It does not provide user authentication or role-based access. | Add sign-in, access roles, transport security and deployment-specific request protections when introducing shared access. |
| Processing scale | Synchronous imports up to 5 MB / 10,000 rows with SQLite persistence. Writes are serialized and historical views are loaded into memory. | Add pagination and background imports as usage grows; adopt PostgreSQL if concurrent write volume calls for it. |
| Source connections | Flat UTF-8 CSV and JSON cover the two airline contracts through one configurable engine. | Add nested-field extraction and authenticated customer API connectors when a source requires them. |
| Operational identity | Customer-local flight, vehicle and mission references support representative ground-operations activities. Flight service date is not part of the reference key. | Extend identity with flight dates and airport-specific catalogs for broader operational coverage. |
| Review workflow | Source evidence, configuration versions, check history and explained exception notes are retained locally. Notes do not identify authenticated reviewers or prove source repair. | Associate reviews with signed-in engineers and support team approval workflows for shared use. |

Accepted-event history is intentionally immutable. Corrected events use reviewed new identifiers, pending dependencies remain recoverable, and changed evidence requires fresh checks. These safeguards make results reproducible and explainable. Automated technical acceptance supports an engineer's review; it does not constitute aviation safety certification or production authorization.

Future additions can follow demonstrated customer needs. The configuration-driven processing engine already supplies the foundation, with no LLM, paid service or external inference dependency.
