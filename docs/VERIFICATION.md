# Verification record

The application is verified with real temporary SQLite databases, shared-engine operations, FastAPI routing and Streamlit's script runner. The suite contains **34 passing test cases**.

## Automated coverage

- Both airline contracts and eight canonical event families, including UTC normalization.
- Malformed documents/rows, semantic validation, actionable findings and batch resilience.
- Tenant-scoped references and reviews, duplicate replay, concurrent ingestion and immutable conflicts.
- Configuration version checks, atomic setup/import rollback and file-specific draft identity.
- Heuristic mapping evidence, ambiguity, timezone/DST edge cases and dependency recovery.
- Sandbox certification, persisted reference integrity, current readiness and complete correction-to-review flows.
- Guided UI actions: new airline setup without YAML, replay, mapping preview, back navigation, retry, history and advanced setup.

Run `python -m pytest -q`. An upstream Starlette test-client deprecation warning about httpx may be reported; it does not affect the assertions or processing behavior. Run `python -m compileall -q airportops app.py run.py` to check syntax and `python -m pip check` for dependency consistency.

## Live verification

Browser testing uploaded `samples/alpha_clean.json` directly from the directory, carried it through Review setup, acknowledged the settings and completed import. Results correctly showed 96 already-imported records and no duplicate accepted inventory. Technical checks were generated automatically. The starting screen, inline mapping help and source/conversion preview were visually inspected.

AppTest does not drive the file input directly; its new-airline test stages bytes through the real preparation function before exercising registration and import. The browser check covers the file-picker path.

With both servers running, `python scripts/verify_http.py` checks seven real HTTP endpoints: Streamlit health/root, API health, the offline explorer, OpenAPI, customer discovery and Alpha readiness. These checks validate expected content as well as status codes.

Both demo recovery paths are tested without deleting history: five correction/dependency records, one recovered scan and explained exceptions reach technical review with 108 source records and 102 accepted events per customer.

## Verification boundary

Tests establish the local file-based workflow and documented safeguards. Live airline services, shared-service authentication, production load and aviation safety processes are outside this verification scope.

## Source distribution checks

- Full local suite: **34 passed**; dependency consistency check passed.
- Source scan found no embedded credentials, personal filesystem paths or development placeholders in publishable project text.
- A disposable Git index verified 45 publishable files. Local operational data, environments, generated artifacts, environment files, Streamlit secrets and SQLite sidecar files were excluded, including explicit exclusion probes.
- A source-only temporary checkout started through `run.py` with no preexisting operational database or inherited database override. Alpha initialized with 96 accepted events and the expected deliberate blockers. Both servers passed all seven HTTP smoke checks.
- The temporary servers and checkout were removed after verification. Existing local operational history was not reset.
- GitHub Actions is configured for Python 3.11/3.12 on Linux and Python 3.12 on Windows. Remote CI results become available after publication; local verification used Windows and Python 3.12.
- The exact dependency snapshot requires Python 3.12. Python 3.11 uses the compatible version ranges in `requirements.txt`.
