from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass(frozen=True)
class TelemetryPoint:
    timestamp: datetime
    customer_id: str
    device_id: str
    voltage_v: float
    current_a: float
    power_w: float
    energy_kwh: float
    frequency_hz: float = 50.0
    power_factor: float = 0.9
    temperature_c: float | None = None
    humidity_pct: float | None = None

    @classmethod
    def from_api_dict(cls, row: dict[str, Any]) -> "TelemetryPoint":
        raw_ts = row["timestamp"]
        if isinstance(raw_ts, datetime):
            ts = raw_ts
        else:
            text = str(raw_ts).strip()
            if text.endswith("Z"):
                text = text[:-1] + "+00:00"
            ts = datetime.fromisoformat(text)
        return cls(
            timestamp=ts,
            customer_id=str(row["customerId"]),
            device_id=str(row["deviceId"]),
            voltage_v=float(row.get("voltageV", 0.0)),
            current_a=float(row.get("currentA", 0.0)),
            power_w=float(row.get("powerW", 0.0)),
            energy_kwh=float(row.get("energyKwh", 0.0)),
            frequency_hz=float(row.get("frequencyHz", 50.0)),
            power_factor=float(row.get("powerFactor", 0.9)),
            temperature_c=float(row["temperatureC"]) if row.get("temperatureC") is not None else None,
            humidity_pct=float(row["humidityPct"]) if row.get("humidityPct") is not None else None,
        )


@dataclass(frozen=True)
class AnomalyDetection:
    index: int
    timestamp: datetime
    customer_id: str
    device_id: str
    anomaly_type: str
    severity: str
    score: float
    metric_name: str
    metric_value: float
    expected_range: str
    model_version: str
    description: str

    def to_api_payload(self) -> dict[str, Any]:
        """Convert to exact POST /api/v1/anomalies payload from docs/API_SPECIFICATION.md."""
        return {
            "customerId": self.customer_id,
            "deviceId": self.device_id,
            "detectedAt": self.timestamp.isoformat(),
            "anomalyType": self.anomaly_type,
            "severity": self.severity,
            "score": round(float(self.score), 4),
            "metricName": self.metric_name,
            "metricValue": round(float(self.metric_value), 4),
            "expectedRange": self.expected_range,
            "modelVersion": self.model_version,
            "description": self.description,
        }


@dataclass(frozen=True)
class EvaluationMetrics:
    detector_name: str
    true_positives: int
    false_positives: int
    true_negatives: int
    false_negatives: int
    precision: float
    recall: float
    f1_score: float
    false_positive_rate: float
    mean_detection_delay_samples: float | None
    median_detection_delay_samples: float | None
    detected_episodes: int
    total_episodes: int
    extra: dict[str, Any] = field(default_factory=dict)
