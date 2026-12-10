from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables and optional .env file."""

    app_name: str = "SentinelOps"
    environment: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000

    # Storage
    db_path: str = "data/sentinelops.db"

    # Security & CORS
    cors_origins: str = "http://localhost:8000,http://127.0.0.1:8000,http://localhost:3000,http://127.0.0.1:3000"
    api_key: str | None = None
    allowed_namespaces: str = ""
    protected_namespaces: str = "kube-system,kube-public,kube-node-lease"

    # Kubernetes & Observability
    kubernetes_namespace: str = "default"
    kubeconfig_path: str | None = None
    kube_in_cluster: bool = False
    prometheus_url: str = "http://localhost:9090"
    loki_url: str = "http://localhost:3100"
    jaeger_url: str = "http://localhost:16686"
    telemetry_timeout_seconds: float = 10.0

    # AI / LLM Provider
    llm_provider: str = "auto"
    llm_timeout_seconds: float = 20.0
    llm_max_retries: int = 2
    groq_api_key: str | None = None
    groq_model: str = "llama-3.3-70b-versatile"
    openai_api_key: str | None = None
    openai_model: str = "gpt-4o-mini"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.0-flash"

    # Embeddings & RAG
    embedding_provider: str = "deterministic"
    embedding_model: str = "all-MiniLM-L6-v2"
    embedding_dimensions: int = 384
    rcaeval_features_path: str = "data/rcaeval_case_features.csv"

    # Remediation Safety
    approval_ttl_seconds: int = 900
    max_scale_replicas: int = 50
    allow_demo_mode: bool = True

    model_config = SettingsConfigDict(
        env_prefix="SENTINELOPS_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def model_post_init(self, __context: Any) -> None:
        # Support unprefixed standard environment variable names as well.
        self.prometheus_url = os.getenv("PROMETHEUS_URL", self.prometheus_url)
        self.loki_url = os.getenv("LOKI_URL", self.loki_url)
        self.jaeger_url = os.getenv("JAEGER_URL", self.jaeger_url)

        self.llm_provider = os.getenv("LLM_PROVIDER", self.llm_provider)
        self.groq_api_key = os.getenv("GROQ_API_KEY", self.groq_api_key)
        self.groq_model = os.getenv("GROQ_MODEL", self.groq_model)
        self.openai_api_key = os.getenv("OPENAI_API_KEY", self.openai_api_key)
        self.openai_model = os.getenv("OPENAI_MODEL", self.openai_model)
        self.gemini_api_key = os.getenv("GEMINI_API_KEY", self.gemini_api_key)
        self.gemini_model = os.getenv("GEMINI_MODEL", self.gemini_model)

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    @property
    def protected_namespace_set(self) -> set[str]:
        return {
            ns.strip()
            for ns in self.protected_namespaces.split(",")
            if ns.strip()
        }

    @property
    def allowed_namespace_set(self) -> set[str]:
        return {
            ns.strip()
            for ns in self.allowed_namespaces.split(",")
            if ns.strip()
        }

    def ensure_db_parent(self) -> Path:
        path = Path(self.db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
