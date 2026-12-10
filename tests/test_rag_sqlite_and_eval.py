from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest

from embeddings.incident_embedding import IncidentEmbeddingService
from embeddings.incident_index import IncidentVectorIndex
from embeddings.provider import DeterministicHashEmbeddingProvider
from embeddings.service import EmbeddingService
from incident_engine.dna import IncidentDNA
from models.incident import Incident
from rag.context_builder import RAGContextBuilder
from rag.evaluator import RAGEvaluator, RetrievalEvalCase
from rag.pipeline import RAGPipeline
from rag.retriever import IncidentRetriever
from storage.sqlite_vector_store import SQLiteVectorStore


def _make_incident(incident_id: str, failure: str, workload: str, service: str) -> Incident:
    return Incident(
        incident_id=incident_id,
        started_at=datetime(2026, 10, 20, 12, 0, tzinfo=timezone.utc),
        dna=IncidentDNA(
            trigger="telemetry anomaly",
            failure=failure,
            affected_workload=workload,
            severity="high",
        ),
        metadata={"service": service},
    )


def test_sqlite_vector_store_persists_deduplicates_and_filters(tmp_path: Path) -> None:
    db_file = tmp_path / "vec.db"
    provider = DeterministicHashEmbeddingProvider(dimensions=64)
    emb_service = IncidentEmbeddingService(EmbeddingService(provider))

    store1 = SQLiteVectorStore(
        db_file, dimensions=64, embedding_model=provider.model_name
    )
    index1 = IncidentVectorIndex(emb_service, store1)

    inc_oom = _make_incident("INC-OOM-1", "OOMKilled memory exhaustion", "checkout-api", "checkout")
    inc_sched = _make_incident("INC-SCHED-1", "FailedScheduling insufficient cpu", "worker", "worker")

    index1.add_incidents([inc_oom, inc_sched])
    # Upsert duplicate ID should replace, not duplicate
    index1.add_incident(inc_oom)
    assert index1.count() == 2

    # Re-open from disk (simulating restart)
    store2 = SQLiteVectorStore(
        db_file, dimensions=64, embedding_model=provider.model_name
    )
    assert store2.count() == 2

    index2 = IncidentVectorIndex(emb_service, store2)
    query = _make_incident("INC-Q", "OOMKilled container memory limit", "checkout-api", "checkout")
    matches = index2.search_similar(query, top_k=2)
    assert matches[0].record_id == "INC-OOM-1"

    filtered = index2.search_similar(query, top_k=2, metadata_filter={"service": "worker"})
    assert len(filtered) == 1
    assert filtered[0].record_id == "INC-SCHED-1"


def test_sqlite_vector_store_enforces_dimension_consistency(tmp_path: Path) -> None:
    store = SQLiteVectorStore(tmp_path / "dim.db", dimensions=4, embedding_model="test")
    with pytest.raises(ValueError, match="4 dimensions"):
        store.add("id-1", [1.0, 2.0])


def test_rag_evaluator_computes_precision_recall_mrr(tmp_path: Path) -> None:
    provider = DeterministicHashEmbeddingProvider(dimensions=128)
    emb_service = IncidentEmbeddingService(EmbeddingService(provider))
    store = SQLiteVectorStore(
        tmp_path / "eval.db", dimensions=128, embedding_model=provider.model_name
    )
    index = IncidentVectorIndex(emb_service, store)

    hist_oom = _make_incident("HIST-OOM", "OOMKilled memory exhaustion on checkout", "checkout", "checkout")
    hist_crash = _make_incident("HIST-CRASH", "CrashLoopBackOff startup exception", "payments", "payments")
    hist_dns = _make_incident("HIST-DNS", "CoreDNS timeout network error", "gateway", "gateway")
    index.add_incidents([hist_oom, hist_crash, hist_dns])

    pipeline = RAGPipeline(IncidentRetriever(index), RAGContextBuilder())
    cases = [
        RetrievalEvalCase(
            query_incident=_make_incident("Q1", "OOMKilled container memory exhaustion", "checkout", "checkout"),
            relevant_incident_ids={"HIST-OOM"},
        ),
        RetrievalEvalCase(
            query_incident=_make_incident("Q2", "CrashLoopBackOff startup failure exception", "payments", "payments"),
            relevant_incident_ids={"HIST-CRASH"},
        ),
    ]

    metrics = RAGEvaluator().evaluate(pipeline, cases, k=2)
    assert metrics.num_queries == 2
    assert metrics.recall_at_k == 1.0
    assert metrics.mrr == 1.0
    assert metrics.precision_at_k == 0.5
    assert metrics.avg_latency_ms >= 0.0
