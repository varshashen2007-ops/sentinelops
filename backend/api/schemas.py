from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator


class IncidentResponse(BaseModel):
    incident_id: str
    status: str
    severity: str | None = None
    title: str | None = None
    namespace: str | None = None
    resource: str | None = None
    service: str | None = None
    started_at: str | None = None
    is_demo: bool = False
    data_origin: str = "live"
    summary: dict[str, Any] = Field(default_factory=dict)
    telemetry_summary: dict[str, Any] = Field(default_factory=dict)
    integrations_status: dict[str, Any] = Field(default_factory=dict)
    verification: dict[str, Any] | None = None


class TimelineEventResponse(BaseModel):
    timestamp: datetime
    source: str
    event_type: str
    resource: str | None = None
    namespace: str | None = None
    description: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class DiagnosisResponse(BaseModel):
    incident_id: str
    diagnosis: str | None = None
    root_cause: str | None = None
    confidence: float | None = None
    explanation: str | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    diagnosis_status: str = "unknown"
    provider: str | None = None
    model: str | None = None
    guardrail_passed: bool | None = None
    guardrail_issues: list[dict[str, Any]] = Field(default_factory=list)
    classification: dict[str, Any] = Field(default_factory=dict)
    novelty: dict[str, Any] = Field(default_factory=dict)
    provider_error: str | None = None


class EvidenceResponse(BaseModel):
    evidence_id: str
    source: str
    evidence_type: str
    timestamp: datetime
    resource: str | None = None
    namespace: str | None = None
    description: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class RecommendationResponse(BaseModel):
    recommendation_id: str
    action: str
    action_type: str | None = None
    resource_type: str | None = None
    namespace: str | None = None
    target: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)
    confidence: float | None = None
    predicted_status: str | None = None
    rationale: str | None = None
    tradeoffs: list[str] = Field(default_factory=list)


class SimilarIncidentResponse(BaseModel):
    incident_id: str
    similarity_score: float
    source: str | None = None
    service: str | None = None
    fault_type: str | None = None
    resolution_action: str | None = None
    outcome_status: str | None = None
    outcome_verified: bool | None = None
    summary: str = ""


class ErrorResponse(BaseModel):
    error: str
    message: str
    request_id: str


class ObservedEvidenceInput(BaseModel):
    source: str = "kubernetes"
    evidence_type: str = "event"
    timestamp: datetime | str | None = None
    namespace: str | None = None
    resource: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class InvestigateRequest(BaseModel):
    namespace: str | None = None
    service: str | None = None
    pod: str | None = None
    title: str | None = None
    severity: str | None = None
    time_window_minutes: int = Field(default=15, ge=1, le=1440)
    observed_evidence: list[ObservedEvidenceInput] | None = None


class CounterfactualActionInput(BaseModel):
    action_type: str
    target: str | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)


class CounterfactualRequest(BaseModel):
    actions: list[CounterfactualActionInput] | None = None


class RemediationRequest(BaseModel):
    action_type: str
    resource_type: str
    namespace: str = Field(min_length=1, max_length=253)
    resource_name: str = Field(min_length=1, max_length=253)
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("namespace", "resource_name")
    @classmethod
    def validate_identifier(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("value must not be empty")
        return value


class RemediationResponse(BaseModel):
    action_type: str
    resource_type: str
    namespace: str
    resource_name: str
    dry_run: bool
    success: bool
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ApprovalCreateRequest(BaseModel):
    incident_id: str | None = None
    action_type: str
    resource_type: str = "deployment"
    namespace: str = Field(min_length=1, max_length=253)
    resource_name: str = Field(min_length=1, max_length=253)
    parameters: dict[str, Any] = Field(default_factory=dict)
    requested_by: str = Field(default="operator", min_length=1, max_length=128)
    reason: str | None = None
    ttl_seconds: int | None = Field(default=None, ge=10, le=86400)


class ApprovalDecisionRequest(BaseModel):
    decision: str
    decided_by: str = Field(min_length=1, max_length=128)
    reason: str | None = None


class ApprovalResponse(BaseModel):
    request_id: str
    incident_id: str | None = None
    action_type: str
    resource_type: str
    namespace: str
    resource_name: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    action_hash: str
    status: str
    requested_by: str
    requested_at: str
    expires_at: str
    decided_by: str | None = None
    decided_at: str | None = None
    reason: str | None = None
    idempotency_key: str | None = None
    executed_at: str | None = None
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None


class ApprovedExecuteRequest(RemediationRequest):
    approval_id: str = Field(min_length=1, max_length=128)
    requester: str = Field(default="operator", min_length=1, max_length=128)
    idempotency_key: str | None = None
    observed_post_state: dict[str, Any] | None = None


class ApprovedExecuteResponse(RemediationResponse):
    approval_id: str
    incident_id: str | None = None
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    rollback_guidance: str | None = None
    verification: dict[str, Any] | None = None
    idempotent_replay: bool = False


class VerifyRecoveryRequest(BaseModel):
    approval_id: str | None = None
    observed_state: dict[str, Any]


class AuditEntryResponse(BaseModel):
    requester: str
    action: str
    target: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    approval: str
    timestamp: str
    success: bool
    error: str | None = None
