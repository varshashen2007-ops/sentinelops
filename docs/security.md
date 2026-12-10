# SentinelOps Security Posture & Controls

## Security Audit Findings & Remediations

1. **Unapproved Remediation Execution (Fixed)**
   - *Before*: `RemediationService` defaulted to `AllowAllApprovalProvider()` and `AllowAllPolicyProvider()`, allowing `/remediation/execute` without human approval.
   - *After*: Production `/api/v1/remediation/execute` requires a valid, approved, non-expired `ApprovalRequest` bound to the exact SHA-256 `action_hash` of `(action_type, resource_type, namespace, resource_name, parameters)`. Legacy `/remediation/execute` rejects unapproved calls when using the default production service.

2. **Input & Kubernetes Policy Validation (Fixed)**
   - `remediation/safety.py` enforces strict RFC-1123 Kubernetes resource & namespace naming (`^[a-z0-9]([-a-z0-9]*[a-z0-9])?$`), rejects shell metacharacters, blocks protected namespaces (`kube-system`, `kube-public`, `kube-node-lease`), bounds `scale` replicas (`0..50`), and blocks security-sensitive patch keys (`hostNetwork`, `hostPID`, `hostIPC`, `privileged`, `hostPath`).

3. **No Arbitrary Shell Execution**
   - Remediation actions execute exclusively through typed `ActionType` enums and Kubernetes `AppsV1Api` structured patches.

4. **Secret Handling & LLM Key Protection**
   - `.env` is excluded via `.gitignore`; `.env.example` contains empty placeholders.
   - LLM provider API keys (`GROQ_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`) are read server-side only and never exposed to frontend JavaScript or API responses.
   - `GeminiProvider` transmits keys via `x-goog-api-key` header rather than URL query parameters.

5. **CORS & Error Sanitization**
   - CORS origins are restricted via `SENTINELOPS_CORS_ORIGINS` (`allow_credentials=False`, methods `GET/POST/OPTIONS`).
   - Unhandled exceptions return `{"error": "internal_error", "message": "An internal error occurred.", "request_id": "..."}` without stack traces.

6. **Kubernetes RBAC Least Privilege**
   - `k8s/rbac.yaml` separates read-only investigation (`ClusterRole` `get/list/watch`) from namespaced `Deployment`/`StatefulSet` `get/patch` permissions.

## Remaining Production Risks & Recommendations

- **API Authentication**: Built-in endpoints do not yet enforce OIDC/JWT or mTLS user authentication; deploy behind an authenticating reverse proxy or ingress in multi-user environments, and pass authenticated user identity as `requested_by`/`decided_by`.
- **Rate Limiting**: Add ingress/gateway rate limiting before exposing `/api/v1/incidents/investigate` externally.
