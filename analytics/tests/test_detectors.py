from datetime import datetime, timedelta, timezone

from kwhku_analytics.detectors import (
    HybridStatisticalAnalyzer,
    IQRDetector,
    MovingAverageDetector,
    StaticThresholdDetector,
    ZScoreDetector,
    evaluate_electrical_safety_alarms,
)
from kwhku_analytics.models import TelemetryPoint


def _make_series(powers: list[float], voltage: float = 220.0) -> list[TelemetryPoint]:
    base = datetime(2026, 12, 7, 0, 0, 0, tzinfo=timezone.utc)
    out = []
    e = 10.0
    for i, w in enumerate(powers):
        e += (w / 1000.0) * (5.0 / 60.0)
        out.append(
            TelemetryPoint(
                timestamp=base + timedelta(minutes=i * 5),
                customer_id="PLG-001",
                device_id="ESP32-001",
                voltage_v=voltage,
                current_a=w / voltage,
                power_w=w,
                energy_kwh=e,
            )
        )
    return out


def test_all_four_detectors_catch_clear_spike():
    powers = [200.0 + (i % 5) * 4.0 for i in range(40)] + [950.0]
    series = _make_series(powers)

    for det in (
        StaticThresholdDetector(high_power_w=650.0),
        MovingAverageDetector(window_size=24, deviation_ratio=0.65),
        ZScoreDetector(window_size=36, z_threshold=3.0),
        IQRDetector(window_size=36, k=2.0),
        HybridStatisticalAnalyzer(window_size=36, min_votes=2),
    ):
        alerts = det.detect(series)
        assert any(a.index == 40 and a.anomaly_type == "POWER_SPIKE" for a in alerts), det.name


def test_flat_baseline_no_false_positives_or_zero_div():
    series = _make_series([150.0] * 50)
    for det in (
        MovingAverageDetector(window_size=24),
        ZScoreDetector(window_size=36),
        IQRDetector(window_size=36),
        HybridStatisticalAnalyzer(window_size=36),
    ):
        assert det.detect(series) == []


def test_safety_alarms_are_distinct_from_statistical_anomalies():
    point = TelemetryPoint(
        timestamp=datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc),
        customer_id="PLG-001",
        device_id="ESP32-001",
        voltage_v=245.0,  # > 231 V safety limit
        current_a=5.2,    # > 4.0 A safety limit
        power_w=1200.0,   # > 800 W safety limit
        energy_kwh=20.0,
    )
    alarms = evaluate_electrical_safety_alarms(point)
    assert "SAFETY_VOLTAGE_HIGH" in alarms
    assert "SAFETY_CURRENT_HIGH" in alarms
    assert "SAFETY_POWER_HIGH" in alarms
