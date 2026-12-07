from __future__ import annotations

from datetime import datetime, timedelta, timezone
import math
from typing import Any
from zoneinfo import ZoneInfo

# Upload ESP32 normalnya setiap 60 detik. Interval > 5 menit dianggap gap dan tidak diinterpolasi.
ENERGY_MAX_GAP_MS = 5 * 60 * 1000
DAILY_COST_WINDOW_MS = 24 * 60 * 60 * 1000
DAILY_COST_MIN_COVERAGE_MS = 18 * 60 * 60 * 1000


def tariff_for_power_va(va: int) -> float:
    if va <= 450:
        return 415.0
    if va <= 900:
        return 605.0
    if va <= 2200:
        return 1444.70
    return 1699.53


def _to_datetime(ts: datetime | str | None) -> datetime | None:
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts if ts.tzinfo is not None else ts.replace(tzinfo=timezone.utc)
    if isinstance(ts, str):
        raw = ts.strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(raw)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


def _to_ms(ts: datetime | str | None) -> float | None:
    dt = _to_datetime(ts)
    if dt is None:
        return None
    return dt.timestamp() * 1000.0


def _finite_number(val: Any) -> float | None:
    if val is None or (isinstance(val, str) and not val.strip()):
        return None
    try:
        n = float(val)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def apply_reset_baseline(
    readings: list[dict[str, Any]],
    customer_id: str,
    reset_at: datetime | None,
    baseline_energy_kwh: float | None,
) -> list[dict[str, Any]]:
    """Anchor energy calculation to the latest customer billing reset period."""
    if reset_at is None or baseline_energy_kwh is None:
        return readings
    reset_ms = _to_ms(reset_at)
    if reset_ms is None:
        return readings
    after_reset = []
    for r in readings:
        t_ms = _to_ms(r.get("timestamp"))
        if t_ms is not None and t_ms > reset_ms:
            after_reset.append(r)
    anchor = {
        "timestamp": reset_at.astimezone(timezone.utc).isoformat(),
        "energyKwh": float(baseline_energy_kwh),
        "customerId": customer_id,
        "deviceId": "",
        "source": "CALCULATION_BASELINE",
    }
    combined = after_reset + [anchor]
    combined.sort(key=lambda r: _to_ms(r.get("timestamp")) or 0.0, reverse=True)
    return combined


def energy_series_with_reset_offsets(readings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep cumulative energy monotonic across PZEM counter resets."""
    valid: list[tuple[float, dict[str, Any], float]] = []
    for r in readings or []:
        t_ms = _to_ms(r.get("timestamp"))
        e = _finite_number(r.get("energyKwh"))
        if t_ms is not None and e is not None:
            valid.append((t_ms, r, e))
    valid.sort(key=lambda item: item[0])

    offset = 0.0
    previous_raw: float | None = None
    out: list[dict[str, Any]] = []
    for _, r, raw in valid:
        if previous_raw is not None and raw < previous_raw:
            offset += previous_raw
        normalized = dict(r)
        normalized["energyKwh"] = offset + raw
        previous_raw = raw
        out.append(normalized)
    return out


def energy_stats_between(
    readings: list[dict[str, Any]],
    start_ms: float,
    end_ms: float,
) -> dict[str, Any]:
    ordered = energy_series_with_reset_offsets(readings)
    energy_kwh = 0.0
    covered_ms = 0.0
    valid_intervals = 0
    skipped_gaps = 0

    for i in range(1, len(ordered)):
        a, b = ordered[i - 1], ordered[i]
        t0 = _to_ms(a.get("timestamp"))
        t1 = _to_ms(b.get("timestamp"))
        e0 = _finite_number(a.get("energyKwh"))
        e1 = _finite_number(b.get("energyKwh"))
        if t0 is None or t1 is None or t1 <= t0 or e0 is None or e1 is None or e1 < e0:
            continue
        duration = t1 - t0
        if duration > ENERGY_MAX_GAP_MS:
            skipped_gaps += 1
            continue
        overlap = max(0.0, min(t1, end_ms) - max(t0, start_ms))
        if overlap <= 0:
            continue
        energy_kwh += (e1 - e0) * (overlap / duration)
        covered_ms += overlap
        valid_intervals += 1

    return {
        "energyKwh": energy_kwh,
        "coveredMs": covered_ms,
        "validIntervals": valid_intervals,
        "skippedGaps": skipped_gaps,
    }


def energy_between(
    readings: list[dict[str, Any]],
    start_ms: float,
    end_ms: float,
) -> float:
    if not readings or len(readings) < 2 or not math.isfinite(start_ms) or not math.isfinite(end_ms) or end_ms <= start_ms:
        return 0.0
    return float(energy_stats_between(readings, start_ms, end_ms)["energyKwh"])


def estimate_daily_cost(
    readings: list[dict[str, Any]],
    tariff_rp_per_kwh: float,
    now: datetime | None = None,
) -> float:
    if not readings or len(readings) < 2 or tariff_rp_per_kwh <= 0:
        return 0.0
    ordered = energy_series_with_reset_offsets(readings)
    if len(ordered) < 2:
        return 0.0
    latest_ms = _to_ms(ordered[-1].get("timestamp"))
    if latest_ms is None:
        return 0.0
    now_ms = (now or datetime.now(timezone.utc)).timestamp() * 1000.0
    if now_ms - latest_ms > ENERGY_MAX_GAP_MS:
        return 0.0
    stats = energy_stats_between(ordered, latest_ms - DAILY_COST_WINDOW_MS, latest_ms)
    if stats["coveredMs"] < DAILY_COST_MIN_COVERAGE_MS or stats["validIntervals"] < 2:
        return 0.0
    covered_hours = stats["coveredMs"] / 3_600_000.0
    return (stats["energyKwh"] / covered_hours) * 24.0 * float(tariff_rp_per_kwh)


def daily_usage(
    readings: list[dict[str, Any]],
    tariff_rp_per_kwh: float,
    customer_id: str,
    tz_name: str = "Asia/Jakarta",
) -> list[dict[str, Any]]:
    tz = ZoneInfo(tz_name)
    asc = energy_series_with_reset_offsets(readings)
    buckets: dict[str, float] = {}

    for i in range(1, len(asc)):
        r0, r1 = asc[i - 1], asc[i]
        t0 = _to_ms(r0.get("timestamp"))
        t1 = _to_ms(r1.get("timestamp"))
        e0 = _finite_number(r0.get("energyKwh"))
        e1 = _finite_number(r1.get("energyKwh"))
        if t0 is None or t1 is None or t1 <= t0 or e0 is None or e1 is None:
            continue
        if (t1 - t0) > ENERGY_MAX_GAP_MS:
            continue
        cursor = t0
        while cursor < t1:
            dt_cursor = datetime.fromtimestamp(cursor / 1000.0, tz=timezone.utc).astimezone(tz)
            day_str = dt_cursor.strftime("%Y-%m-%d")
            day_start = datetime(dt_cursor.year, dt_cursor.month, dt_cursor.day, tzinfo=tz)
            next_day_ms = (day_start + timedelta(days=1)).timestamp() * 1000.0
            end = min(t1, next_day_ms)
            if end <= cursor:
                break
            share = (e1 - e0) * ((end - cursor) / (t1 - t0))
            if math.isfinite(share) and share >= 0:
                buckets[day_str] = buckets.get(day_str, 0.0) + share
            cursor = end

    keys = sorted(buckets.keys())[-62:]
    return [
        {
            "customerId": customer_id,
            "date": k,
            "kwh": buckets[k],
            "costRp": buckets[k] * float(tariff_rp_per_kwh),
        }
        for k in keys
    ]
