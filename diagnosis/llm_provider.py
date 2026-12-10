from __future__ import annotations

import json
import time
from abc import ABC, abstractmethod
from typing import Any

import httpx
from pydantic import BaseModel, Field, ValidationError


class StructuredEvidenceItem(BaseModel):
    evidence_id: str
    source: str
    evidence_type: str
    timestamp: str
    resource: str | None = None
    namespace: str | None = None
    summary: str
    data: dict[str, Any] = Field(default_factory=dict)


class StructuredIncidentContext(BaseModel):
    incident_id: str
    title: str
    severity: str
    namespace: str | None = None
    resource: str | None = None
    service: str | None = None
    evidence_items: list[StructuredEvidenceItem] = Field(default_factory=list)
    timeline_events: list[dict[str, Any]] = Field(default_factory=list)
    historical_incidents: list[dict[str, Any]] = Field(default_factory=list)
    deterministic_classification: dict[str, Any] = Field(default_factory=dict)
    telemetry_anomalies: list[dict[str, Any]] = Field(default_factory=list)


class RecommendedActionItem(BaseModel):
    action_type: str
    resource_type: str = "deployment"
    namespace: str = "default"
    resource_name: str = ""
    parameters: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)


class LLMDiagnosisResult(BaseModel):
    incident_id: str
    root_cause: str
    explanation: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    recommended_actions: list[RecommendedActionItem] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    diagnosis_status: str = "inconclusive"
    provider: str = "mock"
    model: str = "deterministic"
    hallucinated_evidence_ids: list[str] = Field(default_factory=list)


class _LLMPayload(BaseModel):
    root_cause: str
    explanation: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    recommended_actions: list[RecommendedActionItem] = Field(default_factory=list)
    uncertainties: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    diagnosis_status: str = "probable"


SYSTEM_PROMPT = (
    "You are SentinelOps, a Kubernetes incident root-cause analysis assistant. "
    "Analyze ONLY the structured incident context provided. "
    "Do NOT invent telemetry, metrics, logs, traces, or evidence IDs. "
    "Every item in evidence_ids MUST match an exact evidence_id from evidence_items. "
    "If evidence is missing or ambiguous, set diagnosis_status to 'inconclusive' and "
    "explain what evidence is missing in missing_evidence. "
    "Return strictly valid JSON matching the schema: "
    "{root_cause, explanation, evidence_ids, confidence, recommended_actions, "
    "uncertainties, missing_evidence, diagnosis_status}."
)


def validate_and_ground_result(
    payload: _LLMPayload,
    context: StructuredIncidentContext,
    *,
    provider: str,
    model: str,
) -> LLMDiagnosisResult:
    valid_ids = {item.evidence_id for item in context.evidence_items}
    cited_valid = [eid for eid in payload.evidence_ids if eid in valid_ids]
    hallucinated = [eid for eid in payload.evidence_ids if eid not in valid_ids]

    uncertainties = list(payload.uncertainties)
    missing_evidence = list(payload.missing_evidence)
    status = payload.diagnosis_status
    confidence = float(payload.confidence)

    if hallucinated:
        uncertainties.append(
            f"Removed {len(hallucinated)} ungrounded evidence citation(s) not present in incident evidence."
        )
        confidence = min(confidence, 0.55)

    if not context.evidence_items or not cited_valid:
        status = "inconclusive"
        confidence = min(confidence, 0.45)
        if not context.evidence_items:
            missing_evidence.append("No collected telemetry or Kubernetes evidence was available.")
        elif not cited_valid:
            uncertainties.append("Diagnosis could not cite valid current incident evidence.")

    if confidence < 0.5 and status == "confirmed":
        status = "inconclusive"

    return LLMDiagnosisResult(
        incident_id=context.incident_id,
        root_cause=payload.root_cause.strip() or "Inconclusive root cause.",
        explanation=payload.explanation.strip() or "Insufficient evidence to explain incident.",
        evidence_ids=cited_valid,
        confidence=round(confidence, 4),
        recommended_actions=payload.recommended_actions,
        uncertainties=uncertainties,
        missing_evidence=missing_evidence,
        diagnosis_status=status,
        provider=provider,
        model=model,
        hallucinated_evidence_ids=hallucinated,
    )


class LLMProvider(ABC):
    """Vendor-neutral interface for structured incident root-cause diagnosis."""

    provider_name: str = "base"
    model_name: str = "unknown"

    @abstractmethod
    def is_configured(self) -> bool:
        raise NotImplementedError

    @abstractmethod
    def diagnose(self, context: StructuredIncidentContext) -> LLMDiagnosisResult:
        raise NotImplementedError


class MockProvider(LLMProvider):
    """Deterministic grounded LLM stand-in for offline development and tests."""

    provider_name = "mock"

    def __init__(self, model_name: str = "deterministic-grounded-v1") -> None:
        self.model_name = model_name

    def is_configured(self) -> bool:
        return True

    def diagnose(self, context: StructuredIncidentContext) -> LLMDiagnosisResult:
        evidence_ids = [item.evidence_id for item in context.evidence_items[:5]]
        title_lower = context.title.lower()
        ns = context.namespace or "default"
        resource = context.resource or context.service or "unknown-workload"

        missing: list[str] = []
        sources_seen = {item.source for item in context.evidence_items}
        for expected in ("kubernetes", "prometheus", "loki", "jaeger"):
            if expected not in sources_seen:
                missing.append(f"No {expected} telemetry collected for this incident.")

        uncertainties: list[str] = []
        if not evidence_ids:
            payload = _LLMPayload(
                root_cause="Inconclusive: insufficient telemetry evidence collected.",
                explanation=(
                    f"Incident '{context.title}' on {ns}/{resource} has no attached "
                    "telemetry evidence items to confirm a root cause."
                ),
                evidence_ids=[],
                confidence=0.2,
                recommended_actions=[],
                uncertainties=["No direct evidence items were correlated with this incident."],
                missing_evidence=missing or ["Kubernetes events, metrics, or logs are required."],
                diagnosis_status="inconclusive",
            )
            return validate_and_ground_result(
                payload, context, provider=self.provider_name, model=self.model_name
            )

        actions: list[RecommendedActionItem] = []
        if "oom" in title_lower or "memory" in title_lower:
            root_cause = "Container memory limit exhaustion (OOMKilled / high memory pressure)."
            confidence = 0.88
            status = "probable"
            actions.append(
                RecommendedActionItem(
                    action_type="patch",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={
                        "patch": {
                            "spec": {
                                "template": {
                                    "spec": {
                                        "containers": [
                                            {
                                                "name": resource,
                                                "resources": {"limits": {"memory": "512Mi"}},
                                            }
                                        ]
                                    }
                                }
                            }
                        }
                    },
                    rationale="Increase container memory limit to prevent OOMKilled terminations.",
                    confidence=0.82,
                )
            )
            actions.append(
                RecommendedActionItem(
                    action_type="restart",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={"reason": "Clear leaked process memory after OOMKilled"},
                    rationale="Restart deployment to restore healthy pods.",
                    confidence=0.72,
                )
            )
        elif "crashloop" in title_lower:
            root_cause = "Application container repeatedly failing startup or liveness checks (CrashLoopBackOff)."
            confidence = 0.84
            status = "probable"
            actions.append(
                RecommendedActionItem(
                    action_type="rollback",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={},
                    rationale="Roll back recent deployment changes if crash started after rollout.",
                    confidence=0.78,
                )
            )
            actions.append(
                RecommendedActionItem(
                    action_type="restart",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={"reason": "Trigger controlled rollout restart"},
                    rationale="Restart workload after verifying configuration.",
                    confidence=0.65,
                )
            )
        elif "scheduling" in title_lower or "pending" in title_lower:
            root_cause = "Insufficient cluster capacity or scheduling constraints prevented pod placement."
            confidence = 0.82
            status = "probable"
            actions.append(
                RecommendedActionItem(
                    action_type="scale",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={"replicas": 1},
                    rationale="Scale replicas within available node capacity.",
                    confidence=0.7,
                )
            )
        elif "imagepull" in title_lower:
            root_cause = "Container image pull failed (ImagePullBackOff / ErrImagePull)."
            confidence = 0.86
            status = "probable"
            actions.append(
                RecommendedActionItem(
                    action_type="rollback",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={},
                    rationale="Roll back to previous deployment revision with valid container image.",
                    confidence=0.8,
                )
            )
        elif "cpu" in title_lower or "unavailable" in title_lower:
            root_cause = "Workload resource saturation or insufficient replica availability."
            confidence = 0.78
            status = "probable"
            actions.append(
                RecommendedActionItem(
                    action_type="scale",
                    resource_type="deployment",
                    namespace=ns,
                    resource_name=resource,
                    parameters={"replicas": 3},
                    rationale="Scale deployment replicas to distribute load and restore availability.",
                    confidence=0.76,
                )
            )
        else:
            root_cause = f"Observed anomaly '{context.title}' without conclusive signature."
            confidence = 0.45
            status = "inconclusive"
            uncertainties.append("Available signals did not match a high-confidence failure signature.")

        hist_note = ""
        if context.historical_incidents:
            ids = [str(h.get("incident_id", "")) for h in context.historical_incidents[:3] if h.get("incident_id")]
            if ids:
                hist_note = f" Similar historical incidents retrieved: {', '.join(ids)}."

        explanation = (
            f"Deterministic grounded analysis for {ns}/{resource} based on {len(evidence_ids)} "
            f"correlated evidence item(s) across {', '.join(sorted(sources_seen))}.{hist_note}"
        )

        payload = _LLMPayload(
            root_cause=root_cause,
            explanation=explanation,
            evidence_ids=evidence_ids,
            confidence=confidence,
            recommended_actions=actions,
            uncertainties=uncertainties,
            missing_evidence=missing,
            diagnosis_status=status,
        )
        return validate_and_ground_result(
            payload, context, provider=self.provider_name, model=self.model_name
        )


class _OpenAICompatibleProvider(LLMProvider):
    """Shared implementation for OpenAI-compatible chat-completion endpoints (Groq, OpenAI)."""

    base_url: str = ""

    def __init__(
        self,
        *,
        api_key: str | None,
        model_name: str,
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._http_client = http_client

    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip() and self.model_name.strip())

    def diagnose(self, context: StructuredIncidentContext) -> LLMDiagnosisResult:
        if not self.is_configured():
            raise RuntimeError(
                f"{self.provider_name} provider is not configured (missing API key or model)."
            )

        user_prompt = json.dumps(context.model_dump(mode="json"), separators=(",", ":"))
        request_body = {
            "model": self.model_name,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                if self._http_client is not None:
                    resp = self._http_client.post(
                        self.base_url,
                        headers=headers,
                        json=request_body,
                        timeout=self.timeout_seconds,
                    )
                else:
                    with httpx.Client(timeout=self.timeout_seconds) as client:
                        resp = client.post(
                            self.base_url,
                            headers=headers,
                            json=request_body,
                        )

                resp.raise_for_status()
                body = resp.json()
                content = body["choices"][0]["message"]["content"]
                parsed = _LLMPayload.model_validate_json(content)
                return validate_and_ground_result(
                    parsed,
                    context,
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except (httpx.HTTPError, KeyError, IndexError, ValidationError, ValueError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(min(0.5 * (attempt + 1), 1.5))

        raise RuntimeError(
            f"{self.provider_name} diagnosis failed after {self.max_retries + 1} attempt(s): {last_error}"
        )


class GroqProvider(_OpenAICompatibleProvider):
    provider_name = "groq"
    base_url = "https://api.groq.com/openai/v1/chat/completions"


class OpenAIProvider(_OpenAICompatibleProvider):
    provider_name = "openai"
    base_url = "https://api.openai.com/v1/chat/completions"


class GeminiProvider(LLMProvider):
    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None,
        model_name: str = "gemini-2.0-flash",
        timeout_seconds: float = 20.0,
        max_retries: int = 2,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._http_client = http_client

    def is_configured(self) -> bool:
        return bool(self._api_key and self._api_key.strip() and self.model_name.strip())

    def diagnose(self, context: StructuredIncidentContext) -> LLMDiagnosisResult:
        if not self.is_configured():
            raise RuntimeError("gemini provider is not configured (missing API key or model).")

        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent"
        )
        headers = {
            "x-goog-api-key": str(self._api_key),
            "Content-Type": "application/json",
        }
        payload = {
            "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": json.dumps(context.model_dump(mode="json"))}],
                }
            ],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
            },
        }

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                if self._http_client is not None:
                    resp = self._http_client.post(
                        url, headers=headers, json=payload, timeout=self.timeout_seconds
                    )
                else:
                    with httpx.Client(timeout=self.timeout_seconds) as client:
                        resp = client.post(url, headers=headers, json=payload)

                resp.raise_for_status()
                body = resp.json()
                text = body["candidates"][0]["content"]["parts"][0]["text"]
                parsed = _LLMPayload.model_validate_json(text)
                return validate_and_ground_result(
                    parsed,
                    context,
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except (httpx.HTTPError, KeyError, IndexError, ValidationError, ValueError) as exc:
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(min(0.5 * (attempt + 1), 1.5))

        raise RuntimeError(
            f"gemini diagnosis failed after {self.max_retries + 1} attempt(s): {last_error}"
        )


def create_llm_provider(app_settings: Any) -> tuple[LLMProvider, dict[str, Any]]:
    """Build the configured LLM provider and return its status metadata."""
    mode = (getattr(app_settings, "llm_provider", "auto") or "auto").strip().lower()
    timeout = float(getattr(app_settings, "llm_timeout_seconds", 20.0))
    retries = int(getattr(app_settings, "llm_max_retries", 2))

    groq_key = getattr(app_settings, "groq_api_key", None)
    groq_model = getattr(app_settings, "groq_model", "llama-3.3-70b-versatile")
    openai_key = getattr(app_settings, "openai_api_key", None)
    openai_model = getattr(app_settings, "openai_model", "gpt-4o-mini")
    gemini_key = getattr(app_settings, "gemini_api_key", None)
    gemini_model = getattr(app_settings, "gemini_model", "gemini-2.0-flash")

    if mode == "auto":
        if groq_key:
            mode = "groq"
        elif openai_key:
            mode = "openai"
        elif gemini_key:
            mode = "gemini"
        else:
            mode = "mock"

    if mode == "groq":
        provider: LLMProvider = GroqProvider(
            api_key=groq_key,
            model_name=groq_model,
            timeout_seconds=timeout,
            max_retries=retries,
        )
    elif mode == "openai":
        provider = OpenAIProvider(
            api_key=openai_key,
            model_name=openai_model,
            timeout_seconds=timeout,
            max_retries=retries,
        )
    elif mode == "gemini":
        provider = GeminiProvider(
            api_key=gemini_key,
            model_name=gemini_model,
            timeout_seconds=timeout,
            max_retries=retries,
        )
    else:
        provider = MockProvider()

    status = {
        "provider": provider.provider_name,
        "model": provider.model_name,
        "configured": provider.is_configured(),
        "mode": "mock" if provider.provider_name == "mock" else "external",
    }
    return provider, status
