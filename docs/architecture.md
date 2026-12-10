# SentinelOps Architecture

## Overview

SentinelOps is an AI-powered Kubernetes Incident Time Machine that collects observability signals, correlates them into a chronological timeline, performs evidence-grounded root-cause diagnosis, retrieves similar historical incidents via RAG, simulates counterfactual recovery strategies, and executes safety-gated, human-approved remediation.

## Single Production Entry Point

- **Canonical ASGI Application**: `backend.api.app:app`
- **Module Runner / Re-export**: `backend.main:app` (re-exports `backend.api.app:app` and launches `uvicorn` when invoked directly)
- **Frontend Serving**: Served directly from `backend.api.app:app` (`/` -> `frontend/index.html`, `/api.js`, `/app.js`, `/styles.css`) so frontend and backend operate on the same origin with `/api/v1` API routes.

## System Flow

```
Kubernetes / Prometheus / Loki / Jaeger
        │ (graceful degraded mode when unavailable)
        ▼
  Collectors & Normalizers (UTC + Evidence IDs)
        │
        ▼
  IncidentDetector + TimelineBuilder + DependencyGraph
        │
        ├──▶ IncidentClassifier + IncidentDNA + NoveltyDetector
        ├──▶ SQLiteVectorStore + RAGPipeline (RCAEval + Resolved Incidents)
        └──▶ DiagnosisEngine + DiagnosisGuardrail + LLMProvider (Groq / OpenAI / Gemini / Mock)
        │
        ▼
  CounterfactualSimulator + CounterfactualDecisionEngine (Ranked Actions)
        │
        ▼
  Dry-Run Validator ──▶ Human Approval (Action Hash + TTL) ──▶ Guarded Executor ──▶ RemediationVerifier ──▶ OutcomeRecorder + RAG Update
```

## Subsystems

| Subsystem | Location | Responsibility |
| --- | --- | --- |
| API & Serving | `backend/api/app.py`, `backend/api/v1_routes.py`, `backend/api/schemas.py` | Versioned `/api/v1` REST API, request IDs, structured errors, static frontend serving |
| Orchestration | `backend/services/sentinel_service.py` | End-to-end investigation, degraded-mode handling, remediation governance |
| Collectors | `collectors/kubernetes_collector.py`, `collectors/prometheus/`, `collectors/loki/`, `collectors/jaeger/` | Live telemetry collection with timeouts and health checks |
| Incident Engine | `incident_engine/`, `correlation/` | Failure detection, classification, timeline, DNA, novelty, dependency graph |
| AI & Guardrails | `diagnosis/engine.py`, `diagnosis/guardrails.py`, `diagnosis/llm_provider.py` | Vendor-neutral LLM provider abstraction + deterministic evidence citation guardrails |
| RAG & Embeddings | `embeddings/`, `rag/`, `storage/sqlite_vector_store.py` | Cosine-similarity vector retrieval, RCAEval indexing, Precision@K/Recall@K/MRR evaluation |
| Counterfactuals | `counterfactual/` | Deterministic recovery outcome simulation & ranking |
| Safety & Remediation | `remediation/executor.py`, `remediation/safety.py`, `remediation/dry_run.py`, `storage/sqlite_approval_store.py` | Input validation, policy checks, action-hash approvals, before/after state capture, audit log |
| Verification & Learning | `verification/`, `learning/` | Post-remediation recovery checks & incident memory feedback loop |
| Storage | `storage/sqlite_workflow_store.py`, `storage/incident_store_sqlite.py`, `storage/sqlite_evidence_store.py`, `remediation/audit_store.py` | Persistent SQLite storage (`data/sentinelops.db`) |
