# SentinelOps Deployment Guide

## 1. Local Development Startup

```powershell
# 1. Create/activate virtual environment and install dependencies
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# 2. Configure environment
Copy-Item .env.example .env
# Edit .env to set PROMETHEUS_URL, LOKI_URL, JAEGER_URL, LLM_PROVIDER, GROQ_API_KEY, etc.

# 3. Start unified FastAPI + Frontend server
uvicorn backend.api.app:app --host 0.0.0.0 --port 8000 --reload
```

- Dashboard UI: `http://localhost:8000/`
- Health Check: `http://localhost:8000/api/v1/health`
- System Integration Diagnostics: `http://localhost:8000/api/v1/system/health`
- OpenAPI Docs: `http://localhost:8000/docs`

## 2. Docker & Docker Compose Startup

Build and run the application container (with persistent SQLite volume):

```bash
docker compose up --build -d
```

Optional local observability stack (Prometheus, Loki, Jaeger):

```bash
docker compose --profile observability up --build -d
```

When running via Docker Compose, internal service discovery resolves `http://prometheus:9090`, `http://loki:3100`, and `http://jaeger:16686` automatically over the Compose network.

## 3. Kubernetes Deployment

Apply least-privilege RBAC and workload manifests:

```bash
kubectl apply -f k8s/rbac.yaml
kubectl apply -f k8s/deployment.yaml
```

Ensure `ConfigMap` (`k8s/deployment.yaml`) points `PROMETHEUS_URL`, `LOKI_URL`, and `JAEGER_URL` to your cluster's monitoring services, and mount a `PersistentVolumeClaim` at `/app/data` in production to retain SQLite history across pod rescheduling.

## 4. Troubleshooting

- **Integrations show `UNAVAILABLE`**: Inspect `/api/v1/system/health` to view exact connection or kubeconfig errors. SentinelOps continues operating in degraded mode without fabricating telemetry.
- **`LLM` shows `mock`**: Set `LLM_PROVIDER=groq` and `GROQ_API_KEY=<key>` (and verify `GROQ_MODEL`, e.g., `llama-3.3-70b-versatile`) in `.env`.
- **Remediation execution blocked (`403`)**: Dry-run alone does not authorize execution. Create an approval via `POST /api/v1/remediation/approvals`, approve it via `POST /api/v1/remediation/approvals/{id}/decide`, and pass `approval_id` to `POST /api/v1/remediation/execute`.
