from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query

from backend.api.errors import APIError
from backend.api.schemas import (
    ApprovalCreateRequest,
    ApprovalDecisionRequest,
    ApprovalResponse,
    ApprovedExecuteRequest,
    ApprovedExecuteResponse,
    AuditEntryResponse,
    CounterfactualRequest,
    DiagnosisResponse,
    EvidenceResponse,
    IncidentResponse,
    InvestigateRequest,
    RecommendationResponse,
    RemediationRequest,
    RemediationResponse,
    SimilarIncidentResponse,
    TimelineEventResponse,
    VerifyRecoveryRequest,
)
from backend.services.sentinel_service import SentinelService

router = APIRouter(prefix="/api/v1", tags=["v1"])

_sentinel_service: SentinelService | None = None


def get_sentinel_service() -> SentinelService:
    global _sentinel_service
    if _sentinel_service is None:
        _sentinel_service = SentinelService()
    return _sentinel_service


def configure_sentinel_service(service: SentinelService) -> None:
    global _sentinel_service
    _sentinel_service = service


def _require_incident(incident_id: str) -> dict[str, Any]:
    record = get_sentinel_service().get_incident(incident_id)
    if record is None:
        raise APIError(
            status_code=404,
            error="not_found",
            message=f"Incident '{incident_id}' was not found.",
        )
    return record


@router.get("/health")
def v1_health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/system/health")
async def system_health() -> dict[str, Any]:
    return await get_sentinel_service().get_system_health()


@router.get("/incidents", response_model=list[IncidentResponse])
def list_incidents(
    severity: str | None = Query(default=None),
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
) -> list[IncidentResponse]:
    records = get_sentinel_service().list_incidents()
    filtered: list[IncidentResponse] = []
    for rec in records:
        if severity and severity.lower() != "all":
            if str(rec.get("severity", "")).lower() != severity.lower():
                continue
        if status and status.lower() != "all":
            if str(rec.get("status", "")).lower() != status.lower():
                continue
        if search:
            needle = search.lower()
            haystack = " ".join(
                str(rec.get(k) or "")
                for k in ("incident_id", "title", "namespace", "resource", "service", "status")
            ).lower()
            if needle not in haystack:
                continue
        filtered.append(IncidentResponse(**rec))
    return filtered


@router.post("/incidents/investigate", response_model=IncidentResponse, status_code=201)
async def investigate_incident(payload: InvestigateRequest) -> IncidentResponse:
    observed = (
        [item.model_dump() for item in payload.observed_evidence]
        if payload.observed_evidence is not None
        else None
    )
    record = await get_sentinel_service().investigate(
        namespace=payload.namespace,
        service=payload.service,
        pod=payload.pod,
        title=payload.title,
        severity=payload.severity,
        time_window_minutes=payload.time_window_minutes,
        observed_evidence=observed,
    )
    return IncidentResponse(**record)


@router.get("/incidents/{incident_id}", response_model=IncidentResponse)
def get_incident(incident_id: str) -> IncidentResponse:
    return IncidentResponse(**_require_incident(incident_id))


@router.get("/incidents/{incident_id}/timeline", response_model=list[TimelineEventResponse])
def get_timeline(incident_id: str) -> list[TimelineEventResponse]:
    record = _require_incident(incident_id)
    return [TimelineEventResponse(**item) for item in record.get("timeline", [])]


@router.get("/incidents/{incident_id}/evidence", response_model=list[EvidenceResponse])
def get_evidence(incident_id: str) -> list[EvidenceResponse]:
    record = _require_incident(incident_id)
    return [EvidenceResponse(**item) for item in record.get("evidence", [])]


@router.get("/incidents/{incident_id}/diagnosis", response_model=DiagnosisResponse)
def get_diagnosis(incident_id: str) -> DiagnosisResponse:
    record = _require_incident(incident_id)
    diag = record.get("diagnosis") or {"incident_id": incident_id}
    return DiagnosisResponse(**diag)


@router.get(
    "/incidents/{incident_id}/recommendations",
    response_model=list[RecommendationResponse],
)
def get_recommendations(incident_id: str) -> list[RecommendationResponse]:
    record = _require_incident(incident_id)
    return [RecommendationResponse(**item) for item in record.get("recommendations", [])]


@router.get("/incidents/{incident_id}/similar", response_model=list[SimilarIncidentResponse])
def get_similar_incidents(incident_id: str) -> list[SimilarIncidentResponse]:
    record = _require_incident(incident_id)
    return [SimilarIncidentResponse(**item) for item in record.get("similar_incidents", [])]


@router.post("/incidents/{incident_id}/counterfactual")
def run_counterfactual(
    incident_id: str,
    payload: CounterfactualRequest | None = None,
) -> dict[str, Any]:
    _require_incident(incident_id)
    actions = (
        [a.model_dump() for a in payload.actions]
        if payload and payload.actions is not None
        else None
    )
    try:
        return get_sentinel_service().run_counterfactual(incident_id, actions=actions)
    except KeyError as exc:
        raise APIError(status_code=404, error="not_found", message=str(exc)) from exc


@router.post("/incidents/{incident_id}/verify")
def verify_recovery(incident_id: str, payload: VerifyRecoveryRequest) -> dict[str, Any]:
    _require_incident(incident_id)
    try:
        return get_sentinel_service().verify_incident_recovery(
            incident_id=incident_id,
            approval_id=payload.approval_id,
            observed_state=payload.observed_state,
        )
    except KeyError as exc:
        raise APIError(status_code=404, error="not_found", message=str(exc)) from exc


@router.post("/remediation/dry-run", response_model=RemediationResponse)
def remediation_dry_run(request: RemediationRequest) -> RemediationResponse:
    try:
        result = get_sentinel_service().dry_run_remediation(
            action_type=request.action_type,
            resource_type=request.resource_type,
            namespace=request.namespace,
            resource_name=request.resource_name,
            parameters=request.parameters,
        )
    except ValueError as exc:
        raise APIError(status_code=400, error="validation_error", message=str(exc)) from exc

    return RemediationResponse(
        action_type=result.action_type.value,
        resource_type=result.resource_type.value,
        namespace=result.namespace,
        resource_name=result.resource_name,
        dry_run=True,
        success=result.success,
        message=result.message,
        details=result.details,
    )


@router.post("/remediation/approvals", response_model=ApprovalResponse, status_code=201)
def create_approval(request: ApprovalCreateRequest) -> ApprovalResponse:
    try:
        record = get_sentinel_service().request_approval(
            incident_id=request.incident_id,
            action_type=request.action_type,
            resource_type=request.resource_type,
            namespace=request.namespace,
            resource_name=request.resource_name,
            parameters=request.parameters,
            requested_by=request.requested_by,
            reason=request.reason,
            ttl_seconds=request.ttl_seconds,
        )
    except ValueError as exc:
        raise APIError(status_code=400, error="validation_error", message=str(exc)) from exc
    return ApprovalResponse(**record.to_dict())


@router.get("/remediation/approvals", response_model=list[ApprovalResponse])
def list_approvals(incident_id: str | None = Query(default=None)) -> list[ApprovalResponse]:
    items = get_sentinel_service().list_approvals(incident_id=incident_id)
    return [ApprovalResponse(**item) for item in items]


@router.post(
    "/remediation/approvals/{request_id}/decide",
    response_model=ApprovalResponse,
)
def decide_approval(
    request_id: str,
    payload: ApprovalDecisionRequest,
) -> ApprovalResponse:
    try:
        record = get_sentinel_service().decide_approval(
            request_id=request_id,
            decision=payload.decision,
            decided_by=payload.decided_by,
            reason=payload.reason,
        )
    except KeyError as exc:
        raise APIError(status_code=404, error="not_found", message=str(exc)) from exc
    except ValueError as exc:
        raise APIError(status_code=400, error="validation_error", message=str(exc)) from exc
    return ApprovalResponse(**record.to_dict())


@router.post("/remediation/execute", response_model=ApprovedExecuteResponse)
def execute_approved_remediation(request: ApprovedExecuteRequest) -> ApprovedExecuteResponse:
    try:
        result = get_sentinel_service().execute_approved_remediation(
            approval_id=request.approval_id,
            action_type=request.action_type,
            resource_type=request.resource_type,
            namespace=request.namespace,
            resource_name=request.resource_name,
            parameters=request.parameters,
            requester=request.requester,
            idempotency_key=request.idempotency_key,
            observed_post_state=request.observed_post_state,
        )
    except KeyError as exc:
        raise APIError(status_code=404, error="not_found", message=str(exc)) from exc
    except PermissionError as exc:
        raise APIError(status_code=403, error="approval_required", message=str(exc)) from exc
    except ValueError as exc:
        raise APIError(status_code=400, error="validation_error", message=str(exc)) from exc
    return ApprovedExecuteResponse(**result)


@router.get("/remediation/history", response_model=list[AuditEntryResponse])
def get_remediation_history() -> list[AuditEntryResponse]:
    return [AuditEntryResponse(**item) for item in get_sentinel_service().list_audit_history()]


@router.post("/demo/load", response_model=list[IncidentResponse])
def load_demo_data() -> list[IncidentResponse]:
    try:
        records = get_sentinel_service().load_demo_incidents()
    except PermissionError as exc:
        raise APIError(status_code=403, error="demo_disabled", message=str(exc)) from exc
    return [IncidentResponse(**rec) for rec in records]
