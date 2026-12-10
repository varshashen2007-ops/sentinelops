from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Sequence

from models.incident import Incident
from rag.pipeline import RAGPipeline


@dataclass(frozen=True)
class RetrievalEvalCase:
    query_incident: Incident
    relevant_incident_ids: set[str]


@dataclass(frozen=True)
class RetrievalEvalMetrics:
    k: int
    num_queries: int
    precision_at_k: float
    recall_at_k: float
    mrr: float
    avg_latency_ms: float

    def to_dict(self) -> dict[str, float | int]:
        return {
            "k": self.k,
            "num_queries": self.num_queries,
            "precision_at_k": self.precision_at_k,
            "recall_at_k": self.recall_at_k,
            "mrr": self.mrr,
            "avg_latency_ms": self.avg_latency_ms,
        }


class RAGEvaluator:
    """Computes Precision@K, Recall@K, MRR, and latency for incident retrieval."""

    def evaluate(
        self,
        pipeline: RAGPipeline,
        cases: Sequence[RetrievalEvalCase],
        *,
        k: int = 3,
    ) -> RetrievalEvalMetrics:
        if k <= 0:
            raise ValueError("k must be positive")
        if not cases:
            return RetrievalEvalMetrics(
                k=k,
                num_queries=0,
                precision_at_k=0.0,
                recall_at_k=0.0,
                mrr=0.0,
                avg_latency_ms=0.0,
            )

        precisions: list[float] = []
        recalls: list[float] = []
        reciprocal_ranks: list[float] = []
        latencies_ms: list[float] = []

        for case in cases:
            start = time.perf_counter()
            result = pipeline.run(case.query_incident, top_k=k)
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            latencies_ms.append(elapsed_ms)

            retrieved_ids = [item.incident_id for item in result.retrieved_incidents[:k]]
            hits = sum(1 for rid in retrieved_ids if rid in case.relevant_incident_ids)
            precisions.append(hits / k)
            if case.relevant_incident_ids:
                recalls.append(hits / len(case.relevant_incident_ids))
            else:
                recalls.append(0.0)

            rr = 0.0
            for rank, rid in enumerate(retrieved_ids, start=1):
                if rid in case.relevant_incident_ids:
                    rr = 1.0 / rank
                    break
            reciprocal_ranks.append(rr)

        n = len(cases)
        return RetrievalEvalMetrics(
            k=k,
            num_queries=n,
            precision_at_k=round(sum(precisions) / n, 4),
            recall_at_k=round(sum(recalls) / n, 4),
            mrr=round(sum(reciprocal_ranks) / n, 4),
            avg_latency_ms=round(sum(latencies_ms) / n, 4),
        )
