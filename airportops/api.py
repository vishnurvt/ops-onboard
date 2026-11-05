# FastAPI is a thin interface over Platform. It reuses the same ingestion and assessment rules
# as Streamlit. The bundled explorer and OpenAPI schema work offline; customer route parameters
# scope service operations.

from __future__ import annotations

from contextlib import asynccontextmanager

from pathlib import Path

from fastapi import FastAPI, File, Query, UploadFile
from fastapi.responses import HTMLResponse, PlainTextResponse
from pydantic import BaseModel

from airportops.ingestion import MAX_BYTES, parse_source
from airportops.matching import profile
from airportops.service import Platform


# The request carries configuration text plus the version reviewed by the caller. Omitting the
# version is appropriate for a new customer, not an overwrite of an existing setup.
class ConfigurationRequest(BaseModel):
    yaml: str
    expected_version: int | None = None


# Require a structured note body so the service can validate and preserve an engineering
# exception explanation.
class DispositionRequest(BaseModel):
    note: str


# Allow dependency injection of an isolated Platform in tests. Local initialization happens
# during application startup; endpoint functions delegate consistency and validation to shared
# services.
def create_app(platform: Platform | None = None) -> FastAPI:
    platform = platform or Platform()

    # Seed missing configurations before accepting requests. Do not ingest demo events
    # implicitly through API startup.
    @asynccontextmanager
    async def lifespan(_):
        platform.initialize()
        yield

    app = FastAPI(title="AirportOps Onboard", version="1.0.0", description="Local technical onboarding API. Fictional data; no safety certification.", lifespan=lifespan, docs_url=None, redoc_url=None)

    # Serve the packaged HTML explorer from disk so API exploration does not need Swagger
    # scripts from a CDN.
    @app.get("/docs", response_class=HTMLResponse, include_in_schema=False)
    def documentation():
        return (Path(__file__).parent / "api_docs.html").read_text(encoding="utf-8")

    # Translate expected domain/setup/parse failures into HTTP 422 with actionable detail.
    # Unexpected server exceptions are not disguised as successful or ordinary validation
    # results.
    @app.exception_handler(ValueError)
    async def invalid_request(_, exc):
        from fastapi.responses import JSONResponse
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    # Expose a minimal process health response without claiming a particular customer
    # integration is ready.
    @app.get("/health")
    def health():
        return {"status": "ok", "mode": "offline"}

    # Return registered customer identities and active versions for clients building a customer
    # selector.
    @app.get("/customers")
    def customers():
        return platform.customers()

    # Expose the same tenant-scoped operational evidence used by the UI, including source traces
    # and check history.
    @app.get("/customers/{customer_id}")
    def snapshot(customer_id: str):
        return platform.snapshot(customer_id)

    # Pass customer identity and optimistic version to the service; validation occurs before
    # saving.
    @app.put("/customers/{customer_id}/config")
    def configuration(customer_id: str, request: ConfigurationRequest):
        return {"version": platform.save_configuration(request.yaml, customer_id, request.expected_version)}

    # Read one byte beyond the allowed size so the parser can detect oversize uploads. Profiling
    # analyzes structure without importing operational events.
    @app.post("/profile")
    def profiling(source_format: str = Query(pattern="^(json|csv)$"), file: UploadFile = File()):
        return profile(parse_source(file.file.read(MAX_BYTES + 1), source_format))

    # Process a bounded upload using this customer's approved source format and return its
    # genuine ingestion report.
    @app.post("/customers/{customer_id}/ingest")
    def ingestion(customer_id: str, file: UploadFile = File()):
        return platform.ingest(customer_id, file.file.read(MAX_BYTES + 1), file.filename or "upload")

    # Allow an external client to retry recoverable dependencies using the original stored
    # normalization.
    @app.post("/customers/{customer_id}/reconcile")
    def reconciliation(customer_id: str):
        return platform.reconcile(customer_id)

    # Run and persist the real technical checks rather than returning a static acceptance flag.
    @app.post("/customers/{customer_id}/certify")
    def certification(customer_id: str):
        return platform.certify(customer_id)

    # Return an evidence-based readiness decision without creating new operational data.
    @app.get("/customers/{customer_id}/readiness")
    def assessment(customer_id: str):
        return platform.readiness(customer_id)

    # Return portable Markdown as text so command-line or integration clients can save it
    # directly.
    @app.get("/customers/{customer_id}/report", response_class=PlainTextResponse)
    def report(customer_id: str):
        return platform.report(customer_id)

    # Scope the issue review to the specified customer and delegate note/dependency checks to
    # the service.
    @app.post("/customers/{customer_id}/issues/{issue_id}/review")
    def disposition(customer_id: str, issue_id: int, request: DispositionRequest):
        platform.disposition(customer_id, issue_id, request.note)
        return {"status": "reviewed"}

    return app


app = create_app()
