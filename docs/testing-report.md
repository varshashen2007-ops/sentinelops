# SentinelOps Testing Report

## Baseline vs Final Test Suite

- **Baseline (pre-consolidation)**: 374 passed (`372` core/mocked + `2` real SentenceTransformer tests), `0` failed, `0` skipped.
- **Final Consolidated Suite**:
  - Core unit, API, safety, RAG evaluation, and E2E tests (`--ignore=tests/test_real_embeddings.py --ignore=tests/test_real_rag.py`): **387 passed, 0 failed, 0 skipped** in `53.89s`.
  - Real `SentenceTransformer` (`all-MiniLM-L6-v2`) tests (`tests/test_real_embeddings.py`, `tests/test_real_rag.py`): **2 passed** (verified on local cached model; re-verified after final edit).
  - **Total verified**: **389 passed, 0 failed, 0 skipped**.

## Test Categories

### A. Unit Tests
- Collectors & normalizers: `test_kubernetes_collector.py`, `test_kubernetes_deployments.py`, `test_kubernetes_services.py`, `test_kubernetes_normalizer.py`, `test_prometheus_collector.py`, `test_prometheus_telemetry.py`, `test_loki_collector.py`, `test_loki_telemetry.py`, `test_jaeger_collector.py`, `test_jaeger_telemetry.py`, `test_telemetry.py`, `test_telemetry_access.py`, `test_timeline_data_access.py`
- Incident detection, DNA, classification, novelty, timeline, correlation: `test_incident_detector.py`, `test_incident_dna.py`, `test_incident_classifier.py`, `test_incident_novelty.py`, `test_incident_timeline.py`, `test_anomaly.py`, `test_dependency_graph.py`, `test_telemetry_evidence.py`
- Diagnosis & LLM providers: `test_diagnosis_model.py`, `test_diagnosis_engine.py`, `test_diagnosis_guardrails.py`, `test_rag_diagnosis.py`, `test_llm_provider.py`
- Embeddings & RAG: `test_embeddings.py`, `test_embedding_service.py`, `test_incident_document.py`, `test_incident_embedding.py`, `test_incident_index.py`, `test_vector_store.py`, `test_rag_pipeline.py`, `test_retriever.py`, `test_context_builder.py`, `test_rcaeval_adapter.py`, `test_rag_sqlite_and_eval.py`, `test_real_embeddings.py`, `test_real_rag.py`
- Counterfactuals, remediation, verification, learning & storage: `test_counterfactual_*.py`, `test_remediation.py`, `test_remediation_executor.py`, `test_remediation_service.py`, `test_remediation_safety.py`, `test_verification.py`, `test_outcome_recorder.py`, `test_outcome_memory_integration.py`, `test_incident_store_sqlite.py`, `test_audit_store.py`, `test_document_*.py`, `test_frontend_assets.py`

### B. API Tests
- `tests/test_api.py`, `tests/test_remediation_api.py`, `tests/test_v1_api_and_e2e.py`:
  - Covers `/api/v1/*`, legacy compatibility routes, static frontend serving, 404/422/403/400 structured errors, request ID propagation, approval hash/expiration/idempotency enforcement.

### C. End-to-End & Container Integration Tests
- `test_end_to_end_incident_workflow_and_restart_persistence` (`tests/test_v1_api_and_e2e.py`): Exercises investigation -> evidence correlation -> grounded diagnosis -> RAG -> counterfactual -> SQLite restart persistence -> dry-run -> approval -> execution -> before/after state -> recovery verification -> outcome recording -> explicit demo mode (using mocked Kubernetes `AppsV1Api` & unavailable external collectors).
- **Docker Container Verification**: Built `sentinelops:verify` (`Dockerfile`), validated `docker compose config -q`, ran live container (`sentinelops-smoke` on port 18080), verified HTTP 200 on `/`, `/api/v1/health`, `/api/v1/system/health`, and `POST /api/v1/incidents/investigate` inside the container.

## Mocked vs Real Services

- **Real**: SQLite persistence (`incident_workflows`, `incidents`, `evidence`, `incident_vectors`, `remediation_approvals`, `remediation_audit`), FastAPI routing/validation/middleware, `SentenceTransformer` `all-MiniLM-L6-v2` embeddings, Docker container image & HTTP serving.
- **Mocked in Tests**: Kubernetes `CoreV1Api`/`AppsV1Api`, Prometheus/Loki/Jaeger HTTP responses, and external LLM HTTP calls (`GroqProvider`, `OpenAIProvider`, `GeminiProvider` tested via mocked `httpx.Client`) because live cluster and external API keys are not provisioned in the test environment.
