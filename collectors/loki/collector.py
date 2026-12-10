from typing import Any
from datetime import datetime, timezone

import httpx

from collectors.base import BaseCollector
from models.evidence import Evidence


class LokiCollector(BaseCollector):
    """Collect log evidence from Grafana Loki."""

    source = "loki"

    def __init__(self, endpoint: str | None = None, timeout: float = 10.0) -> None:
        self.endpoint = endpoint
        self.timeout = timeout

    def _require_endpoint(self) -> str:
        if not self.endpoint:
            raise ValueError("Loki endpoint is required.")
        return self.endpoint.rstrip("/")

    async def health_check(self) -> dict[str, Any]:
        if not self.endpoint:
            return {"available": False, "endpoint": None, "error": "Loki endpoint is not configured"}
        endpoint = self.endpoint.rstrip("/")
        try:
            async with httpx.AsyncClient(timeout=min(5.0, self.timeout)) as client:
                resp = await client.get(f"{endpoint}/ready")
                if resp.status_code < 400:
                    return {"available": True, "endpoint": endpoint, "error": None}
                return {
                    "available": False,
                    "endpoint": endpoint,
                    "error": f"HTTP {resp.status_code}",
                }
        except Exception as exc:
            return {"available": False, "endpoint": endpoint, "error": str(exc)}

    async def collect_namespace_logs(
        self,
        *,
        namespace: str | None = None,
        pod: str | None = None,
        service: str | None = None,
        start: str | None = None,
        end: str | None = None,
        limit: int = 100,
    ) -> list[Evidence]:
        selectors: list[str] = []
        if namespace:
            selectors.append(f'namespace="{namespace}"')
        if pod:
            selectors.append(f'pod="{pod}"')
        if service:
            selectors.append(f'app="{service}"')
        if not selectors:
            selectors.append('namespace=~".+"')
        query = "{" + ",".join(selectors) + "}"
        return await self.collect(query=query, start=start, end=end, limit=limit)

    async def collect(
        self,
        *,
        query: str,
        start: str | None = None,
        end: str | None = None,
        limit: int = 100,
        **kwargs: Any,
    ) -> list[Evidence]:
        endpoint = self._require_endpoint()

        params: dict[str, Any] = {
            "query": query,
            "limit": limit,
        }

        if start is not None:
            params["start"] = start

        if end is not None:
            params["end"] = end

        async with httpx.AsyncClient() as client:
            response = await client.get(
                f"{endpoint}/loki/api/v1/query_range",
                params=params,
            )
            response.raise_for_status()
            payload = response.json()

        results: list[Evidence] = []

        for stream in payload.get("data", {}).get("result", []):
            labels = stream.get("stream", {})

            for entry in stream.get("values", []):
                if len(entry) != 2:
                    continue

                timestamp_ns, message = entry

                timestamp = datetime.fromtimestamp(
                    int(timestamp_ns) / 1_000_000_000,
                    tz=timezone.utc,
                )

                evidence = Evidence(
                    timestamp=timestamp,
                    source=self.source,
                    evidence_type="log",
                    data={
                        "message": message,
                        "labels": labels,
                    },
                )

                results.append(evidence)

        return results
