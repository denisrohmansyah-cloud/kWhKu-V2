from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.influx import get_influx_service
from app.db.postgres import SessionLocal
from app.models.alarm_relay import ConnectionLog, IncidentLog
from app.models.customer_device import Customer, Device
from app.services.alarm_service import AlarmService
from app.services.telegram_service import TelegramService

logger = logging.getLogger(__name__)


def run_offline_watchdog_once(db: Session, settings: Settings) -> int:
    """Mark devices OFFLINE if no reading received within DEVICE_OFFLINE_MINUTES."""
    now = datetime.now(timezone.utc)
    max_age_sec = settings.device_offline_minutes * 60
    alarm_svc = AlarmService(settings)
    telegram_svc = TelegramService(settings)
    influx = get_influx_service(settings)

    devices = (
        db.query(Device, Customer)
        .join(Customer, Device.customer_id == Customer.customer_id)
        .filter(Device.active.is_(True), Customer.active.is_(True))
        .all()
    )
    marked_offline = 0
    for device, customer in devices:
        if device.last_seen_at is None:
            continue
        last_seen = (
            device.last_seen_at
            if device.last_seen_at.tzinfo
            else device.last_seen_at.replace(tzinfo=timezone.utc)
        )
        age_sec = (now - last_seen).total_seconds()
        if age_sec > max_age_sec and device.status != "OFFLINE":
            device.status = "OFFLINE"
            device.last_status_change_at = now
            msg = f"Tidak ada data ESP32 melewati {settings.device_offline_minutes} menit."
            db.add(
                ConnectionLog(
                    timestamp=now,
                    customer_id=customer.customer_id,
                    device_id=device.device_id,
                    status="OFFLINE",
                    last_received_at=last_seen,
                    details=msg,
                )
            )
            db.add(
                IncidentLog(
                    timestamp=now,
                    customer_id=customer.customer_id,
                    device_id=device.device_id,
                    event_type="CONNECTION_LOST",
                    severity="WARNING",
                    message=msg,
                )
            )
            db.commit()
            marked_offline += 1

            try:
                influx.write_device_status(
                    customer_id=customer.customer_id,
                    device_id=device.device_id,
                    location_id=device.location_id or customer.location_id,
                    status_type="WATCHDOG_OFFLINE",
                    timestamp=now,
                    online=False,
                    status="OFFLINE",
                    detail=msg,
                )
            except Exception as exc:
                logger.warning("Influx offline write failed: %s", exc)

            try:
                cfg = alarm_svc.get_or_create_config(db, customer.customer_id)
                if cfg.alarm_enabled and cfg.alarm_device_offline_enabled:
                    telegram_svc.notify_device_offline(
                        db, customer, device, last_seen, int(age_sec // 60)
                    )
            except Exception as exc:
                logger.warning("Telegram offline notification failed: %s", exc)

    return marked_offline


async def watchdog_loop(settings: Settings, stop_event: asyncio.Event) -> None:
    while not stop_event.is_set():
        try:
            with SessionLocal() as db:
                run_offline_watchdog_once(db, settings)
        except Exception as exc:
            logger.warning("Watchdog cycle error: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            continue
