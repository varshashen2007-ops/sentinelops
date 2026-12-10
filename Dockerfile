FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    SENTINELOPS_HOST=0.0.0.0 \
    SENTINELOPS_PORT=8000 \
    SENTINELOPS_DB_PATH=/app/data/sentinelops.db

WORKDIR /app

# Install core runtime dependencies without forcing heavy GPU/CUDA downloads
COPY requirements.txt /app/requirements.txt
RUN pip install --upgrade pip && \
    pip install fastapi "uvicorn[standard]" kubernetes httpx requests pydantic pydantic-settings prometheus-api-client numpy pandas pytest pytest-asyncio

COPY backend /app/backend
COPY collectors /app/collectors
COPY correlation /app/correlation
COPY counterfactual /app/counterfactual
COPY diagnosis /app/diagnosis
COPY embeddings /app/embeddings
COPY frontend /app/frontend
COPY incident_engine /app/incident_engine
COPY learning /app/learning
COPY models /app/models
COPY rag /app/rag
COPY remediation /app/remediation
COPY storage /app/storage
COPY telemetry /app/telemetry
COPY verification /app/verification
COPY pytest.ini /app/pytest.ini

RUN mkdir -p /app/data && \
    addgroup --system sentinelops && \
    adduser --system --ingroup sentinelops sentinelops && \
    chown -R sentinelops:sentinelops /app

USER sentinelops

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health')" || exit 1

CMD ["uvicorn", "backend.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
