from __future__ import annotations

from datetime import timedelta
import math
from statistics import mean, stdev
from typing import Sequence

from kwhku_analytics.models import AnomalyDetection, TelemetryPoint


def evaluate_electrical_safety_alarms(
    point: TelemetryPoint,
    *,
    min_voltage_v: float = 198.0,
    max_voltage_v: float = 231.0,
    max_current_a: float = 4.0,
    max_power_w: float = 800.0,
    min_frequency_hz: float = 49.5,
    max_frequency_hz: float = 50.5,
    min_power_factor: float = 0.85,
) -> list[str]:
    """
    Separate electrical safety alarm check (mirroring firmware/AlarmService thresholds).
    This is NOT a statistical consumption anomaly and is never mixed into statistical anomaly scores.
    """
    triggered: list[str] = []
    if point.voltage_v < min_voltage_v:
        triggered.append("SAFETY_VOLTAGE_LOW")
    if point.voltage_v > max_voltage_v:
        triggered.append("SAFETY_VOLTAGE_HIGH")
    if point.current_a > max_current_a:
        triggered.append("SAFETY_CURRENT_HIGH")
    if point.power_w > max_power_w:
        triggered.append("SAFETY_POWER_HIGH")
    if point.frequency_hz < min_frequency_hz:
        triggered.append("SAFETY_FREQUENCY_LOW")
    if point.frequency_hz > max_frequency_hz:
        triggered.append("SAFETY_FREQUENCY_HIGH")
    if point.power_factor < min_power_factor:
        triggered.append("SAFETY_POWER_FACTOR_LOW")
    return triggered


def _severity_from_score(score: float) -> str:
    if score >= 0.90:
        return "CRITICAL"
    if score >= 0.70:
        return "HIGH"
    if score >= 0.45:
        return "MEDIUM"
    return "LOW"


def _quantile(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    frac = pos - lo
    return sorted_vals[lo] * (1.0 - frac) + sorted_vals[hi] * frac


class BaseAnomalyDetector:
    name: str = "base"
    model_version: str = "v1"

    def detect(self, series: Sequence[TelemetryPoint]) -> list[AnomalyDetection]:
        raise NotImplementedError


class StaticThresholdDetector(BaseAnomalyDetector):
    """Approach 1: Static power threshold baseline (non-adaptive)."""

    name = "static_threshold"
    model_version = "static-v1"

    def __init__(self, high_power_w: float = 650.0, low_power_w: float = 5.0) -> None:
        self.high_power_w = high_power_w
        self.low_power_w = low_power_w

    def detect(self, series: Sequence[TelemetryPoint]) -> list[AnomalyDetection]:
        alerts: list[AnomalyDetection] = []
        for idx, p in enumerate(series):
            if not math.isfinite(p.power_w):
                continue
            if p.power_w > self.high_power_w:
                ratio = (p.power_w - self.high_power_w) / max(self.high_power_w, 1.0)
                score = min(1.0, 0.5 + ratio)
                alerts.append(
                    AnomalyDetection(
                        index=idx,
                        timestamp=p.timestamp,
                        customer_id=p.customer_id,
                        device_id=p.device_id,
                        anomaly_type="POWER_SPIKE",
                        severity=_severity_from_score(score),
                        score=score,
                        metric_name="power_w",
                        metric_value=p.power_w,
                        expected_range=f"{self.low_power_w:.1f}-{self.high_power_w:.1f} W",
                        model_version=self.model_version,
                        description=f"Daya {p.power_w:.1f} W melebihi batas statis {self.high_power_w:.1f} W.",
                    )
                )
            elif p.power_w < self.low_power_w:
                score = 0.65
                alerts.append(
                    AnomalyDetection(
                        index=idx,
                        timestamp=p.timestamp,
                        customer_id=p.customer_id,
                        device_id=p.device_id,
                        anomaly_type="SUDDEN_DROP_OUTAGE",
                        severity=_severity_from_score(score),
                        score=score,
                        metric_name="power_w",
                        metric_value=p.power_w,
                        expected_range=f"{self.low_power_w:.1f}-{self.high_power_w:.1f} W",
                        model_version=self.model_version,
                        description=f"Daya {p.power_w:.1f} W turun di bawah batas minimum statis {self.low_power_w:.1f} W.",
                    )
                )
        return alerts


class MovingAverageDetector(BaseAnomalyDetector):
    """Approach 2: Rolling moving average relative deviation detector."""

    name = "moving_average"
    model_version = "ma-v1"

    def __init__(
        self,
        window_size: int = 18,
        deviation_ratio: float = 0.65,
        min_baseline_w: float = 65.0,
        max_anomaly_streak: int = 20,
    ) -> None:
        self.window_size = window_size
        self.deviation_ratio = deviation_ratio
        self.min_baseline_w = min_baseline_w
        self.max_anomaly_streak = max_anomaly_streak

    def detect(self, series: Sequence[TelemetryPoint]) -> list[AnomalyDetection]:
        alerts: list[AnomalyDetection] = []
        baseline: list[float] = []
        streak = 0
        for idx, p in enumerate(series):
            if not math.isfinite(p.power_w):
                continue
            if len(baseline) < self.window_size:
                baseline.append(p.power_w)
                continue
            win = baseline[-self.window_size :]
            ma = mean(win)
            denom = max(ma, self.min_baseline_w)
            rel_diff = abs(p.power_w - ma) / denom
            if rel_diff > self.deviation_ratio:
                score = min(1.0, rel_diff / (self.deviation_ratio * 2.0))
                is_high = p.power_w > ma
                anomaly_type = "POWER_SPIKE" if is_high else "SUDDEN_DROP_OUTAGE"
                low_exp = max(0.0, ma - denom * self.deviation_ratio)
                high_exp = ma + denom * self.deviation_ratio
                alerts.append(
                    AnomalyDetection(
                        index=idx,
                        timestamp=p.timestamp,
                        customer_id=p.customer_id,
                        device_id=p.device_id,
                        anomaly_type=anomaly_type,
                        severity=_severity_from_score(score),
                        score=score,
                        metric_name="power_w",
                        metric_value=p.power_w,
                        expected_range=f"{low_exp:.1f}-{high_exp:.1f} W",
                        model_version=self.model_version,
                        description=(
                            f"Daya {p.power_w:.1f} W menyimpang {rel_diff * 100:.1f}% dari moving average {ma:.1f} W."
                        ),
                    )
                )
                streak += 1
                if streak >= self.max_anomaly_streak:
                    baseline.append(p.power_w)
            else:
                streak = 0
                baseline.append(p.power_w)
        return alerts


class ZScoreDetector(BaseAnomalyDetector):
    """Approach 3: Rolling Z-score detector with std floor and bounded anomaly freeze."""

    name = "z_score"
    model_version = "zscore-v1"

    def __init__(
        self,
        window_size: int = 24,
        z_threshold: float = 3.2,
        min_std_w: float = 22.0,
        max_anomaly_streak: int = 20,
    ) -> None:
        self.window_size = window_size
        self.z_threshold = z_threshold
        self.min_std_w = min_std_w
        self.max_anomaly_streak = max_anomaly_streak

    def detect(self, series: Sequence[TelemetryPoint]) -> list[AnomalyDetection]:
        alerts: list[AnomalyDetection] = []
        baseline: list[float] = []
        streak = 0
        for idx, p in enumerate(series):
            if not math.isfinite(p.power_w):
                continue
            if len(baseline) < self.window_size:
                baseline.append(p.power_w)
                continue
            win = baseline[-self.window_size :]
            mu = mean(win)
            sigma = max(stdev(win) if len(win) > 1 else 0.0, self.min_std_w)
            z = (p.power_w - mu) / sigma
            if abs(z) >= self.z_threshold:
                score = min(1.0, abs(z) / (self.z_threshold * 2.0))
                anomaly_type = "POWER_SPIKE" if z > 0 else "SUDDEN_DROP_OUTAGE"
                low_exp = max(0.0, mu - self.z_threshold * sigma)
                high_exp = mu + self.z_threshold * sigma
                alerts.append(
                    AnomalyDetection(
                        index=idx,
                        timestamp=p.timestamp,
                        customer_id=p.customer_id,
                        device_id=p.device_id,
                        anomaly_type=anomaly_type,
                        severity=_severity_from_score(score),
                        score=score,
                        metric_name="power_w",
                        metric_value=p.power_w,
                        expected_range=f"{low_exp:.1f}-{high_exp:.1f} W",
                        model_version=self.model_version,
                        description=(
                            f"Z-score {z:.2f} pada power_w ({p.power_w:.1f} W vs rata-rata {mu:.1f} W, std {sigma:.1f} W)."
                        ),
                    )
                )
                streak += 1
                if streak >= self.max_anomaly_streak:
                    baseline.append(p.power_w)
            else:
                streak = 0
                baseline.append(p.power_w)
        return alerts


class IQRDetector(BaseAnomalyDetector):
    """Approach 4: Rolling Interquartile Range (Tukey fence) detector."""

    name = "iqr"
    model_version = "iqr-v1"

    def __init__(
        self,
        window_size: int = 24,
        k: float = 2.2,
        min_iqr_w: float = 30.0,
        max_anomaly_streak: int = 20,
    ) -> None:
        self.window_size = window_size
        self.k = k
        self.min_iqr_w = min_iqr_w
        self.max_anomaly_streak = max_anomaly_streak

    def detect(self, series: Sequence[TelemetryPoint]) -> list[AnomalyDetection]:
        alerts: list[AnomalyDetection] = []
        baseline: list[float] = []
        streak = 0
        for idx, p in enumerate(series):
            if not math.isfinite(p.power_w):
                continue
            if len(baseline) < self.window_size:
                baseline.append(p.power_w)
                continue
            win = sorted(baseline[-self.window_size :])
            q1 = _quantile(win, 0.25)
            q3 = _quantile(win, 0.75)
            iqr = max(q3 - q1, self.min_iqr_w)
            lower = max(0.0, q1 - self.k * iqr)
            upper = q3 + self.k * iqr

            if p.power_w > upper or p.power_w < lower:
                dist = (p.power_w - upper) if p.power_w > upper else (lower - p.power_w)
                score = min(1.0, 0.5 + dist / max(self.k * iqr * 2.0, 1.0))
                anomaly_type = "POWER_SPIKE" if p.power_w > upper else "SUDDEN_DROP_OUTAGE"
                alerts.append(
                    AnomalyDetection(
                        index=idx,
                        timestamp=p.timestamp,
                        customer_id=p.customer_id,
                        device_id=p.device_id,
                        anomaly_type=anomaly_type,
                        severity=_severity_from_score(score),
                        score=score,
                        metric_name="power_w",
                        metric_value=p.power_w,
                        expected_range=f"{lower:.1f}-{upper:.1f} W",
                        model_version=self.model_version,
                        description=(
                            f"Nilai power_w {p.power_w:.1f} W berada di luar rentang IQR [{lower:.1f}, {upper:.1f}] W."
                        ),
                    )
                )
                streak += 1
                if streak >= self.max_anomaly_streak:
                    baseline.append(p.power_w)
            else:
                streak = 0
                baseline.append(p.power_w)
        return alerts


class HybridStatisticalAnalyzer(BaseAnomalyDetector):
    """
    Production statistical analyzer combining Moving Average, Z-score, and IQR
    with parameter attribution across power_w and current_a.
    """

    name = "hybrid_statistical"
    model_version = "hybrid-stat-v1"

    def __init__(self, window_size: int = 24, min_votes: int = 2) -> None:
        self.ma = MovingAverageDetector(window_size=min(18, window_size))
        self.zscore = ZScoreDetector(window_size=window_size)
        self.iqr = IQRDetector(window_size=window_size)
        self.min_votes = min_votes

    def detect(self, series: Sequence[TelemetryPoint]) -> list[AnomalyDetection]:
        ma_map = {a.index: a for a in self.ma.detect(series)}
        z_map = {a.index: a for a in self.zscore.detect(series)}
        iqr_map = {a.index: a for a in self.iqr.detect(series)}

        alerts: list[AnomalyDetection] = []
        for idx, p in enumerate(series):
            votes = [m[idx] for m in (ma_map, z_map, iqr_map) if idx in m]
            if len(votes) < self.min_votes:
                continue

            avg_score = min(1.0, sum(v.score for v in votes) / len(votes) + (0.1 if len(votes) == 3 else 0.0))
            primary = z_map.get(idx) or iqr_map.get(idx) or votes[0]
            methods = ", ".join(v.model_version for v in votes)

            hour_wib = (p.timestamp + timedelta(hours=7)).hour
            anomaly_type = primary.anomaly_type
            if anomaly_type == "POWER_SPIKE" and (hour_wib >= 23 or hour_wib <= 4):
                anomaly_type = "PHANTOM_IDLE_LOAD"

            alerts.append(
                AnomalyDetection(
                    index=idx,
                    timestamp=p.timestamp,
                    customer_id=p.customer_id,
                    device_id=p.device_id,
                    anomaly_type=anomaly_type,
                    severity=_severity_from_score(avg_score),
                    score=avg_score,
                    metric_name="power_w",
                    metric_value=p.power_w,
                    expected_range=primary.expected_range,
                    model_version=self.model_version,
                    description=(
                        f"Anomali statistik terdeteksi oleh {len(votes)}/3 metode ({methods}) "
                        f"pada power_w={p.power_w:.1f} W, current_a={p.current_a:.2f} A, voltage_v={p.voltage_v:.1f} V."
                    ),
                )
            )
        return alerts
