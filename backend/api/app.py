from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.api.errors import APIError
from backend.api.remediation_routes import router as remediation_router
from backend.api.request_context import create_request_id
from backend.api.schemas import (
    DiagnosisResponse,
    ErrorResponse,
    EvidenceResponse,
    IncidentResponse,
    RecommendationResponse,
    TimelineEventResponse,
)
from backend.api.v1_routes import get_sentinel_service, router as v1_router
from backend.config import settings

logger = logging.getLogger("sentinelops.api")

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


app = FastAPI(
    title="SentinelOps API",
    description="AI-powered Kubernetes incident investigation and safe remediation platform",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "X-Request-ID", "X-API-Key"],
)

app.include_router(v1_router)
app.include_router(remediation_router)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or create_request_id()
    request.state.request_id = request_id

    logger.info(
        "API request started",
        extra={
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
        },
    )

    try:
        response = await call_next(request)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "API request completed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
            },
        )
        return response
    except Exception:
        logger.exception(
            "API request failed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
            },
        )
        raise


@app.exception_handler(APIError)
async def api_error_handler(request: Request, exc: APIError) -> JSONResponse:
    request_id = getattr(request.state, "request_id", create_request_id())
    return JSONResponse(
        status_code=exc.status_code,
        content=ErrorResponse(
            error=exc.error,
            message=exc.message,
            request_id=request_id,
        ).model_dump(),
    )


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    request_id = getattr(request.state, "request_id", create_request_id())
    return JSONResponse(
        status_code=exc.status_code,
        content=ErrorResponse(
            error="http_error",
            message=str(exc.detail),
            request_id=request_id,
        ).model_dump(),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> JSONResponse:
    request_id = getattr(request.state, "request_id", create_request_id())
    return JSONResponse(
        status_code=422,
        content=ErrorResponse(
            error="validation_error",
            message="Request payload validation failed.",
            request_id=request_id,
        ).model_dump(),
    )


@app.exception_handler(Exception)
async def unexpected_error_handler(request: Request, exc: Exception) -> JSONResponse:
    request_id = getattr(request.state, "request_id", create_request_id())
    logger.exception("Unhandled API error", extra={"request_id": request_id})
    return JSONResponse(
        status_code=500,
        content=ErrorResponse(
            error="internal_error",
            message="An internal error occurred.",
            request_id=request_id,
        ).model_dump(),
    )


# ------------------------------------------------------------------
# Legacy unversioned aliases (preserved for backwards compatibility)
# ------------------------------------------------------------------


@app.get("/health", include_in_schema=False)
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get(
    "/incidents/{incident_id}",
    response_model=IncidentResponse,
    include_in_schema=False,
)
def get_incident_legacy(incident_id: str) -> IncidentResponse:
    record = get_sentinel_service().get_incident(incident_id)
    if record is None:
        raise APIError(
            status_code=404,
            error="not_found",
            message=f"Incident '{incident_id}' was not found.",
        )
    return IncidentResponse(**record)


@app.get(
    "/incidents/{incident_id}/timeline",
    response_model=list[TimelineEventResponse],
    include_in_schema=False,
)
def get_timeline_legacy(incident_id: str) -> list[TimelineEventResponse]:
    record = get_sentinel_service().get_incident(incident_id)
    if record is None:
        return []
    return [TimelineEventResponse(**item) for item in record.get("timeline", [])]


@app.get(
    "/incidents/{incident_id}/diagnosis",
    response_model=DiagnosisResponse,
    include_in_schema=False,
)
def get_diagnosis_legacy(incident_id: str) -> DiagnosisResponse:
    record = get_sentinel_service().get_incident(incident_id)
    if record is None:
        return DiagnosisResponse(
            incident_id=incident_id,
            diagnosis=None,
            confidence=None,
        )
    diag = record.get("diagnosis") or {"incident_id": incident_id}
    return DiagnosisResponse(**diag)


@app.get(
    "/incidents/{incident_id}/evidence",
    response_model=list[EvidenceResponse],
    include_in_schema=False,
)
def get_evidence_legacy(incident_id: str) -> list[EvidenceResponse]:
    record = get_sentinel_service().get_incident(incident_id)
    if record is None:
        return []
    return [EvidenceResponse(**item) for item in record.get("evidence", [])]


@app.get(
    "/incidents/{incident_id}/recommendations",
    response_model=list[RecommendationResponse],
    include_in_schema=False,
)
def get_recommendations_legacy(incident_id: str) -> list[RecommendationResponse]:
    record = get_sentinel_service().get_incident(incident_id)
    if record is None:
        return []
    return [RecommendationResponse(**item) for item in record.get("recommendations", [])]


# ------------------------------------------------------------------
# Frontend static serving (single-origin production entrypoint)
# ------------------------------------------------------------------


@app.get("/", include_in_schema=False)
def serve_frontend_index():
    index_file = FRONTEND_DIR / "index.html"
    if not index_file.is_file():
        return {"service": settings.app_name, "status": "running"}
    return FileResponse(index_file)


if FRONTEND_DIR.is_dir():
    for _asset in ("api.js", "app.js", "styles.css"):
        _asset_path = FRONTEND_DIR / _asset
        if _asset_path.is_file():
            pass

    @app.get("/api.js", include_in_schema=False)
    def serve_api_js():
        return FileResponse(FRONTEND_DIR / "api.js", media_type="application/javascript")

    @app.get("/app.js", include_in_schema=False)
    def serve_app_js():
        return FileResponse(FRONTEND_DIR / "app.js", media_type="application/javascript")

    @app.get("/styles.css", include_in_schema=False)
    def serve_styles_css():
        return FileResponse(FRONTEND_DIR / "styles.css", media_type="text/css")

    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend-static")
