from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any
import uuid

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.influx import InfluxBackendProtocol
from app.models.alarm_relay import (
    AlarmConfig,
    RelayCommand,
    RelayConfig,
    RelayEvent,
    RelayStatus,
)
from app.models.customer_device import Customer, Device
from app.schemas.alarm_relay import (
    DeviceRelayAckRequest,
    DeviceRelayStatusRequest,
    RelayConfigPayload,
)
from app.services.alarm_service import ALARM_FLAG_ATTRS, AlarmService
from app.services.telegram_service import TelegramService

logger = logging.getLogger(__name__)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


class RelayService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.alarm_service = AlarmService(settings)

    def get_or_create_config(self, db: Session, customer_id: str) -> RelayConfig:
        cfg = db.query(RelayConfig).filter(RelayConfig.customer_id == customer_id).first()
        if cfg is None:
            cfg = RelayConfig(customer_id=customer_id, updated_by="SYSTEM_DEFAULT")
            db.add(cfg)
            db.commit()
            db.refresh(cfg)
        return cfg

    def serialize_config(self, db: Session, customer_id: str) -> dict[str, Any]:
        cfg = self.get_or_create_config(db, customer_id)
        alarm = self.alarm_service.get_or_create_config(db, customer_id)
        out: dict[str, Any] = {
            "enabled": cfg.enabled,
            "mode": cfg.mode,
            "autoRecover": cfg.auto_recover,
            "recoverStableSeconds": cfg.recover_stable_seconds,
            "minVoltageV": alarm.min_voltage_v,
            "maxVoltageV": alarm.max_voltage_v,
            "maxCurrentA": alarm.max_current_a,
            "maxPowerW": alarm.max_power_w,
            "minFrequencyHz": alarm.min_frequency_hz,
            "maxFrequencyHz": alarm.max_frequency_hz,
            "minPowerFactor": alarm.min_power_factor,
            "maxTemperatureC": alarm.max_temperature_c,
            "minHumidityPct": alarm.min_humidity_pct,
            "maxHumidityPct": alarm.max_humidity_pct,
            "updatedAt": cfg.updated_at.isoformat() if cfg.updated_at else "",
            "updatedBy": cfg.updated_by,
        }
        for camel, snake in ALARM_FLAG_ATTRS:
            out[camel] = bool(getattr(cfg, snake))
        return out

    def save_config(
        self,
        db: Session,
        customer_id: str,
        payload: RelayConfigPayload,
        actor: str,
    ) -> dict[str, Any]:
        device = db.query(Device).filter(Device.customer_id == customer_id, Device.active.is_(True)).first()
        cfg = self.get_or_create_config(db, customer_id)
        now = datetime.now(timezone.utc)
        cfg.enabled = payload.enabled
        cfg.mode = payload.mode
        cfg.auto_recover = payload.autoRecover
        cfg.recover_stable_seconds = payload.recoverStableSeconds
        for camel, snake in ALARM_FLAG_ATTRS:
            setattr(cfg, snake, getattr(payload, camel))
        cfg.updated_at = now
        cfg.updated_by = actor

        # Bidirectional sync of 10 interlock flags to AlarmConfig
        alarm_cfg = self.alarm_service.get_or_create_config(db, customer_id)
        for camel, snake in ALARM_FLAG_ATTRS:
            setattr(alarm_cfg, snake, getattr(payload, camel))

        db.add(
            RelayEvent(
                timestamp=now,
                customer_id=customer_id,
                device_id=device.device_id if device else "-",
                event="CONFIG_UPDATED",
                state=payload.mode,
                reason="Konfigurasi relay diperbarui",
                source="WEBSITE",
                detail=actor,
            )
        )
        db.commit()
        return self.serialize_config(db, customer_id)

    def _expire_if_stale(self, db: Session, cmd: RelayCommand, now: datetime) -> bool:
        created = _aware(cmd.created_at)
        if created is None:
            return False
        age_sec = (now - created).total_seconds()
        if age_sec > self.settings.relay_command_expire_seconds:
            cmd.status = "EXPIRED"
            db.add(
                RelayEvent(
                    timestamp=now,
                    customer_id=cmd.customer_id,
                    device_id=cmd.device_id,
                    event="COMMAND_EXPIRED",
                    state=cmd.desired_state,
                    reason=f"Perintah kedaluwarsa setelah {self.settings.relay_command_expire_seconds} detik",
                    source="SERVER",
                    detail=cmd.command_id,
                )
            )
            db.commit()
            return True
        return False

    def queue_command(
        self,
        db: Session,
        *,
        customer_id: str,
        mode: str,
        desired_state: str,
        actor: str,
        from_telegram: bool = False,
    ) -> dict[str, Any]:
        customer = (
            db.query(Customer)
            .filter(Customer.customer_id == customer_id, Customer.active.is_(True))
            .first()
        )
        if not customer:
            return {"ok": False, "message": "Pelanggan tidak ditemukan atau tidak aktif."}

        device = (
            db.query(Device)
            .filter(Device.customer_id == customer_id, Device.active.is_(True))
            .first()
        )
        if not device:
            return {"ok": False, "message": "Perangkat aktif untuk pelanggan ini belum terdaftar."}

        cfg = self.get_or_create_config(db, customer_id)
        is_auto_reset = mode == "AUTO_RESET" and desired_state == "ON"

        if from_telegram:
            if desired_state == "ON" and not is_auto_reset and (not cfg.enabled or cfg.mode != "MANUAL"):
                return {"ok": False, "message": "Perintah ON hanya tersedia ketika kendali aktif dan mode MANUAL."}
            if desired_state == "OFF" and cfg.mode not in ("MANUAL", "AUTO"):
                return {"ok": False, "message": "Mode relay tidak valid; perintah OFF ditolak server."}
            if is_auto_reset and (not cfg.enabled or cfg.mode != "AUTO" or cfg.auto_recover):
                return {"ok": False, "message": "RESET hanya tersedia pada mode AUTO dengan pemulihan manual."}

            status_row = db.query(RelayStatus).filter(RelayStatus.device_id == device.device_id).first()
            now = datetime.now(timezone.utc)
            reported = _aware(status_row.last_reported_at) if status_row else None
            fresh = (
                reported is not None
                and 0 <= (now - reported).total_seconds() <= self.settings.relay_heartbeat_stale_seconds
            )
            if (desired_state == "ON" or is_auto_reset) and not fresh:
                return {
                    "ok": False,
                    "message": f"Status ESP32 tidak terbaru (heartbeat lebih dari {self.settings.relay_heartbeat_stale_seconds} detik). Perintah ON/RESET ditahan.",
                }
            if is_auto_reset and status_row and status_row.output_state != "OFF":
                return {
                    "ok": False,
                    "message": "RESET ditahan: output relay harus terkonfirmasi OFF terlebih dahulu.",
                }
        else:
            if not is_auto_reset and (mode != "MANUAL" or desired_state not in ("ON", "OFF")):
                return {"ok": False, "message": "Perintah harus ON/OFF pada MANUAL atau RESET pada AUTO."}
            if not cfg.enabled:
                return {"ok": False, "message": "Aktifkan kendali relay terlebih dahulu."}
            if is_auto_reset:
                if cfg.mode != "AUTO" or cfg.auto_recover is not False:
                    return {"ok": False, "message": "Reset manual hanya tersedia pada AUTO dengan pemulihan manual."}
            elif cfg.mode != "MANUAL":
                return {"ok": False, "message": "Pilih mode MANUAL sebelum mengirim perintah ON/OFF."}

        now = datetime.now(timezone.utc)
        latest = (
            db.query(RelayCommand)
            .filter(RelayCommand.customer_id == customer_id, RelayCommand.device_id == device.device_id)
            .order_by(RelayCommand.created_at.desc())
            .first()
        )
        if latest and latest.status == "PENDING":
            expired = self._expire_if_stale(db, latest, now)
            if not expired:
                if from_telegram and desired_state == "OFF" and latest.desired_state != "OFF":
                    latest.status = "SUPERSEDED"
                    db.add(
                        RelayEvent(
                            timestamp=now,
                            customer_id=customer_id,
                            device_id=device.device_id,
                            event="COMMAND_SUPERSEDED",
                            state="OFF",
                            reason="Perintah OFF Telegram memprioritaskan perintah sebelumnya yang belum dikonfirmasi",
                            source="TELEGRAM",
                            detail=latest.command_id,
                        )
                    )
                else:
                    return {
                        "ok": False,
                        "status": "PENDING",
                        "commandId": latest.command_id,
                        "message": "Masih ada perintah relay yang menunggu konfirmasi ESP32. Tunggu hingga selesai sebelum mengirim perintah baru.",
                    }

        prefix = "RLY-TG-" if from_telegram else "RLY-"
        cmd_id = f"{prefix}{uuid.uuid4()}"
        cmd_mode = "AUTO_RESET" if is_auto_reset else "MANUAL"
        cmd_state = "ON" if is_auto_reset else desired_state
        reason = (
            "Reset manual trip AUTO"
            if is_auto_reset
            else (f"Perintah Telegram {desired_state}" if from_telegram else "Perintah manual dari dashboard")
        )
        source = "TELEGRAM" if from_telegram else "WEBSITE"
        event_name = (
            ("TELEGRAM_AUTO_RESET_QUEUED" if is_auto_reset else "TELEGRAM_COMMAND_QUEUED")
            if from_telegram
            else ("AUTO_RESET_QUEUED" if is_auto_reset else "COMMAND_QUEUED")
        )

        db.add(
            RelayCommand(
                command_id=cmd_id,
                customer_id=customer_id,
                device_id=device.device_id,
                mode=cmd_mode,
                desired_state=cmd_state,
                reason=reason,
                status="PENDING",
                created_by=actor,
                created_at=now,
            )
        )
        db.add(
            RelayEvent(
                timestamp=now,
                customer_id=customer_id,
                device_id=device.device_id,
                event=event_name,
                state="RESET" if is_auto_reset else cmd_state,
                reason=reason,
                source=source,
                detail=cmd_id,
            )
        )
        db.commit()
        return {
            "ok": True,
            "commandId": cmd_id,
            "status": "PENDING",
            "message": "Perintah masuk antrean. Menunggu ESP32 mengambil dan mengonfirmasi perintah.",
        }

    def _upsert_status(
        self,
        db: Session,
        influx: InfluxBackendProtocol | None,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        output_state: str,
        reason: str,
        decision_state: str,
        decision_reason: str,
        measurements: dict[str, Any],
        status_type: str = "RELAY_HEARTBEAT",
    ) -> None:
        now = datetime.now(timezone.utc)
        row = db.query(RelayStatus).filter(RelayStatus.device_id == device_id).first()
        changed = (
            row is None
            or row.output_state != output_state
            or (row.reason or "") != (reason or "")
            or (row.decision_state or "UNKNOWN") != (decision_state or "UNKNOWN")
            or (row.decision_reason or "") != (decision_reason or "")
        )
        if row is None:
            row = RelayStatus(device_id=device_id, customer_id=customer_id)
            db.add(row)

        row.output_state = output_state
        row.reason = reason or ""
        row.decision_state = decision_state or "UNKNOWN"
        row.decision_reason = decision_reason or ""
        row.voltage_v = measurements.get("voltageV")
        row.current_a = measurements.get("currentA")
        row.power_w = measurements.get("powerW")
        row.energy_kwh = measurements.get("energyKwh")
        row.frequency_hz = measurements.get("frequencyHz")
        row.power_factor = measurements.get("powerFactor")
        row.temperature_c = measurements.get("temperatureC")
        row.humidity_pct = measurements.get("humidityPct")
        row.last_reported_at = now

        if changed:
            db.add(
                RelayEvent(
                    timestamp=now,
                    customer_id=customer_id,
                    device_id=device_id,
                    event="STATE_CHANGE",
                    state=output_state,
                    reason=reason or "Perubahan output GPIO",
                    source="ESP32",
                    detail=f"Keputusan: {decision_state or 'UNKNOWN'} — {decision_reason or ''}"[:250],
                )
            )
        db.commit()

        if influx is not None:
            try:
                influx.write_device_status(
                    customer_id=customer_id,
                    device_id=device_id,
                    location_id=location_id,
                    status_type=status_type,
                    timestamp=now,
                    online=True,
                    status="ONLINE",
                    output_state=output_state,
                    decision_state=decision_state or "UNKNOWN",
                    detail=reason or decision_reason or "",
                )
            except Exception as exc:
                logger.warning("Failed writing relay status to InfluxDB: %s", exc)

    def device_poll(self, db: Session, customer_id: str, device_id: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        latest = (
            db.query(RelayCommand)
            .filter(RelayCommand.customer_id == customer_id, RelayCommand.device_id == device_id)
            .order_by(RelayCommand.created_at.desc())
            .first()
        )
        command_out = None
        if latest and latest.status == "PENDING":
            if not self._expire_if_stale(db, latest, now):
                command_out = {
                    "commandId": latest.command_id,
                    "mode": latest.mode,
                    "desiredState": latest.desired_state,
                    "status": latest.status,
                }
        return {
            "ok": True,
            "command": command_out,
            "relayConfig": self.serialize_config(db, customer_id),
        }

    def device_ack(
        self,
        db: Session,
        influx: InfluxBackendProtocol | None,
        telegram: TelegramService | None,
        device: Device,
        payload: DeviceRelayAckRequest,
    ) -> dict[str, Any]:
        cmd = (
            db.query(RelayCommand)
            .filter(
                RelayCommand.command_id == payload.commandId,
                RelayCommand.customer_id == device.customer_id,
                RelayCommand.device_id == device.device_id,
            )
            .first()
        )
        if not cmd:
            return {"ok": False, "message": "Command tidak ditemukan."}

        reported = payload.outputState.upper()
        state = reported if reported in ("ON", "OFF") else "UNKNOWN"
        desired = cmd.desired_state.upper()
        matched = desired == state

        if cmd.status == "ACKNOWLEDGED" and matched:
            return {"ok": True, "alreadyAcknowledged": True}

        now = datetime.now(timezone.utc)
        cmd.status = "ACKNOWLEDGED" if matched else "FAILED"
        cmd.ack_at = now
        cmd.actual_state = state
        detail = (payload.detail or "")[:180]
        if not matched:
            detail = f"{detail} | STATE_MISMATCH: diminta {desired}, dilaporkan {state}".strip(" |")[:250]
        cmd.detail = detail

        db.add(
            RelayEvent(
                timestamp=now,
                customer_id=device.customer_id,
                device_id=device.device_id,
                event="COMMAND_ACK" if matched else "COMMAND_STATE_MISMATCH",
                state=state,
                reason="Konfirmasi ESP32 sesuai perintah" if matched else "State output tidak sesuai state yang diminta",
                source="ESP32",
                detail=cmd.command_id,
            )
        )
        db.commit()

        self._upsert_status(
            db,
            influx,
            customer_id=device.customer_id,
            device_id=device.device_id,
            location_id=device.location_id,
            output_state=state,
            reason=detail,
            decision_state=payload.decisionState,
            decision_reason=payload.decisionReason[:180],
            measurements=payload.model_dump(),
            status_type="RELAY_ACK",
        )

        if telegram is not None:
            telegram.notify_relay_ack(db, device.customer_id, cmd.command_id, matched, state, detail)

        if matched:
            return {"ok": True}
        return {"ok": False, "message": "State output tidak sesuai perintah.", "expected": desired, "actual": state}

    def device_status(
        self,
        db: Session,
        influx: InfluxBackendProtocol | None,
        device: Device,
        payload: DeviceRelayStatusRequest,
    ) -> dict[str, Any]:
        reported = payload.outputState.upper()
        state = reported if reported in ("ON", "OFF") else "UNKNOWN"
        self._upsert_status(
            db,
            influx,
            customer_id=device.customer_id,
            device_id=device.device_id,
            location_id=device.location_id,
            output_state=state,
            reason=payload.detail[:180],
            decision_state=payload.decisionState,
            decision_reason=payload.decisionReason[:180],
            measurements=payload.model_dump(),
            status_type="RELAY_HEARTBEAT",
        )
        return {"ok": True, "receivedAt": datetime.now(timezone.utc).isoformat()}

    def get_relay_status(
        self,
        db: Session,
        *,
        target_customer_id: str | None = None,
    ) -> list[dict[str, Any]]:
        query = db.query(Customer).filter(Customer.active.is_(True))
        if target_customer_id:
            query = query.filter(Customer.customer_id == target_customer_id)
        customers = query.order_by(Customer.customer_id.asc()).all()
        now = datetime.now(timezone.utc)
        rows = []

        for c in customers:
            device = (
                db.query(Device)
                .filter(Device.customer_id == c.customer_id, Device.active.is_(True))
                .first()
            )
            meter_id = device.device_id if device else ""
            cfg = self.serialize_config(db, c.customer_id)
            cmd = (
                db.query(RelayCommand)
                .filter(RelayCommand.customer_id == c.customer_id)
                .order_by(RelayCommand.created_at.desc())
                .first()
            )
            st = (
                db.query(RelayStatus).filter(RelayStatus.device_id == meter_id).first()
                if meter_id
                else None
            )
            reported = _aware(st.last_reported_at) if st else None
            age_sec = max(0, int((now - reported).total_seconds())) if reported else None
            fresh = age_sec is not None and age_sec <= self.settings.relay_heartbeat_stale_seconds

            output_state = st.output_state if (st and fresh) else ("STALE" if st else "UNKNOWN")
            decision_state = st.decision_state if (st and fresh) else ("STALE" if st else "UNKNOWN")
            decision_reason = (
                (st.decision_reason or "Belum ada evaluasi PZEM")
                if (st and fresh)
                else (
                    "Heartbeat ESP32 kedaluwarsa; keputusan terbaru tidak diketahui"
                    if st
                    else "Belum ada evaluasi PZEM"
                )
            )
            updated_at = ""
            if cmd:
                ts = _aware(cmd.ack_at or cmd.created_at)
                updated_at = ts.isoformat() if ts else ""

            rows.append(
                {
                    "customerId": c.customer_id,
                    "meterId": meter_id,
                    "deviceId": meter_id,
                    "mode": cfg["mode"],
                    "enabled": cfg["enabled"],
                    "relayConfig": cfg,
                    "desiredState": cmd.desired_state if cmd else "OFF",
                    "commandStatus": cmd.status if cmd else "NO_COMMAND",
                    "outputState": output_state,
                    "reason": st.reason if st else "Belum ada laporan perangkat",
                    "decisionState": decision_state,
                    "decisionReason": decision_reason,
                    "voltageV": st.voltage_v if (st and fresh) else None,
                    "currentA": st.current_a if (st and fresh) else None,
                    "powerW": st.power_w if (st and fresh) else None,
                    "energyKwh": st.energy_kwh if (st and fresh) else None,
                    "frequencyHz": st.frequency_hz if (st and fresh) else None,
                    "powerFactor": st.power_factor if (st and fresh) else None,
                    "temperatureC": st.temperature_c if (st and fresh) else None,
                    "humidityPct": st.humidity_pct if (st and fresh) else None,
                    "reportedAt": reported.isoformat() if reported else "",
                    "statusAgeSeconds": age_sec,
                    "updatedAt": updated_at,
                }
            )
        return rows

    def get_relay_history(
        self,
        db: Session,
        *,
        target_customer_id: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        ev_q = db.query(RelayEvent)
        cmd_q = db.query(RelayCommand)
        if target_customer_id:
            ev_q = ev_q.filter(RelayEvent.customer_id == target_customer_id)
            cmd_q = cmd_q.filter(RelayCommand.customer_id == target_customer_id)

        events = [
            {
                "timestamp": _aware(e.timestamp).isoformat(),
                "customerId": e.customer_id,
                "meterId": e.device_id,
                "deviceId": e.device_id,
                "type": e.event or "EVENT",
                "state": e.state or "",
                "reason": e.reason or "",
                "source": e.source or "",
                "detail": e.detail or "",
                "commandId": "",
            }
            for e in ev_q.order_by(RelayEvent.timestamp.desc()).limit(limit).all()
        ]
        commands = [
            {
                "timestamp": _aware(c.created_at).isoformat(),
                "customerId": c.customer_id,
                "meterId": c.device_id,
                "deviceId": c.device_id,
                "type": f"COMMAND_{(c.status or 'UNKNOWN').upper()}",
                "state": c.actual_state or c.desired_state or "",
                "reason": c.reason or "",
                "source": c.created_by or "",
                "detail": c.detail or "",
                "commandId": c.command_id,
                "mode": c.mode,
                "desiredState": c.desired_state,
                "status": c.status,
                "ackAt": _aware(c.ack_at).isoformat() if c.ack_at else "",
            }
            for c in cmd_q.order_by(RelayCommand.created_at.desc()).limit(limit).all()
        ]

        combined = events + commands
        combined.sort(key=lambda r: r["timestamp"], reverse=True)
        return combined[:limit]
