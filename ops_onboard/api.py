# FastAPI is a thin interface over Platform. It reuses the same ingestion and assessment rules
# as Streamlit. The bundled explorer and OpenAPI schema work offline; customer route parameters
# scope service operations.

from __future__ import annotations

import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import BaseModel

from ops_onboard.auth import OPERATOR, ApiKeys, caller_scope, require_airline, require_operator
from ops_onboard.domain import EventType
from ops_onboard.errors import NotFound, StaleVersion
from ops_onboard.ingestion import MAX_BYTES, parse_source
from ops_onboard.matching import profile
from ops_onboard.service import Platform
from ops_onboard.telemetry import REQUEST_SECONDS, configure_logging, logger

# Multipart framing adds a little to a file that is exactly at the limit.
MAX_REQUEST_BYTES = MAX_BYTES + 64 * 1024
PUSH_BODY = {"requestBody": {"required": True, "content": {"application/json": {
    "schema": {"type": "object", "required": ["events"], "properties": {"events": {"type": "array", "items": {"type": "object"}}}},
    "example": {"events": [{"eventId": "EVT-9001", "eventType": "FlightArrived", "eventTime": "2026-10-20T14:00:00Z", "operationalStatus": "Arrived", "flightNumber": "AL-900", "gateCode": "A1"}]},
}}}}


# The request carries configuration text plus the version reviewed by the caller. Omitting the
# version is appropriate for a new customer, not an overwrite of an existing setup.
class ConfigurationRequest(BaseModel):
    yaml: str
    expected_version: int | None = None


# Require a structured note body so the service can validate and preserve an engineering
# exception explanation.
class DispositionRequest(BaseModel):
    note: str


# Read at most the allowed size. A sender can omit Content-Length, so the stream itself is bounded.
async def bounded_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BYTES:
            raise HTTPException(413, "The request exceeds the 5 MB limit")
    return bytes(body)


# Allow injection of an isolated Platform and key set in tests. The default Platform is created at
# startup rather than import, so importing this module never touches a database.
def create_app(platform: Platform | None = None, keys: ApiKeys | None = None) -> FastAPI:
    # Seed missing configurations before accepting requests. Do not ingest demo events
    # implicitly through API startup.
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging()
        app.state.keys = keys if keys is not None else ApiKeys.from_env()
        app.state.platform = platform or Platform()
        app.state.platform.initialize()
        if not app.state.keys.entries:
            logger.warning("API keys are not configured; every caller has operator access")
        yield

    app = FastAPI(title="Ops Onboard", version="1.1.0", description="Customer data onboarding, shown on airport operations: push or upload source records, read normalized events, and see what still blocks an integration. All bundled data is fictional.", lifespan=lifespan, docs_url=None, redoc_url=None)

    def service(request: Request) -> Platform:
        return request.app.state.platform

    # Tag each request with an ID, then log and time it under its route template. The template
    # keeps customer and issue IDs out of metric labels.
    @app.middleware("http")
    async def observe(request: Request, call_next):
        supplied = request.headers.get("x-request-id", "")
        request_id = supplied if re.fullmatch(r"[\w-]{1,64}", supplied) else uuid.uuid4().hex
        started = time.perf_counter()
        declared = request.headers.get("content-length", "0")
        try:
            if declared.isdigit() and int(declared) > MAX_REQUEST_BYTES:
                response: Response = JSONResponse({"detail": "The request exceeds the 5 MB limit"}, 413)
            else:
                response = await call_next(request)
        except Exception:
            logger.exception("request failed", extra={"fields": {"request_id": request_id}})
            response = JSONResponse({"detail": "Internal error", "request_id": request_id}, 500)
        seconds = time.perf_counter() - started
        # The schema route is served without a template; its path is fixed, so it is safe as a label.
        route = getattr(request.scope.get("route"), "path", request.url.path if response.status_code == 200 else "unmatched")
        REQUEST_SECONDS.labels(request.method, route, response.status_code).observe(seconds)
        logger.info("request", extra={"fields": {"request_id": request_id, "method": request.method, "route": route, "status": response.status_code, "ms": round(seconds * 1000, 1)}})
        response.headers["X-Request-ID"] = request_id
        return response

    # Expected domain failures become 404 (no such airline or issue), 409 (someone else changed
    # the setup first) or 422 (the input is wrong), each with actionable detail.
    @app.exception_handler(ValueError)
    async def invalid_request(_, exc):
        status = 404 if isinstance(exc, NotFound) else 409 if isinstance(exc, StaleVersion) else 422
        return JSONResponse(status_code=status, content={"detail": str(exc)})

    # Serve the packaged HTML explorer from disk so API exploration does not need Swagger
    # scripts from a CDN.
    @app.get("/docs", response_class=HTMLResponse, include_in_schema=False)
    def documentation():
        return (Path(__file__).parent / "api_docs.html").read_text(encoding="utf-8")

    # Liveness: the process answers. It deliberately does not touch the database, so a database
    # outage does not make an orchestrator restart healthy API processes.
    @app.get("/health", tags=["operations"])
    def health():
        return {"status": "ok"}

    # Readiness: the process can serve traffic, which requires the database.
    @app.get("/ready", tags=["operations"])
    def ready(platform: Platform = Depends(service)):
        try:
            platform.ping()
        except Exception:
            logger.exception("database check failed")
            raise HTTPException(503, "The database is unavailable") from None
        return {"status": "ready"}

    @app.get("/metrics", tags=["operations"], response_class=PlainTextResponse, dependencies=[Depends(require_operator)])
    def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    # Every airline with its status, blockers and first-file versus latest-file quality.
    @app.get("/overview", tags=["onboarding"], dependencies=[Depends(require_operator)])
    def overview(platform: Platform = Depends(service)):
        return platform.overview()

    # Registered airlines and active versions. An airline's key sees only itself.
    @app.get("/customers", tags=["onboarding"])
    def customers(scope: str = Depends(caller_scope), platform: Platform = Depends(service)):
        return [c for c in platform.customers() if scope in (OPERATOR, c["id"])]

    # Expose the same tenant-scoped operational evidence used by the UI, including source traces
    # and check history.
    @app.get("/customers/{customer_id}", tags=["onboarding"], dependencies=[Depends(require_airline)])
    def snapshot(customer_id: str, platform: Platform = Depends(service)):
        return platform.snapshot(customer_id)

    # Pass customer identity and optimistic version to the service; validation occurs before
    # saving.
    @app.put("/customers/{customer_id}/config", tags=["onboarding"], dependencies=[Depends(require_operator)])
    def configuration(customer_id: str, request: ConfigurationRequest, platform: Platform = Depends(service)):
        return {"version": platform.save_configuration(request.yaml, customer_id, request.expected_version)}

    # Read one byte beyond the allowed size so the parser can detect oversize uploads. Profiling
    # analyzes structure without importing operational events.
    @app.post("/profile", tags=["onboarding"], dependencies=[Depends(caller_scope)])
    def profiling(source_format: str = Query(pattern="^(json|csv)$"), file: UploadFile = File()):
        return profile(parse_source(file.file.read(MAX_BYTES + 1), source_format))

    # Process a bounded upload using this customer's approved source format and return its
    # genuine ingestion report.
    @app.post("/customers/{customer_id}/ingest", tags=["feeds"], dependencies=[Depends(require_airline)])
    def ingestion(customer_id: str, file: UploadFile = File(), platform: Platform = Depends(service)):
        return platform.ingest(customer_id, file.file.read(MAX_BYTES + 1), file.filename or "upload")

    # Push source records as JSON under the airline's own field names. Safe to retry: accepted
    # event IDs are never stored twice. The response explains each row that needs attention.
    @app.post("/customers/{customer_id}/events", tags=["feeds"], dependencies=[Depends(require_airline)], openapi_extra=PUSH_BODY)
    def push(customer_id: str, body: bytes = Depends(bounded_body), platform: Platform = Depends(service)):
        return platform.push(customer_id, body)

    # Read normalized events in order. Store next_after and send it back to continue.
    @app.get("/customers/{customer_id}/events", tags=["feeds"], dependencies=[Depends(require_airline)])
    def events(customer_id: str, after: int = Query(0, ge=0), limit: int = Query(500, ge=1, le=5000), event_type: EventType | None = None, platform: Platform = Depends(service)):
        return platform.events_after(customer_id, after, limit, event_type)

    # Allow an external client to retry recoverable dependencies using the original stored
    # normalization.
    @app.post("/customers/{customer_id}/reconcile", tags=["feeds"], dependencies=[Depends(require_airline)])
    def reconciliation(customer_id: str, platform: Platform = Depends(service)):
        return platform.reconcile(customer_id)

    # Run and persist the real technical checks rather than returning a static acceptance flag.
    @app.post("/customers/{customer_id}/certify", tags=["onboarding"], dependencies=[Depends(require_operator)])
    def certification(customer_id: str, platform: Platform = Depends(service)):
        return platform.certify(customer_id)

    # Return an evidence-based readiness decision without creating new operational data.
    @app.get("/customers/{customer_id}/readiness", tags=["onboarding"], dependencies=[Depends(require_airline)])
    def assessment(customer_id: str, platform: Platform = Depends(service)):
        return platform.readiness(customer_id)

    # Import-over-import quality and the causes behind most problems.
    @app.get("/customers/{customer_id}/quality", tags=["onboarding"], dependencies=[Depends(require_airline)])
    def quality(customer_id: str, platform: Platform = Depends(service)):
        return platform.quality(customer_id)

    # Return portable Markdown as text so command-line or integration clients can save it
    # directly.
    @app.get("/customers/{customer_id}/report", tags=["onboarding"], response_class=PlainTextResponse, dependencies=[Depends(require_airline)])
    def report(customer_id: str, platform: Platform = Depends(service)):
        return platform.report(customer_id)

    # Scope the issue review to the specified customer and delegate note/dependency checks to
    # the service.
    @app.post("/customers/{customer_id}/issues/{issue_id}/review", tags=["onboarding"], dependencies=[Depends(require_operator)])
    def disposition(customer_id: str, issue_id: int, request: DispositionRequest, platform: Platform = Depends(service)):
        platform.disposition(customer_id, issue_id, request.note)
        return {"status": "reviewed"}

    return app


app = create_app()
