import json

import httpx

from kwhku_analytics.client import BackendApiClient
from kwhku_analytics.config import AnalyticsConfig
from kwhku_analytics.detectors import HybridStatisticalAnalyzer


def test_backend_api_client_contract_roundtrip():
    captured_posts: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/api/v1/telemetry/history":
            assert request.headers.get("Authorization") == "Bearer test-jwt"
            assert request.url.params.get("customer_id") == "PLG-001"
            rows = [
                {
                    "timestamp": f"2026-12-07T00:{i:02d}:00+00:00",
                    "customerId": "PLG-001",
                    "deviceId": "ESP32-001",
                    "voltageV": 220.0,
                    "currentA": 0.9 if i < 40 else 4.5,
                    "powerW": 200.0 if i < 40 else 990.0,
                    "energyKwh": 10.0 + i * 0.01,
                    "frequencyHz": 50.0,
                    "powerFactor": 0.9,
                }
                for i in range(41)
            ]
            return httpx.Response(200, json={"ok": True, "rows": rows, "count": len(rows)})

        if request.method == "POST" and request.url.path == "/api/v1/anomalies":
            assert request.headers.get("X-Analytics-Key") == "test-analytics-key"
            body = json.loads(request.content.decode("utf-8"))
            captured_posts.append(body)
            return httpx.Response(201, json={"ok": True, "anomaly": body})

        return httpx.Response(404, json={"ok": False})

    cfg = AnalyticsConfig(
        api_base_url="http://mock-fastapi",
        analytics_api_key="test-analytics-key",
        bearer_token="test-jwt",
    )
    client = BackendApiClient(cfg, transport=httpx.MockTransport(handler))
    try:
        series = client.fetch_telemetry_history(customer_id="PLG-001", limit=100)
        assert len(series) == 41

        detections = HybridStatisticalAnalyzer(window_size=36).detect(series)
        assert len(detections) >= 1
        res = client.publish_anomaly(detections[-1])
        assert res["ok"] is True
        assert len(captured_posts) == 1
        payload = captured_posts[0]
        for key in (
            "customerId",
            "deviceId",
            "detectedAt",
            "anomalyType",
            "severity",
            "score",
            "metricName",
            "metricValue",
            "expectedRange",
            "modelVersion",
            "description",
        ):
            assert key in payload
    finally:
        client.close()
