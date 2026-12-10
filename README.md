# SentinelOps — Kubernetes Incident Time Machine

## 1. Project Overview

SentinelOps is an AI-powered Kubernetes incident investigation and safe remediation platform. It collects infrastructure state, metrics, logs, and distributed traces, correlates evidence into a chronological timeline, performs evidence-grounded root-cause analysis, retrieves similar historical incidents via RAG, evaluates counterfactual recovery options, and executes human-approved remediation with persistent audit logging and post-remediation verification.

## 2. Problem Statement

Kubernetes incidents rarely manifest in a single signal. Engineers must jump across `kubectl` events/pods, Prometheus metrics, Loki logs, and Jaeger traces while racing against outage timers—and automated remediation without human governance risks catastrophic cluster damage. SentinelOps unifies multi-signal investigation, grounded AI/RAG intelligence, and approval-gated remediation into a single audited platform.

## 3. Features

- **Multi-Source Telemetry Collection**: Kubernetes (`pods`, `events`, `deployments`, `services`, `nodes`), Prometheus PromQL HTTP API, Grafana Loki LogQL HTTP API, and Jaeger Trace API, with graceful degraded-mode reporting when any source is unreachable.
- **Incident Intelligence & Time Machine**: Automated failure detection (`CrashLoopBackOff`, `OOMKilled`, `ImagePullBackOff`, `FailedScheduling`, `Pending`, `Readiness Failure`, `Deployment Unavailable`, `Node Resource Pressure`), chronological timeline construction, dependency graph correlation, Incident DNA, and deterministic novelty detection.
- **Evidence-Grounded Diagnosis & LLM Providers**: Vendor-neutral `LLMProvider` abstraction (`GroqProvider`, `OpenAIProvider`, `GeminiProvider`, `MockProvider`) enforcing strict evidence ID citation guardrails so models cannot fabricate telemetry or cite nonexistent evidence.
- **RAG Incident Memory**: Persistent SQLite cosine-similarity vector store (`SQLiteVectorStore`) with dimension/model validation, metadata filtering, RCAEval case indexing (`RCAEvalAdapter`), outcome memory feedback, and retrieval evaluation (`Precision@K`, `Recall@K`, `MRR`).
- **Counterfactual Simulation & Safety-Gated Remediation**: Deterministic counterfactual recovery simulation, dry-run validation, SHA-256 action-hash bound human approvals with TTL expiration, idempotent execution, Kubernetes RFC-1123 name/namespace validation, before/after state capture, persistent SQLite audit trail, and post-remediation recovery verification.
- **Command Center UI**: Single-origin dark web dashboard served at `/` with live API integration (`/api/v1`), explicit opt-in Demo Mode (disabled by default), and live system health diagnostics.

## 4. Architecture Diagram

```
+-------------------------------------------------------------------+
|               Frontend Dashboard (frontend/)                       |
|      index.html + styles.css + app.js + api.js (/api/v1)          |
+---------------------------------+---------------------------------+
                                  | HTTP / JSON (same-origin)
                                  v
+-------------------------------------------------------------------+
|          FastAPI Unified App (backend/api/app.py)                  |
|  - /api/v1/* (v1_routes.py)   - / (static frontend)               |
|  - Request ID middleware      - Sanitized error handlers          |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|         SentinelService (backend/services/sentinel_service.py)     |
|                                                                    |
|  Collectors & Normalizers     Incident & Correlation Engine       |
|  - KubernetesCollector        - IncidentDetector                  |
|  - PrometheusCollector        - IncidentTimelineBuilder           |
|  - LokiCollector              - DependencyGraph / IncidentDNA     |
|  - JaegerCollector            - IncidentClassifier / Novelty      |
|                                                                    |
|  AI, RAG & Counterfactuals    Safety-Gated Remediation            |
|  - LLMProvider (Groq/OpenAI/  - DryRunValidator                   |
|    Gemini/Mock) + Guardrails  - SafetyPolicyProvider              |
|  - SQLiteVectorStore + RAG    - SQLiteApprovalStore (Hash + TTL)  |
|  - CounterfactualSimulator    - RemediationExecutor + Verifier    |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|           Persistent SQLite Database (data/sentinelops.db)        |
|  incident_workflows | incidents | evidence | incident_vectors |   |
|  remediation_approvals | remediation_audit                        |
+-------------------------------------------------------------------+
```

See [docs/architecture.md](docs/architecture.md) for full details.

## 5. Technology Stack

- **Backend**: Python 3.10, FastAPI, Uvicorn, Pydantic v2 / `pydantic-settings`, `httpx`, `requests`, `numpy`, `pandas`
- **Frontend**: Vanilla JavaScript (ES6+), HTML5, CSS3
- **Kubernetes & Observability**: `kubernetes` Python client, Prometheus HTTP API, Grafana Loki HTTP API, Jaeger HTTP API
- **AI / RAG**: Configurable `LLMProvider` (Groq / OpenAI / Gemini / Mock), `DeterministicHashEmbeddingProvider` or `SentenceTransformerProvider` (`all-MiniLM-L6-v2`)
- **Storage**: SQLite (`data/sentinelops.db`)
- **Testing & Deployment**: `pytest`, `pytest-asyncio`, Docker, Docker Compose, Kubernetes RBAC & Deployment manifests

## 6. API Documentation

Canonical versioned routes live under `/api/v1` (interactive OpenAPI docs at `/docs`). See [docs/api-contract.md](docs/api-contract.md) for the complete endpoint & schema table.

## 7. Installation Instructions

```powershell
git clone https://github.com/varshashen2007-ops/sentinelops.git
cd sentinelops
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## 8. Environment Setup

Copy `.env.example` to `.env` (never commit `.env`):

```powershell
Copy-Item .env.example .env
```

Start the application locally:

```powershell
uvicorn backend.api.app:app --host 0.0.0.0 --port 8000
```

Open `http://localhost:8000/`.

## 9. Docker Startup

```bash
# Build and start SentinelOps with persistent SQLite volume
docker compose up --build -d

# Optional: also start local Prometheus, Loki, and Jaeger containers
docker compose --profile observability up --build -d
```

See [docs/deployment.md](docs/deployment.md) for container verification and troubleshooting.

## 10. Configuration of Groq (or Other LLM Providers)

Set environment variables in `.env` (never in frontend JS or tracked files):

```env
LLM_PROVIDER=groq
GROQ_API_KEY=<your-groq-api-key>
GROQ_MODEL=llama-3.3-70b-versatile
```

Supported values for `LLM_PROVIDER`:
- `auto` (default): Uses `groq` -> `openai` -> `gemini` based on present keys, or falls back to `mock`.
- `groq`: Uses `GROQ_API_KEY` and `GROQ_MODEL`.
- `openai`: Uses `OPENAI_API_KEY` and `OPENAI_MODEL`.
- `gemini`: Uses `GEMINI_API_KEY` and `GEMINI_MODEL`.
- `mock`: Deterministic evidence-grounded provider for offline testing.

## 11. Kubernetes Setup

Apply the least-privilege RBAC and deployment manifests in `k8s/`:

```bash
kubectl apply -f k8s/rbac.yaml
kubectl apply -f k8s/deployment.yaml
```

For local development outside a cluster, `KubernetesCollector` reads your active `kubeconfig` (`~/.kube/config` or `SENTINELOPS_KUBECONFIG_PATH`) and automatically falls back to `load_incluster_config()` inside a Pod.

## 12. Prometheus, Loki, and Jaeger Setup

Configure service URLs in `.env` or `k8s/deployment.yaml`:
- `PROMETHEUS_URL=http://localhost:9090` (or `http://prometheus:9090` in Compose)
- `LOKI_URL=http://localhost:3100` (or `http://loki:3100` in Compose)
- `JAEGER_URL=http://localhost:16686` (or `http://jaeger:16686` in Compose)

Verify live reachability via `GET /api/v1/system/health`.

## 13. Testing Instructions

```powershell
# Run core unit, API, safety, RAG, and E2E tests (fast suite)
.\.venv\Scripts\python.exe -m pytest --ignore=tests/test_real_embeddings.py --ignore=tests/test_real_rag.py -q

# Run real SentenceTransformer model tests (requires cached or downloadable all-MiniLM-L6-v2)
.\.venv\Scripts\python.exe -m pytest tests/test_real_embeddings.py tests/test_real_rag.py -q
```

See [docs/testing-report.md](docs/testing-report.md) for test coverage and mock vs real execution details.

## 14. Demo Workflow

1. Open `http://localhost:8000/`.
2. In **Production Mode** (default), click **Scan & Investigate** to query live Kubernetes/Prometheus/Loki/Jaeger integrations (or view degraded-mode status if unavailable).
3. To explore sample incidents without a live cluster, click **Demo Mode: OFF** in the top bar to explicitly load `DEMO-INC-*` records (clearly badged `DEMO DATA`).
4. Inspect Timeline, Evidence Explorer, Root Cause Analysis, RAG Similar Incidents, and Counterfactual Simulation.
5. In the **Remediation & Approval Console**: run **1. Run Dry Run**, **2. Request Approval**, **Approve**, and **3. Execute Approved**.

## 15. Known Limitations

- Live Kubernetes, Prometheus, Loki, Jaeger, and external LLM API calls require reachable cluster/observability endpoints and valid API keys; without them, SentinelOps operates in explicit degraded/mock mode.
- Built-in API endpoints do not implement user login/JWT authentication directly; deploy behind an authenticating reverse proxy for multi-tenant production exposure.
- SQLite is single-node local storage; high-concurrency multi-replica deployments would require migrating the `storage/` interfaces to PostgreSQL.
- Docker image installs core runtime dependencies without `sentence-transformers`/PyTorch by default (`SENTINELOPS_EMBEDDING_PROVIDER=deterministic`) to keep container size small; enable `sentence-transformers` in `Dockerfile` if neural embeddings are desired inside containers.

## 16. Future Improvements

- Add OIDC/JWT authentication and RBAC user identity propagation into `ApprovalRequest`.
- Add PostgreSQL + pgvector backend implementation behind the existing `IncidentStore`, `EvidenceStore`, and `VectorStore` interfaces.
- Add real-time WebSocket / SSE streaming for active investigation progress and pod watch events.
- Add automated browser Playwright E2E UI tests in CI alongside `pytest`.
