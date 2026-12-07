from __future__ import annotations

from datetime import datetime, timezone
import logging
import math
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.influx import InfluxBackendProtocol
from app.models.alarm_relay import ConnectionLog, IncidentLog
from app.models.customer_device import Customer, Device
from app.schemas.telemetry import TelemetryIngestRequest
from app.services.alarm_service import AlarmService
from app.services.telegram_service import TelegramService

logger = logging.getLogger(__name__)


def _parse_timestamp(raw: datetime | str | None) -> datetime | None:
    if raw is None:
        return datetime.now(timezone.utc)
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return datetime.now(timezone.utc)
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
            return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return None
    return None


class TelemetryService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.alarm_service = AlarmService(settings)

    def ingest(
        self,
        db: Session,
        influx: InfluxBackendProtocol,
        telegram: TelegramService,
        customer: Customer,
        device: Device,
        payload: TelemetryIngestRequest,
    ) -> dict[str, Any]:
        ts = _parse_timestamp(payload.timestamp)
        if ts is None:
            raise ValueError("Invalid timestamp")

        now = datetime.now(timezone.utc)
        source = (payload.source or "ESP32")[:40]

        # Check previous energy reading for counter drop audit
        counter_drop = False
        try:
            prev_list = influx.query_latest_electrical(
                customer_id=customer.customer_id,
                device_id=device.device_id,
            )
            if prev_list:
                prev = prev_list[0]
                prev_ts = prev.get("timestamp")
                if isinstance(prev_ts, datetime):
                    prev_dt = prev_ts if prev_ts.tzinfo else prev_ts.replace(tzinfo=timezone.utc)
                    prev_e = float(prev.get("energyKwh", 0.0))
                    if ts >= prev_dt and payload.energyKwh < prev_e:
                        counter_drop = True
                        db.add(
                            IncidentLog(
                                timestamp=now,
                                customer_id=customer.customer_id,
                                device_id=device.device_id,
                                event_type="ENERGY_COUNTER_DROP",
                                severity="WARNING",
                                message=(
                                    f"Energi kumulatif turun dari {prev_e} menjadi {payload.energyKwh} kWh. "
                                    "Periksa reset meter atau urutan data."
                                ),
                            )
                        )
        except Exception as exc:
            logger.warning("Counter drop pre-check skipped due to query error: %s", exc)

        # Write electrical reading to InfluxDB
        influx.write_electrical(
            customer_id=customer.customer_id,
            device_id=device.device_id,
            location_id=device.location_id or customer.location_id,
            source=source,
            timestamp=ts,
            voltage_v=payload.voltageV,
            current_a=payload.currentA,
            power_w=payload.powerW,
            energy_kwh=payload.energyKwh,
            frequency_hz=payload.frequencyHz,
            power_factor=payload.powerFactor,
        )

        # Write environment reading only if both temperatureC and humidityPct are valid
        env_saved = False
        t_val = payload.temperatureC
        h_val = payload.humidityPct
        if (
            t_val is not None
            and h_val is not None
            and math.isfinite(t_val)
            and math.isfinite(h_val)
            and 0.0 <= t_val <= 50.0
            and 0.0 <= h_val <= 100.0
        ):
            influx.write_environment(
                customer_id=customer.customer_id,
                device_id=device.device_id,
                location_id=device.location_id or customer.location_id,
                source=source,
                timestamp=ts,
                temperature_c=t_val,
                humidity_pct=h_val,
            )
            env_saved = True

        # Update device online status and connection/incident logs
        previous_status = device.status
        device.status = "ONLINE"
        device.last_seen_at = now
        if previous_status != "ONLINE":
            device.last_status_change_at = now
            db.add(
                ConnectionLog(
                    timestamp=now,
                    customer_id=customer.customer_id,
                    device_id=device.device_id,
                    status="ONLINE",
                    last_received_at=now,
                    details="Pembacaan ESP32 diterima.",
                )
            )
            if previous_status == "OFFLINE":
                latest_lost = (
                    db.query(IncidentLog)
                    .filter(
                        IncidentLog.customer_id == customer.customer_id,
                        IncidentLog.device_id == device.device_id,
                        IncidentLog.event_type == "CONNECTION_LOST",
                        IncidentLog.resolved_at.is_(None),
                    )
                    .order_by(IncidentLog.timestamp.desc())
                    .first()
                )
                if latest_lost:
                    latest_lost.resolved_at = now
                db.add(
                    IncidentLog(
                        timestamp=now,
                        customer_id=customer.customer_id,
                        device_id=device.device_id,
                        event_type="CONNECTION_RESTORED",
                        severity="INFO",
                        message="Data ESP32 kembali diterima.",
                    )
                )

        db.commit()

        try:
            influx.write_device_status(
                customer_id=customer.customer_id,
                device_id=device.device_id,
                location_id=device.location_id or customer.location_id,
                status_type="TELEMETRY_ONLINE",
                timestamp=now,
                online=True,
                status="ONLINE",
                detail="Pembacaan ESP32 diterima.",
            )
        except Exception as exc:
            logger.warning("Failed writing device status to InfluxDB: %s", exc)

        # Non-blocking Telegram & Alarm evaluation
        try:
            if previous_status == "OFFLINE":
                alarm_cfg = self.alarm_service.get_or_create_config(db, customer.customer_id)
                if alarm_cfg.alarm_enabled and alarm_cfg.alarm_device_offline_enabled:
                    telegram.notify_device_recovery(db, customer, device.device_id, now)

            alarm_reading = {
                "customerId": customer.customer_id,
                "deviceId": device.device_id,
                "voltageV": payload.voltageV,
                "currentA": payload.currentA,
                "powerW": payload.powerW,
                "frequencyHz": payload.frequencyHz,
                "powerFactor": payload.powerFactor,
                "temperatureC": t_val if env_saved else None,
                "humidityPct": h_val if env_saved else None,
                "receivedAt": now,
            }
            self.alarm_service.evaluate_reading(db, alarm_reading, telegram=telegram)
        except Exception as exc:
            logger.warning("Alarm/Telegram evaluation error (non-fatal): %s", exc)

        return {
            "ok": True,
            "message": "Reading saved",
            "customerId": customer.customer_id,
            "deviceId": device.device_id,
            "timestamp": ts.isoformat(),
            "receivedAt": now.isoformat(),
            "environmentSaved": env_saved,
            "counterDropDetected": counter_drop,
        }
