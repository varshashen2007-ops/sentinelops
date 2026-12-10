# SentinelOps API Contract (`/api/v1`)

Base URL: `/api/v1` (configured in `frontend/api.js` via `window.SENTINELOPS_API_BASE_URL || "/api/v1"`).

All error responses follow:
```json
{
  "error": "error_code",
  "message": "Human-readable description",
  "request_id": "uuid"
}
```

## Frontend-to-Backend API Matrix

| Frontend Function (`frontend/api.js`) | Method | Endpoint | Request Schema | Response Schema |
| --- | --- | --- | --- | --- |
| `getSystemHealth()` | `GET` | `/api/v1/system/health` | — | Health & integration availability object |
| `listIncidents(params)` | `GET` | `/api/v1/incidents` | Query: `severity`, `status`, `search` | `list[IncidentResponse]` |
| `investigateIncident(payload)` | `POST` | `/api/v1/incidents/investigate` | `InvestigateRequest` | `IncidentResponse` (`201`) |
| `getIncident(id)` | `GET` | `/api/v1/incidents/{incident_id}` | Path: `incident_id` | `IncidentResponse` (`404` if missing) |
| `getTimeline(id)` | `GET` | `/api/v1/incidents/{incident_id}/timeline` | Path: `incident_id` | `list[TimelineEventResponse]` |
| `getEvidence(id)` | `GET` | `/api/v1/incidents/{incident_id}/evidence` | Path: `incident_id` | `list[EvidenceResponse]` |
| `getDiagnosis(id)` | `GET` | `/api/v1/incidents/{incident_id}/diagnosis` | Path: `incident_id` | `DiagnosisResponse` |
| `getRecommendations(id)` | `GET` | `/api/v1/incidents/{incident_id}/recommendations` | Path: `incident_id` | `list[RecommendationResponse]` |
| `getSimilarIncidents(id)` | `GET` | `/api/v1/incidents/{incident_id}/similar` | Path: `incident_id` | `list[SimilarIncidentResponse]` |
| `runCounterfactual(id, actions)` | `POST` | `/api/v1/incidents/{incident_id}/counterfactual` | `CounterfactualRequest` | Counterfactual decision payload |
| `verifyRecovery(id, payload)` | `POST` | `/api/v1/incidents/{incident_id}/verify` | `VerifyRecoveryRequest` | Verification result payload |
| `dryRunRemediation(action)` | `POST` | `/api/v1/remediation/dry-run` | `RemediationRequest` | `RemediationResponse` |
| `createApprovalRequest(payload)` | `POST` | `/api/v1/remediation/approvals` | `ApprovalCreateRequest` | `ApprovalResponse` (`201`) |
| `listApprovals(incidentId)` | `GET` | `/api/v1/remediation/approvals` | Query: `incident_id` | `list[ApprovalResponse]` |
| `decideApproval(requestId, payload)` | `POST` | `/api/v1/remediation/approvals/{request_id}/decide` | `ApprovalDecisionRequest` | `ApprovalResponse` |
| `executeRemediation(payload)` | `POST` | `/api/v1/remediation/execute` | `ApprovedExecuteRequest` | `ApprovedExecuteResponse` (`403` if unapproved/expired/mismatched) |
| `getRemediationHistory()` | `GET` | `/api/v1/remediation/history` | — | `list[AuditEntryResponse]` |
| `loadDemoIncidents()` | `POST` | `/api/v1/demo/load` | — | `list[IncidentResponse]` (`is_demo: true`) |

## Legacy Unversioned Routes

Unversioned routes (`/health`, `/incidents/{id}`, `/incidents/{id}/timeline`, `/incidents/{id}/diagnosis`, `/incidents/{id}/evidence`, `/incidents/{id}/recommendations`, `/remediation/dry-run`, `/remediation/execute`) remain mounted for backwards compatibility with existing automated tests, with unapproved production calls to `/remediation/execute` blocked by default.
