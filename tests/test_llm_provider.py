from __future__ import annotations

import json
from unittest.mock import MagicMock

import httpx
import pytest

from diagnosis.llm_provider import (
    GeminiProvider,
    GroqProvider,
    MockProvider,
    OpenAIProvider,
    StructuredEvidenceItem,
    StructuredIncidentContext,
)


def _sample_context(with_evidence: bool = True) -> StructuredIncidentContext:
    evidence = (
        [
            StructuredEvidenceItem(
                evidence_id="EV-INC-1-001",
                source="kubernetes",
                evidence_type="event",
                timestamp="2026-10-20T12:00:00+00:00",
                namespace="default",
                resource="checkout-api",
                summary="OOMKilled: container exceeded 256Mi limit",
                data={"reason": "OOMKilled"},
            ),
            StructuredEvidenceItem(
                evidence_id="EV-INC-1-002",
                source="prometheus",
                evidence_type="metric",
                timestamp="2026-10-20T12:00:00+00:00",
                namespace="default",
                resource="checkout-api",
                summary="container_memory_usage: 0.98",
                data={"metric_name": "memory", "value": 0.98},
            ),
        ]
        if with_evidence
        else []
    )
    return StructuredIncidentContext(
        incident_id="INC-1",
        title="OOMKilled",
        severity="critical",
        namespace="default",
        resource="checkout-api",
        service="checkout-api",
        evidence_items=evidence,
    )


def test_mock_provider_cites_only_valid_evidence_ids() -> None:
    provider = MockProvider()
    ctx = _sample_context(with_evidence=True)
    result = provider.diagnose(ctx)

    assert result.diagnosis_status == "probable"
    assert set(result.evidence_ids).issubset({"EV-INC-1-001", "EV-INC-1-002"})
    assert result.hallucinated_evidence_ids == []
    assert result.confidence > 0.7


def test_mock_provider_returns_inconclusive_without_evidence() -> None:
    provider = MockProvider()
    ctx = _sample_context(with_evidence=False)
    result = provider.diagnose(ctx)

    assert result.diagnosis_status == "inconclusive"
    assert result.evidence_ids == []
    assert result.confidence <= 0.45
    assert result.missing_evidence


def test_groq_provider_strips_hallucinated_evidence_ids() -> None:
    mock_http = MagicMock(spec=httpx.Client)
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "root_cause": "Container memory exhaustion",
                            "explanation": "Memory exceeded limit.",
                            "evidence_ids": ["EV-INC-1-001", "EV-FAKE-999"],
                            "confidence": 0.92,
                            "recommended_actions": [],
                            "uncertainties": [],
                            "missing_evidence": [],
                            "diagnosis_status": "confirmed",
                        }
                    )
                }
            }
        ]
    }
    mock_http.post.return_value = response

    provider = GroqProvider(
        api_key="test-key-not-real",
        model_name="llama-3.3-70b-versatile",
        http_client=mock_http,
    )
    result = provider.diagnose(_sample_context())

    assert result.provider == "groq"
    assert result.evidence_ids == ["EV-INC-1-001"]
    assert result.hallucinated_evidence_ids == ["EV-FAKE-999"]
    assert result.confidence <= 0.55
    assert any("ungrounded" in u.lower() for u in result.uncertainties)


def test_openai_and_gemini_providers_parse_structured_output() -> None:
    ctx = _sample_context()

    openai_http = MagicMock(spec=httpx.Client)
    openai_resp = MagicMock()
    openai_resp.raise_for_status.return_value = None
    openai_resp.json.return_value = {
        "choices": [
            {
                "message": {
                    "content": json.dumps(
                        {
                            "root_cause": "Memory limit exceeded",
                            "explanation": "Pod terminated with OOMKilled.",
                            "evidence_ids": ["EV-INC-1-001"],
                            "confidence": 0.85,
                            "recommended_actions": [],
                            "uncertainties": [],
                            "missing_evidence": [],
                            "diagnosis_status": "probable",
                        }
                    )
                }
            }
        ]
    }
    openai_http.post.return_value = openai_resp
    openai = OpenAIProvider(api_key="test-openai", model_name="gpt-4o-mini", http_client=openai_http)
    assert openai.diagnose(ctx).provider == "openai"

    gemini_http = MagicMock(spec=httpx.Client)
    gemini_resp = MagicMock()
    gemini_resp.raise_for_status.return_value = None
    gemini_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {
                            "text": json.dumps(
                                {
                                    "root_cause": "Memory limit exceeded",
                                    "explanation": "Pod terminated with OOMKilled.",
                                    "evidence_ids": ["EV-INC-1-001"],
                                    "confidence": 0.86,
                                    "recommended_actions": [],
                                    "uncertainties": [],
                                    "missing_evidence": [],
                                    "diagnosis_status": "probable",
                                }
                            )
                        }
                    ]
                }
            }
        ]
    }
    gemini_http.post.return_value = gemini_resp
    gemini = GeminiProvider(api_key="test-gemini", model_name="gemini-2.0-flash", http_client=gemini_http)
    gem_res = gemini.diagnose(ctx)
    assert gem_res.provider == "gemini"
    # Verify API key sent in header, never query string
    called_url = gemini_http.post.call_args.args[0]
    assert "test-gemini" not in called_url


def test_groq_provider_fails_cleanly_after_bounded_retries() -> None:
    mock_http = MagicMock(spec=httpx.Client)
    mock_http.post.side_effect = httpx.ConnectError("network down")

    provider = GroqProvider(
        api_key="test-key",
        model_name="llama-3.3-70b-versatile",
        max_retries=1,
        http_client=mock_http,
    )
    with pytest.raises(RuntimeError, match="failed after 2 attempt"):
        provider.diagnose(_sample_context())
    assert mock_http.post.call_count == 2
