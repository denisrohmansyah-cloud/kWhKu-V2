from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx

from kwhku_analytics.config import AnalyticsConfig
from kwhku_analytics.models import AnomalyDetection, TelemetryPoint


class BackendApiClient:
    """HTTP client matching docs/API_SPECIFICATION.md for telemetry read & anomaly write."""

    def __init__(
        self,
        config: AnalyticsConfig,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config = config
        self._client = httpx.Client(
            base_url=config.api_base_url,
            timeout=config.timeout_seconds,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def fetch_telemetry_history(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 300,
    ) -> list[TelemetryPoint]:
        params: dict[str, Any] = {"limit": limit}
        if customer_id:
            params["customer_id"] = customer_id
        if device_id:
            params["device_id"] = device_id
        if start:
            params["start"] = start.isoformat()
        if end:
            params["end"] = end.isoformat()

        headers: dict[str, str] = {}
        if self.config.bearer_token:
            headers["Authorization"] = f"Bearer {self.config.bearer_token}"

        resp = self._client.get("/api/v1/telemetry/history", params=params, headers=headers)
        resp.raise_for_status()
        body = resp.json()
        rows = body.get("rows", [])
        points = [TelemetryPoint.from_api_dict(r) for r in rows]
        points.sort(key=lambda p: p.timestamp)
        return points

    def publish_anomaly(self, detection: AnomalyDetection) -> dict[str, Any]:
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.config.analytics_api_key:
            headers["X-Analytics-Key"] = self.config.analytics_api_key
        elif self.config.bearer_token:
            headers["Authorization"] = f"Bearer {self.config.bearer_token}"

        resp = self._client.post(
            "/api/v1/anomalies",
            json=detection.to_api_payload(),
            headers=headers,
        )
        resp.raise_for_status()
        return resp.json()
