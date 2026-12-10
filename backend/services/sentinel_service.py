from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from backend.config import Settings, settings
from collectors.jaeger.collector import JaegerCollector
from collectors.kubernetes_collector import KubernetesCollector
from collectors.loki.collector import LokiCollector
from collectors.prometheus.collector import PrometheusCollector
from correlation.dependency_graph import DependencyGraph
from counterfactual.decision_engine import CounterfactualDecisionEngine
from counterfactual.model import CounterfactualAction
from counterfactual.simulator import CounterfactualSimulator
from diagnosis.engine import DiagnosisEngine
from diagnosis.guardrails import DiagnosisGuardrail
from diagnosis.llm_provider import (
    LLMDiagnosisResult,
    LLMProvider,
    StructuredEvidenceItem,
    StructuredIncidentContext,
    create_llm_provider,
)
from embeddings.incident_embedding import IncidentEmbeddingService
from embeddings.incident_index import IncidentVectorIndex
from embeddings.provider import (
    DeterministicHashEmbeddingProvider,
    EmbeddingProvider,
    SentenceTransformerProvider,
)
from embeddings.service import EmbeddingService
from incident_engine.classifier import IncidentClassifier
from incident_engine.detector import IncidentCandidate, IncidentDetector
from incident_engine.dna import IncidentDNA
from incident_engine.novelty import IncidentNoveltyDetector
from incident_engine.timeline import IncidentTimelineBuilder
from learning.outcome_recorder import IncidentOutcomeRecorder
from models.evidence import Evidence
from models.incident import Incident, IncidentDiagnosis
from rag.context_builder import RAGContextBuilder
from rag.pipeline import RAGPipeline, RAGResult
from rag.rcaeval_index_service import RCAEvalIndexService
from rag.retriever import IncidentRetriever
from remediation.actions import ActionResult, ActionType, RemediationAction, ResourceType
from remediation.audit import AuditEntry
from remediation.audit_store import PersistentAuditLog, SQLiteAuditStore
from remediation.executor import RemediationExecutor
from remediation.model import RemediationResult
from remediation.safety import SafetyPolicyProvider, build_rollback_guidance
from storage.incident_store_sqlite import SQLiteIncidentStore
from storage.sqlite_approval_store import SQLiteApprovalStore, StoredApprovalRequest
from storage.sqlite_evidence_store import SQLiteEvidenceStore
from storage.sqlite_vector_store import SQLiteVectorStore
from storage.sqlite_workflow_store import SQLiteWorkflowStore
from verification.verifier import RemediationVerifier

logger = logging.getLogger("sentinelops.service")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _normalize_ts(value: datetime | str | None) -> datetime:
    if value is None:
        return _utc_now()
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        parsed = value
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class SentinelService:
    """
    Unified SentinelOps application service coordinating telemetry collection,
    incident correlation, timeline construction, RAG retrieval, AI diagnosis,
    counterfactual simulation, safety-gated remediation, and verification.
    """

    def __init__(
        self,
        app_settings: Settings | None = None,
        *,
        db_path: str | Path | None = None,
        llm_provider: LLMProvider | None = None,
        apps_api: Any | None = None,
        k8s_collector: KubernetesCollector | None = None,
        prometheus_collector: PrometheusCollector | None = None,
        loki_collector: LokiCollector | None = None,
        jaeger_collector: JaegerCollector | None = None,
    ) -> None:
        self.settings = app_settings or settings
        self.db_path = str(db_path or self.settings.db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        # Persistent SQLite stores sharing one database file
        self.workflow_store = SQLiteWorkflowStore(self.db_path)
        self.incident_store = SQLiteIncidentStore(self.db_path)
        self.evidence_store = SQLiteEvidenceStore(self.db_path)
        self.approval_store = SQLiteApprovalStore(
            self.db_path,
            default_ttl_seconds=self.settings.approval_ttl_seconds,
        )
        self.audit_store = SQLiteAuditStore(self.db_path)
        self.audit_log = PersistentAuditLog(self.audit_store)

        # Embedding & RAG pipeline
        self.embedding_provider = self._build_embedding_provider()
        self.embedding_service = EmbeddingService(self.embedding_provider)
        self.incident_embedding_service = IncidentEmbeddingService(self.embedding_service)
        self.vector_store = SQLiteVectorStore(
            self.db_path,
            dimensions=self.embedding_provider.dimensions,
            embedding_model=self.embedding_provider.model_name,
        )
        self.incident_index = IncidentVectorIndex(
            embedding_service=self.incident_embedding_service,
            vector_store=self.vector_store,
        )
        self.retriever = IncidentRetriever(self.incident_index)
        self.rag_pipeline = RAGPipeline(
            retriever=self.retriever,
            context_builder=RAGContextBuilder(),
        )
        self._rcaeval_seeded_count = self._seed_rcaeval_if_empty()

        # Intelligence engines
        self.detector = IncidentDetector()
        self.classifier = IncidentClassifier()
        self.timeline_builder = IncidentTimelineBuilder()
        self.novelty_detector = IncidentNoveltyDetector()
        self.diagnosis_engine = DiagnosisEngine()
        self.diagnosis_guardrail = DiagnosisGuardrail()
        self.simulator = CounterfactualSimulator()
        self.decision_engine = CounterfactualDecisionEngine()
        self.verifier = RemediationVerifier()
        self.outcome_recorder = IncidentOutcomeRecorder()

        if llm_provider is not None:
            self.llm_provider = llm_provider
            self.llm_status = {
                "provider": llm_provider.provider_name,
                "model": llm_provider.model_name,
                "configured": llm_provider.is_configured(),
                "mode": "mock" if llm_provider.provider_name == "mock" else "external",
            }
        else:
            self.llm_provider, self.llm_status = create_llm_provider(self.settings)

        # Telemetry collectors (gracefully handle unavailable external services)
        self._k8s_collector = k8s_collector
        self._prometheus_collector = prometheus_collector
        self._loki_collector = loki_collector
        self._jaeger_collector = jaeger_collector

        # Remediation executor & safety policy
        self._apps_api = apps_api
        self.safety_policy = SafetyPolicyProvider(
            protected_namespaces=self.settings.protected_namespace_set,
            allowed_namespaces=self.settings.allowed_namespace_set,
            max_replicas=self.settings.max_scale_replicas,
        )

    def _build_embedding_provider(self) -> EmbeddingProvider:
        choice = (self.settings.embedding_provider or "deterministic").strip().lower()
        if choice == "sentence-transformer":
            try:
                return SentenceTransformerProvider(self.settings.embedding_model)
            except Exception as exc:
                logger.warning("Falling back to deterministic embeddings: %s", exc)
        return DeterministicHashEmbeddingProvider(
            dimensions=self.settings.embedding_dimensions
        )

    def _seed_rcaeval_if_empty(self) -> int:
        if self.vector_store.count() > 0:
            return 0
        csv_path = Path(self.settings.rcaeval_features_path)
        if not csv_path.is_file():
            return 0
        try:
            service = RCAEvalIndexService(
                incident_index=self.incident_index,
                feature_csv=csv_path,
            )
            return service.index_cases()
        except Exception as exc:
            logger.warning("Unable to seed RCAEval index from %s: %s", csv_path, exc)
            return 0

    def _get_k8s_collector(self) -> KubernetesCollector:
        if self._k8s_collector is None:
            self._k8s_collector = KubernetesCollector(
                kubeconfig_path=self.settings.kubeconfig_path,
                in_cluster=self.settings.kube_in_cluster,
                namespace=None,
                allow_unavailable=True,
                request_timeout=int(self.settings.telemetry_timeout_seconds),
            )
        return self._k8s_collector

    def _get_prometheus_collector(self) -> PrometheusCollector:
        if self._prometheus_collector is None:
            self._prometheus_collector = PrometheusCollector(
                endpoint=self.settings.prometheus_url,
                timeout=self.settings.telemetry_timeout_seconds,
            )
        return self._prometheus_collector

    def _get_loki_collector(self) -> LokiCollector:
        if self._loki_collector is None:
            self._loki_collector = LokiCollector(
                endpoint=self.settings.loki_url,
                timeout=self.settings.telemetry_timeout_seconds,
            )
        return self._loki_collector

    def _get_jaeger_collector(self) -> JaegerCollector:
        if self._jaeger_collector is None:
            self._jaeger_collector = JaegerCollector(
                endpoint=self.settings.jaeger_url,
                timeout=self.settings.telemetry_timeout_seconds,
            )
        return self._jaeger_collector

    def _get_apps_api(self) -> Any | None:
        if self._apps_api is not None:
            return self._apps_api
        k8s = self._get_k8s_collector()
        return k8s.apps_api if k8s.available else None

    async def get_system_health(self) -> dict[str, Any]:
        k8s_status = self._get_k8s_collector().health_check()
        prom_status = self._get_prometheus_collector().health_check()
        loki_status = await self._get_loki_collector().health_check()
        jaeger_status = await self._get_jaeger_collector().health_check()

        return {
            "status": "ok",
            "environment": self.settings.environment,
            "database": {
                "type": "sqlite",
                "path": self.db_path,
                "incident_count": len(self.workflow_store.list_records()),
                "indexed_vectors": self.vector_store.count(),
                "audit_entries": self.audit_store.count(),
            },
            "integrations": {
                "kubernetes": k8s_status,
                "prometheus": prom_status,
                "loki": loki_status,
                "jaeger": jaeger_status,
            },
            "llm": dict(self.llm_status),
            "embeddings": {
                "provider": self.embedding_provider.model_name,
                "dimensions": self.embedding_provider.dimensions,
                "indexed_count": self.vector_store.count(),
            },
            "demo_mode_allowed": self.settings.allow_demo_mode,
        }

    # ------------------------------------------------------------------
    # Incident query methods (backed by SQLiteWorkflowStore)
    # ------------------------------------------------------------------

    def list_incidents(self) -> list[dict[str, Any]]:
        return self.workflow_store.list_records()

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        return self.workflow_store.get_record(incident_id)

    # ------------------------------------------------------------------
    # Full Investigation Pipeline (Steps 1-13)
    # ------------------------------------------------------------------

    async def investigate(
        self,
        *,
        namespace: str | None = None,
        service: str | None = None,
        pod: str | None = None,
        title: str | None = None,
        severity: str | None = None,
        time_window_minutes: int = 15,
        observed_evidence: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """
        Execute an end-to-end investigation:
        collect telemetry -> normalize -> correlate -> timeline -> diagnose ->
        RAG retrieval -> counterfactual ranking -> persist.
        """
        target_ns = namespace or self.settings.kubernetes_namespace
        now = _utc_now()
        start_time = now - timedelta(minutes=max(1, time_window_minutes))

        evidence_items: list[Evidence] = []
        integrations_status: dict[str, Any] = {}

        if observed_evidence:
            for item in observed_evidence:
                evidence_items.append(
                    Evidence(
                        source=item.get("source", "kubernetes"),
                        evidence_type=item.get("evidence_type", "event"),
                        timestamp=_normalize_ts(item.get("timestamp")),
                        namespace=item.get("namespace") or target_ns,
                        resource=item.get("resource") or pod or service,
                        data=dict(item.get("data") or {}),
                    )
                )
            integrations_status["supplied_evidence"] = {
                "available": True,
                "count": len(evidence_items),
            }

        # 1. Kubernetes state & events
        k8s = self._get_k8s_collector()
        k8s_health = k8s.health_check()
        if k8s_health["available"]:
            try:
                k8s_evidence = k8s.collect(namespace=namespace)
                evidence_items.extend(k8s_evidence)
                integrations_status["kubernetes"] = {
                    "available": True,
                    "collected": len(k8s_evidence),
                    "error": None,
                }
            except Exception as exc:
                integrations_status["kubernetes"] = {
                    "available": False,
                    "collected": 0,
                    "error": str(exc),
                }
        else:
            integrations_status["kubernetes"] = {
                "available": False,
                "collected": 0,
                "error": k8s_health.get("error"),
            }

        # 2. Prometheus metrics
        prom = self._get_prometheus_collector()
        prom_health = prom.health_check()
        if prom_health["available"]:
            try:
                prom_evidence = prom.collect(namespace=target_ns, pod=pod)
                evidence_items.extend(prom_evidence)
                integrations_status["prometheus"] = {
                    "available": True,
                    "collected": len(prom_evidence),
                    "error": None,
                }
            except Exception as exc:
                integrations_status["prometheus"] = {
                    "available": False,
                    "collected": 0,
                    "error": str(exc),
                }
        else:
            integrations_status["prometheus"] = {
                "available": False,
                "collected": 0,
                "error": prom_health.get("error"),
            }

        # 3. Loki logs
        loki = self._get_loki_collector()
        loki_health = await loki.health_check()
        if loki_health["available"]:
            try:
                start_ns = str(int(start_time.timestamp() * 1_000_000_000))
                end_ns = str(int(now.timestamp() * 1_000_000_000))
                loki_evidence = await loki.collect_namespace_logs(
                    namespace=namespace,
                    pod=pod,
                    service=service,
                    start=start_ns,
                    end=end_ns,
                    limit=50,
                )
                evidence_items.extend(loki_evidence)
                integrations_status["loki"] = {
                    "available": True,
                    "collected": len(loki_evidence),
                    "error": None,
                }
            except Exception as exc:
                integrations_status["loki"] = {
                    "available": False,
                    "collected": 0,
                    "error": str(exc),
                }
        else:
            integrations_status["loki"] = {
                "available": False,
                "collected": 0,
                "error": loki_health.get("error"),
            }

        # 4. Jaeger traces
        jaeger = self._get_jaeger_collector()
        jaeger_health = await jaeger.health_check()
        if jaeger_health["available"] and service:
            try:
                traces = await jaeger.search_traces(
                    service=service,
                    start=int(start_time.timestamp() * 1_000_000),
                    end=int(now.timestamp() * 1_000_000),
                    limit=10,
                )
                jaeger_evidence: list[Evidence] = []
                for trace in traces:
                    jaeger_evidence.extend(jaeger.extract_spans(trace))
                evidence_items.extend(jaeger_evidence)
                integrations_status["jaeger"] = {
                    "available": True,
                    "collected": len(jaeger_evidence),
                    "error": None,
                }
            except Exception as exc:
                integrations_status["jaeger"] = {
                    "available": False,
                    "collected": 0,
                    "error": str(exc),
                }
        else:
            integrations_status["jaeger"] = {
                "available": bool(jaeger_health["available"]),
                "collected": 0,
                "error": jaeger_health.get("error")
                or ("No target service specified for trace lookup" if jaeger_health["available"] else None),
            }

        # Persist raw collected evidence
        for ev in evidence_items:
            try:
                self.evidence_store.save(ev)
            except Exception:
                pass

        # 5. Detect incident candidates
        candidates = self.detector.detect(evidence_items)
        if candidates:
            primary = candidates[0]
            if title:
                primary.title = title
            if severity:
                primary.severity = severity
        else:
            # Explicit investigation without automated detector hit: create inconclusive/manual candidate
            primary = IncidentCandidate(
                detector="ManualInvestigation" if title else "ClusterScan",
                title=title or f"Cluster investigation ({target_ns})",
                severity=severity or ("low" if evidence_items else "medium"),
                timestamp=now,
                namespace=target_ns,
                resource=pod or service,
                evidence=evidence_items[0] if evidence_items else None,
                details={
                    "note": "No automated failure signature matched; inspecting available signals."
                },
            )

        incident_id = f"INC-{now.strftime('%Y%m%d%H%M%S')}-{uuid4().hex[:6].upper()}"
        return self._analyze_and_persist(
            incident_id=incident_id,
            candidate=primary,
            evidence_items=evidence_items,
            integrations_status=integrations_status,
            service_name=service,
            is_demo=False,
        )

    def _analyze_and_persist(
        self,
        *,
        incident_id: str,
        candidate: IncidentCandidate,
        evidence_items: list[Evidence],
        integrations_status: dict[str, Any],
        service_name: str | None = None,
        is_demo: bool = False,
    ) -> dict[str, Any]:
        # Build normalized evidence records with deterministic evidence_ids
        serialized_evidence: list[dict[str, Any]] = []
        structured_evidence: list[StructuredEvidenceItem] = []

        for idx, ev in enumerate(evidence_items, start=1):
            ev_id = f"EV-{incident_id}-{idx:03d}"
            ev_ts = _normalize_ts(ev.timestamp).isoformat()
            description = self.timeline_builder._describe_evidence(ev)
            serialized_evidence.append(
                {
                    "evidence_id": ev_id,
                    "source": ev.source,
                    "evidence_type": ev.evidence_type,
                    "timestamp": ev_ts,
                    "namespace": ev.namespace,
                    "resource": ev.resource,
                    "description": description,
                    "data": dict(ev.data or {}),
                }
            )
            structured_evidence.append(
                StructuredEvidenceItem(
                    evidence_id=ev_id,
                    source=ev.source,
                    evidence_type=ev.evidence_type,
                    timestamp=ev_ts,
                    namespace=ev.namespace,
                    resource=ev.resource,
                    summary=description,
                    data=dict(ev.data or {}),
                )
            )

        # Build chronological timeline
        timeline_obj = self.timeline_builder.build(candidate, evidence_items)
        serialized_timeline = [
            {
                "timestamp": _normalize_ts(entry.timestamp).isoformat(),
                "source": entry.source,
                "event_type": entry.evidence.evidence_type if entry.evidence else "event",
                "description": entry.description,
                "namespace": entry.namespace,
                "resource": entry.resource,
                "data": dict(entry.evidence.data) if entry.evidence else {},
            }
            for entry in timeline_obj.entries
        ]

        # Dependency graph correlation
        graph = DependencyGraph()
        target_resource = candidate.resource or service_name or "unknown-workload"
        if candidate.namespace:
            from correlation.dependency_graph import DependencyNode

            workload_node = DependencyNode(
                kind="workload",
                name=target_resource,
                namespace=candidate.namespace,
                evidence=evidence_items[:5],
            )
            graph.add_node(workload_node)
            if service_name and service_name != target_resource:
                svc_node = DependencyNode(
                    kind="service",
                    name=service_name,
                    namespace=candidate.namespace,
                )
                graph.add_edge(svc_node, workload_node, "routes_to", evidence_items[:2])

        # Classification & IncidentDNA
        classification = self.classifier.classify(candidate)
        dna = IncidentDNA(
            trigger=f"{candidate.detector} detected {candidate.title}",
            failure=candidate.title,
            affected_workload=target_resource,
            severity=candidate.severity,
            dependency_information={
                "namespace": candidate.namespace,
                "nodes": len(graph.nodes),
                "edges": len(graph.edges),
            },
            anomaly_information={
                "category": classification.category,
                "evidence_count": len(evidence_items),
            },
        )

        # Novelty check against persisted incidents
        historical_dna = [
            (inc.incident_id, inc.dna)
            for inc in self.incident_store.list()
            if inc.dna is not None and inc.incident_id != incident_id
        ]
        novelty_result = self.novelty_detector.detect(dna, historical_dna, top_k=3)

        # Canonical domain Incident
        domain_incident = Incident(
            incident_id=incident_id,
            started_at=_normalize_ts(candidate.timestamp),
            dna=dna,
            severity=candidate.severity,
            status="active",
            metadata={
                "title": candidate.title,
                "namespace": candidate.namespace,
                "resource": target_resource,
                "service": service_name or target_resource,
                "is_demo": is_demo,
            },
        )

        # RAG retrieval
        rag_result: RAGResult = self.rag_pipeline.run(domain_incident, top_k=5)
        experiences = {exp.incident_id: exp for exp in rag_result.context.experiences}
        similar_incidents = []
        for item in rag_result.retrieved_incidents:
            if item.incident_id == incident_id:
                continue
            exp = experiences.get(item.incident_id)
            similar_incidents.append(
                {
                    "incident_id": item.incident_id,
                    "similarity_score": item.similarity_score,
                    "source": item.metadata.get("source", "sentinelops"),
                    "service": item.metadata.get("service"),
                    "fault_type": item.metadata.get("fault_type"),
                    "resolution_action": exp.resolution_action if exp else None,
                    "outcome_status": exp.outcome_status if exp else None,
                    "outcome_verified": exp.outcome_verified if exp else None,
                    "summary": (item.metadata.get("document") or "")[:280],
                }
            )

        # Deterministic Diagnosis + Guardrail
        det_diagnosis = self.diagnosis_engine.diagnose(
            incident=candidate,
            classification=classification,
            rag_result=rag_result,
        )
        guardrail_result = self.diagnosis_guardrail.validate(det_diagnosis)

        # LLM-assisted Diagnosis (strictly grounded)
        llm_context = StructuredIncidentContext(
            incident_id=incident_id,
            title=candidate.title,
            severity=candidate.severity,
            namespace=candidate.namespace,
            resource=target_resource,
            service=service_name or target_resource,
            evidence_items=structured_evidence[:25],
            timeline_events=serialized_timeline[:25],
            historical_incidents=similar_incidents[:5],
            deterministic_classification=classification.to_dict(),
        )

        llm_error: str | None = None
        try:
            llm_output: LLMDiagnosisResult = self.llm_provider.diagnose(llm_context)
        except Exception as exc:
            llm_error = str(exc)
            logger.warning("LLM provider fallback triggered: %s", exc)
            valid_ids = [item.evidence_id for item in structured_evidence[:5]]
            llm_output = LLMDiagnosisResult(
                incident_id=incident_id,
                root_cause=det_diagnosis.root_cause,
                explanation=det_diagnosis.explanation,
                evidence_ids=valid_ids,
                confidence=det_diagnosis.confidence if valid_ids else min(0.4, det_diagnosis.confidence),
                uncertainties=[
                    f"External LLM unavailable ({llm_error}); using deterministic grounded diagnosis."
                ],
                missing_evidence=[] if valid_ids else ["No telemetry evidence items available."],
                diagnosis_status="deterministic_fallback" if valid_ids else "inconclusive",
                provider=self.llm_provider.provider_name,
                model=self.llm_provider.model_name,
            )

        diagnosis_dict = {
            "incident_id": incident_id,
            "diagnosis": llm_output.root_cause,
            "root_cause": llm_output.root_cause,
            "confidence": llm_output.confidence,
            "explanation": llm_output.explanation,
            "evidence_ids": llm_output.evidence_ids,
            "uncertainties": llm_output.uncertainties,
            "missing_evidence": llm_output.missing_evidence,
            "diagnosis_status": llm_output.diagnosis_status,
            "provider": llm_output.provider,
            "model": llm_output.model,
            "guardrail_passed": guardrail_result.passed,
            "guardrail_issues": [i.to_dict() for i in guardrail_result.issues],
            "classification": classification.to_dict(),
            "novelty": {
                "novelty_score": novelty_result.novelty_score,
                "known_pattern": novelty_result.known_pattern,
            },
            "deterministic_summary": det_diagnosis.summary,
        }
        if llm_error:
            diagnosis_dict["provider_error"] = llm_error

        domain_incident.diagnosis = IncidentDiagnosis(
            summary=det_diagnosis.summary,
            root_cause=llm_output.root_cause,
            evidence_references=llm_output.evidence_ids,
        )

        # Counterfactual simulation & ranked recommendations
        ns_value = candidate.namespace or "default"
        candidate_actions = [
            CounterfactualAction(action_type="restart", target=target_resource, parameters={}),
            CounterfactualAction(
                action_type="scale", target=target_resource, parameters={"replicas": 3}
            ),
            CounterfactualAction(action_type="rollback", target=target_resource, parameters={}),
            CounterfactualAction(
                action_type="increase_memory",
                target=target_resource,
                parameters={"memory": "512Mi"},
            ),
        ]
        scenario = self.simulator.simulate(domain_incident, candidate_actions)
        decision = self.decision_engine.evaluate(incident_id, scenario.predictions)
        ranked_evals = sorted(
            decision.evaluations,
            key=lambda e: e.decision_score,
            reverse=True,
        )

        recommendations: list[dict[str, Any]] = []
        for rank_idx, ev_item in enumerate(ranked_evals, start=1):
            act = ev_item.prediction.action
            action_map = "patch" if act.action_type == "increase_memory" else act.action_type
            params = (
                {
                    "patch": {
                        "spec": {
                            "template": {
                                "spec": {
                                    "containers": [
                                        {
                                            "name": target_resource,
                                            "resources": {"limits": {"memory": "512Mi"}},
                                        }
                                    ]
                                }
                            }
                        }
                    }
                }
                if act.action_type == "increase_memory"
                else dict(act.parameters)
            )
            recommendations.append(
                {
                    "recommendation_id": f"REC-{incident_id}-{rank_idx:02d}",
                    "action": act.action_type,
                    "action_type": action_map,
                    "resource_type": "deployment",
                    "namespace": ns_value,
                    "target": target_resource,
                    "parameters": params,
                    "confidence": ev_item.decision_score,
                    "predicted_status": ev_item.prediction.predicted_status,
                    "rationale": ev_item.prediction.rationale,
                    "tradeoffs": ev_item.tradeoffs,
                }
            )

        # Telemetry KPI summary extracted strictly from observed evidence (null if absent!)
        telemetry_summary = self._extract_telemetry_summary(evidence_items)

        record = {
            "incident_id": incident_id,
            "title": candidate.title,
            "severity": candidate.severity,
            "status": "active",
            "namespace": ns_value,
            "resource": target_resource,
            "service": service_name or target_resource,
            "started_at": _normalize_ts(candidate.timestamp).isoformat(),
            "is_demo": is_demo,
            "data_origin": "demo" if is_demo else "live",
            "summary": {
                "category": classification.category,
                "novelty_score": novelty_result.novelty_score,
                "known_pattern": novelty_result.known_pattern,
                "evidence_count": len(serialized_evidence),
                "is_demo": is_demo,
            },
            "timeline": serialized_timeline,
            "evidence": serialized_evidence,
            "diagnosis": diagnosis_dict,
            "recommendations": recommendations,
            "similar_incidents": similar_incidents,
            "counterfactuals": decision.to_dict(),
            "telemetry_summary": telemetry_summary,
            "integrations_status": integrations_status,
            "verification": None,
        }

        self.workflow_store.save_record(record)
        self.incident_store.save(domain_incident)
        self.incident_index.add_incident(domain_incident)
        return record

    @staticmethod
    def _extract_telemetry_summary(evidence_items: list[Evidence]) -> dict[str, Any]:
        summary: dict[str, Any] = {
            "cpu": None,
            "memory": None,
            "error_rate": None,
            "latency_ms": None,
        }
        for ev in evidence_items:
            if ev.source != "prometheus":
                continue
            data = ev.data or {}
            name = str(data.get("metric_name") or data.get("metric") or "").lower()
            raw_val = data.get("current_value", data.get("value"))
            try:
                val = float(raw_val)
            except (TypeError, ValueError):
                continue
            if "cpu" in name and summary["cpu"] is None:
                summary["cpu"] = val
            elif "memory" in name and summary["memory"] is None:
                summary["memory"] = val
            elif "error" in name and summary["error_rate"] is None:
                summary["error_rate"] = val
            elif "latency" in name and summary["latency_ms"] is None:
                summary["latency_ms"] = val
        return summary

    # ------------------------------------------------------------------
    # Counterfactual Simulation On-Demand
    # ------------------------------------------------------------------

    def run_counterfactual(
        self,
        incident_id: str,
        actions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        record = self.workflow_store.get_record(incident_id)
        if record is None:
            raise KeyError(f"Incident '{incident_id}' was not found.")

        domain_incident = self.incident_store.get(incident_id)
        if domain_incident is None:
            domain_incident = Incident(
                incident_id=incident_id,
                started_at=_normalize_ts(record["started_at"]),
                dna=IncidentDNA(
                    failure=record["title"],
                    affected_workload=record.get("resource"),
                    severity=record.get("severity"),
                ),
            )

        target = record.get("resource") or "deployment"
        cf_actions = (
            [
                CounterfactualAction(
                    action_type=a["action_type"],
                    target=a.get("target") or target,
                    parameters=a.get("parameters") or {},
                )
                for a in actions
            ]
            if actions
            else [
                CounterfactualAction(action_type="restart", target=target),
                CounterfactualAction(action_type="scale", target=target, parameters={"replicas": 3}),
                CounterfactualAction(action_type="rollback", target=target),
                CounterfactualAction(
                    action_type="increase_memory",
                    target=target,
                    parameters={"memory": "512Mi"},
                ),
            ]
        )

        scenario = self.simulator.simulate(domain_incident, cf_actions)
        decision = self.decision_engine.evaluate(incident_id, scenario.predictions)
        result = decision.to_dict()
        record["counterfactuals"] = result
        self.workflow_store.save_record(record)
        return result

    # ------------------------------------------------------------------
    # Explicit Demo Seeding (ONLY when user opts in)
    # ------------------------------------------------------------------

    def load_demo_incidents(self) -> list[dict[str, Any]]:
        if not self.settings.allow_demo_mode:
            raise PermissionError("Demo mode is disabled in this environment.")

        now = _utc_now()
        demo_specs = [
            (
                "DEMO-INC-2407",
                IncidentCandidate(
                    detector="KubernetesFailureDetector",
                    title="OOMKilled",
                    severity="critical",
                    timestamp=now - timedelta(minutes=12),
                    namespace="production",
                    resource="checkout-api",
                    evidence=Evidence(
                        source="kubernetes",
                        evidence_type="event",
                        timestamp=now - timedelta(minutes=12),
                        namespace="production",
                        resource="checkout-api",
                        data={
                            "reason": "OOMKilled",
                            "message": "Container checkout-api exceeded memory limit (256Mi)",
                        },
                    ),
                    details={"reason": "OOMKilled", "exit_code": 137},
                ),
                [
                    Evidence(
                        source="kubernetes",
                        evidence_type="event",
                        timestamp=now - timedelta(minutes=12),
                        namespace="production",
                        resource="checkout-api",
                        data={
                            "reason": "OOMKilled",
                            "message": "Container checkout-api terminated with exit code 137 (OOMKilled)",
                        },
                    ),
                    Evidence(
                        source="prometheus",
                        evidence_type="metric",
                        timestamp=now - timedelta(minutes=13),
                        namespace="production",
                        resource="checkout-api",
                        data={
                            "metric_name": "container_memory_utilization",
                            "value": 0.97,
                            "unit": "ratio",
                        },
                    ),
                    Evidence(
                        source="loki",
                        evidence_type="log",
                        timestamp=now - timedelta(minutes=12),
                        namespace="production",
                        resource="checkout-api",
                        data={
                            "message": "Memory allocation spike while processing batch checkout payload",
                            "labels": {"level": "error", "namespace": "production", "pod": "checkout-api"},
                        },
                    ),
                ],
                "checkout-api",
            ),
            (
                "DEMO-INC-2406",
                IncidentCandidate(
                    detector="KubernetesFailureDetector",
                    title="CrashLoopBackOff",
                    severity="high",
                    timestamp=now - timedelta(minutes=25),
                    namespace="staging",
                    resource="payment-worker",
                    evidence=Evidence(
                        source="kubernetes",
                        evidence_type="event",
                        timestamp=now - timedelta(minutes=25),
                        namespace="staging",
                        resource="payment-worker",
                        data={
                            "reason": "CrashLoopBackOff",
                            "message": "Back-off restarting failed container payment-worker",
                        },
                    ),
                    details={"reason": "CrashLoopBackOff", "restarts": 6},
                ),
                [
                    Evidence(
                        source="kubernetes",
                        evidence_type="event",
                        timestamp=now - timedelta(minutes=25),
                        namespace="staging",
                        resource="payment-worker",
                        data={
                            "reason": "CrashLoopBackOff",
                            "message": "Back-off restarting failed container payment-worker",
                        },
                    ),
                    Evidence(
                        source="loki",
                        evidence_type="log",
                        timestamp=now - timedelta(minutes=26),
                        namespace="staging",
                        resource="payment-worker",
                        data={
                            "message": "Fatal startup error: upstream Redis connection refused",
                            "labels": {"level": "fatal", "namespace": "staging", "pod": "payment-worker"},
                        },
                    ),
                ],
                "payment-worker",
            ),
        ]

        created = []
        for inc_id, cand, evs, svc in demo_specs:
            created.append(
                self._analyze_and_persist(
                    incident_id=inc_id,
                    candidate=cand,
                    evidence_items=evs,
                    integrations_status={
                        "demo": {"available": True, "note": "Explicitly loaded demo dataset"}
                    },
                    service_name=svc,
                    is_demo=True,
                )
            )
        return created

    # ------------------------------------------------------------------
    # Safety-Gated Remediation Workflow (Steps 13-17)
    # ------------------------------------------------------------------

    def _build_action(
        self,
        *,
        action_type: str,
        resource_type: str,
        namespace: str,
        resource_name: str,
        parameters: dict[str, Any],
    ) -> RemediationAction:
        return RemediationAction(
            action_type=ActionType(action_type),
            resource_type=ResourceType(resource_type),
            namespace=namespace,
            resource_name=resource_name,
            parameters=dict(parameters or {}),
        )

    def dry_run_remediation(
        self,
        *,
        action_type: str,
        resource_type: str,
        namespace: str,
        resource_name: str,
        parameters: dict[str, Any],
        requester: str = "operator",
    ) -> ActionResult:
        action = self._build_action(
            action_type=action_type,
            resource_type=resource_type,
            namespace=namespace,
            resource_name=resource_name,
            parameters=parameters,
        )
        allowed, policy_msg = self.safety_policy.evaluate(action, requester)
        if not allowed:
            result = ActionResult(
                action_type=action.action_type,
                resource_type=action.resource_type,
                namespace=action.namespace,
                resource_name=action.resource_name,
                dry_run=True,
                success=False,
                message=policy_msg,
            )
            self._record_audit(action, requester=requester, approval="policy_denied", result=result)
            return result

        executor = RemediationExecutor(apps_api=self._get_apps_api())
        result = executor.execute(action, dry_run=True)
        self._record_audit(action, requester=requester, approval="dry_run", result=result)
        return result

    def request_approval(
        self,
        *,
        incident_id: str | None,
        action_type: str,
        resource_type: str,
        namespace: str,
        resource_name: str,
        parameters: dict[str, Any],
        requested_by: str,
        reason: str | None = None,
        ttl_seconds: int | None = None,
    ) -> StoredApprovalRequest:
        action = self._build_action(
            action_type=action_type,
            resource_type=resource_type,
            namespace=namespace,
            resource_name=resource_name,
            parameters=parameters,
        )
        allowed, policy_msg = self.safety_policy.evaluate(action, requested_by)
        if not allowed:
            raise ValueError(policy_msg)

        executor = RemediationExecutor(apps_api=self._get_apps_api())
        dry = executor.execute(action, dry_run=True)
        if not dry.success:
            raise ValueError(dry.message)

        return self.approval_store.create(
            incident_id=incident_id,
            action_type=action.action_type.value,
            resource_type=action.resource_type.value,
            namespace=action.namespace,
            resource_name=action.resource_name,
            parameters=action.parameters,
            requested_by=requested_by,
            reason=reason,
            ttl_seconds=ttl_seconds,
        )

    def decide_approval(
        self,
        *,
        request_id: str,
        decision: str,
        decided_by: str,
        reason: str | None = None,
    ) -> StoredApprovalRequest:
        return self.approval_store.decide(
            request_id=request_id,
            decision=decision,
            decided_by=decided_by,
            reason=reason,
        )

    def list_approvals(self, incident_id: str | None = None) -> list[dict[str, Any]]:
        return [item.to_dict() for item in self.approval_store.list(incident_id=incident_id)]

    def execute_approved_remediation(
        self,
        *,
        approval_id: str,
        action_type: str,
        resource_type: str,
        namespace: str,
        resource_name: str,
        parameters: dict[str, Any],
        requester: str = "operator",
        idempotency_key: str | None = None,
        observed_post_state: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        # Check idempotency key first
        if idempotency_key:
            existing_idem = self.approval_store.get_by_idempotency_key(idempotency_key)
            if existing_idem and existing_idem.execution_result is not None:
                res = dict(existing_idem.execution_result)
                res["idempotent_replay"] = True
                return res

        action = self._build_action(
            action_type=action_type,
            resource_type=resource_type,
            namespace=namespace,
            resource_name=resource_name,
            parameters=parameters,
        )

        # Validate approval exists, is approved, is not expired, and matches exact action hash
        approval = self.approval_store.validate_for_execution(
            request_id=approval_id,
            action_type=action.action_type.value,
            resource_type=action.resource_type.value,
            namespace=action.namespace,
            resource_name=action.resource_name,
            parameters=action.parameters,
        )

        # Idempotent replay if same approval_id already executed
        if approval.status == "executed" and approval.execution_result is not None:
            res = dict(approval.execution_result)
            res["idempotent_replay"] = True
            return res

        allowed, policy_msg = self.safety_policy.evaluate(action, requester)
        if not allowed:
            denied = ActionResult(
                action_type=action.action_type,
                resource_type=action.resource_type,
                namespace=action.namespace,
                resource_name=action.resource_name,
                dry_run=False,
                success=False,
                message=policy_msg,
            )
            self._record_audit(action, requester=requester, approval="policy_denied", result=denied)
            raise PermissionError(policy_msg)

        executor = RemediationExecutor(apps_api=self._get_apps_api())
        result = executor.execute(action, dry_run=False)
        self._record_audit(action, requester=requester, approval=f"approved:{approval_id}", result=result)

        before_state = result.details.get("before_state")
        after_state = result.details.get("after_state")
        rollback_guidance = result.details.get("rollback_guidance") or build_rollback_guidance(
            action, before_state
        )

        verification_dict: dict[str, Any] | None = None
        if result.success:
            rem_result = RemediationResult(
                request_id=approval_id,
                incident_id=approval.incident_id or "UNLINKED",
                action_type=action.action_type.value,
                target=action.resource_name,
                status="executed",
                message=result.message,
                details=result.details,
            )
            inferred_observed = observed_post_state
            if inferred_observed is None and isinstance(after_state, dict):
                inferred_observed = self._derive_observed_state(action, after_state)

            if inferred_observed is not None:
                verification = self.verifier.verify(rem_result, inferred_observed)
                verification_dict = verification.to_dict()
                if approval.incident_id:
                    new_status = "resolved" if verification.recovered else "active"
                    self.workflow_store.update_status_and_verification(
                        approval.incident_id,
                        status=new_status,
                        verification=verification_dict,
                    )
                    domain_inc = self.incident_store.get(approval.incident_id)
                    if domain_inc is not None:
                        try:
                            self.outcome_recorder.record(domain_inc, rem_result, verification)
                            domain_inc.status = new_status
                            self.incident_store.save(domain_inc)
                            self.incident_index.update_incident(domain_inc)
                        except Exception as exc:
                            logger.warning("Outcome recording error: %s", exc)

        response_payload = {
            "approval_id": approval_id,
            "incident_id": approval.incident_id,
            "action_type": result.action_type.value,
            "resource_type": result.resource_type.value,
            "namespace": result.namespace,
            "resource_name": result.resource_name,
            "dry_run": False,
            "success": result.success,
            "message": result.message,
            "details": result.details,
            "before_state": before_state,
            "after_state": after_state,
            "rollback_guidance": rollback_guidance,
            "verification": verification_dict,
            "idempotent_replay": False,
        }

        if result.success:
            self.approval_store.record_execution(
                request_id=approval_id,
                execution_result=response_payload,
                before_state=before_state,
                after_state=after_state,
                verification=verification_dict,
                idempotency_key=idempotency_key,
            )

        return response_payload

    def verify_incident_recovery(
        self,
        *,
        incident_id: str,
        approval_id: str | None = None,
        observed_state: dict[str, Any],
    ) -> dict[str, Any]:
        record = self.workflow_store.get_record(incident_id)
        if record is None:
            raise KeyError(f"Incident '{incident_id}' was not found.")

        action_type = "restart"
        req_id = approval_id or f"VER-{uuid4().hex[:8].upper()}"
        target = record.get("resource") or "deployment"

        if approval_id:
            approval = self.approval_store.get(approval_id)
            if approval is not None:
                action_type = approval.action_type
                target = approval.resource_name

        rem_result = RemediationResult(
            request_id=req_id,
            incident_id=incident_id,
            action_type=action_type,
            target=target,
            status="executed",
            message="Verified against post-remediation state.",
        )
        verification = self.verifier.verify(rem_result, observed_state)
        verification_dict = verification.to_dict()

        new_status = "resolved" if verification.recovered else record.get("status", "active")
        self.workflow_store.update_status_and_verification(
            incident_id,
            status=new_status,
            verification=verification_dict,
        )

        domain_inc = self.incident_store.get(incident_id)
        if domain_inc is not None:
            self.outcome_recorder.record(domain_inc, rem_result, verification)
            domain_inc.status = new_status
            self.incident_store.save(domain_inc)
            self.incident_index.update_incident(domain_inc)

        return verification_dict

    @staticmethod
    def _derive_observed_state(
        action: RemediationAction,
        after_state: dict[str, Any],
    ) -> dict[str, Any] | None:
        if action.action_type is ActionType.SCALE:
            desired = action.parameters.get("replicas", after_state.get("replicas", 1))
            ready = after_state.get("ready_replicas")
            if isinstance(ready, int):
                return {"ready_replicas": ready, "desired_replicas": desired}
        elif action.action_type is ActionType.RESTART:
            ready = after_state.get("ready_replicas")
            desired = after_state.get("replicas", 1)
            if isinstance(ready, int):
                return {"ready": ready >= desired, "restart_loop": False}
        elif action.action_type is ActionType.ROLLBACK:
            ready = after_state.get("ready_replicas")
            desired = after_state.get("replicas", 1)
            if isinstance(ready, int):
                return {"deployment_healthy": ready >= desired, "rollback_complete": True}
        return None

    def list_audit_history(self) -> list[dict[str, Any]]:
        entries = self.audit_log.list()
        return [
            {
                "requester": e.requester,
                "action": e.action,
                "target": e.target,
                "parameters": e.parameters,
                "approval": e.approval,
                "timestamp": e.timestamp.isoformat(),
                "success": e.success,
                "error": e.error,
            }
            for e in entries
        ]

    def _record_audit(
        self,
        action: RemediationAction,
        *,
        requester: str,
        approval: str,
        result: ActionResult,
    ) -> None:
        self.audit_log.record(
            AuditEntry(
                requester=requester,
                action=action.action_type.value,
                target=f"{action.resource_type.value}/{action.namespace}/{action.resource_name}",
                parameters=dict(action.parameters),
                approval=approval,
                success=result.success,
                error=None if result.success else result.message,
            )
        )
