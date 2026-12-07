from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import random

from kwhku_analytics.models import TelemetryPoint


@dataclass(frozen=True)
class LabeledBenchmarkDataset:
    series: list[TelemetryPoint]
    labels: list[bool]
    scenario_tags: list[str]
    sample_interval_minutes: int = 5


def generate_benchmark_dataset(
    *,
    seed: int = 42,
    days: int = 3,
    interval_minutes: int = 5,
    customer_id: str = "PLG-001",
    device_id: str = "ESP32-001",
) -> LabeledBenchmarkDataset:
    """
    Generate a reproducible synthetic residential/kost electricity telemetry dataset
    with realistic diurnal load curve and labeled statistical anomaly episodes.
    """
    rng = random.Random(seed)
    start = datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)
    total_steps = (days * 24 * 60) // interval_minutes

    series: list[TelemetryPoint] = []
    labels: list[bool] = []
    scenario_tags: list[str] = []

    energy_kwh = 100.0
    for idx in range(total_steps):
        ts = start + timedelta(minutes=idx * interval_minutes)
        # Smooth diurnal load curve in WIB (UTC+7): low ~75 W around 03:00, high ~380 W around 19:00
        wib_hour_float = ((ts.hour + 7) % 24) + (ts.minute / 60.0)
        morning_bump = 110.0 * math.exp(-((wib_hour_float - 8.5) ** 2) / 6.0)
        evening_bump = 260.0 * math.exp(-((wib_hour_float - 19.5) ** 2) / 10.0)
        base_w = 80.0 + morning_bump + evening_bump
        noise_std = 10.0 if base_w < 130.0 else 16.0

        power_w = max(20.0, base_w + rng.gauss(0.0, noise_std))
        voltage_v = 220.0 + rng.gauss(0.0, 1.4)
        pf = 0.91
        is_anomaly = False
        tag = "NORMAL"

        # Episode 1: Sudden high power spike during daytime (day 1, steps 170..176)
        if 170 <= idx <= 176:
            power_w = 980.0 + rng.gauss(0.0, 20.0)
            is_anomaly = True
            tag = "POWER_SPIKE"

        # Episode 2: Phantom idle load late night WIB (day 2 night, steps 350..362)
        elif 350 <= idx <= 362:
            power_w = 340.0 + rng.gauss(0.0, 10.0)
            is_anomaly = True
            tag = "PHANTOM_IDLE_LOAD"

        # Episode 3: Unexpected sudden drop / outage during evening peak (day 2 evening, steps 504..512)
        elif 504 <= idx <= 512:
            power_w = 3.0 + abs(rng.gauss(0.0, 1.0))
            is_anomaly = True
            tag = "SUDDEN_DROP_OUTAGE"

        # Episode 4: Sharp abnormal surge on day 3 afternoon (steps 720..728)
        elif 720 <= idx <= 728:
            power_w = 880.0 + rng.gauss(0.0, 18.0)
            is_anomaly = True
            tag = "POWER_SPIKE"

        current_a = power_w / max(voltage_v * pf, 1.0)
        energy_kwh += (power_w / 1000.0) * (interval_minutes / 60.0)

        series.append(
            TelemetryPoint(
                timestamp=ts,
                customer_id=customer_id,
                device_id=device_id,
                voltage_v=round(voltage_v, 3),
                current_a=round(current_a, 4),
                power_w=round(power_w, 3),
                energy_kwh=round(energy_kwh, 5),
                frequency_hz=50.0,
                power_factor=pf,
                temperature_c=28.0 + rng.gauss(0.0, 0.4),
                humidity_pct=60.0 + rng.gauss(0.0, 1.0),
            )
        )
        labels.append(is_anomaly)
        scenario_tags.append(tag)

    return LabeledBenchmarkDataset(
        series=series,
        labels=labels,
        scenario_tags=scenario_tags,
        sample_interval_minutes=interval_minutes,
    )
