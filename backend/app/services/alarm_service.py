from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.alarm_relay import AlarmConfig, AlarmState, RelayConfig
from app.models.customer_device import Customer
from app.schemas.alarm_relay import AlarmConfigPayload
from app.services.telegram_service import TelegramService, escape_html, format_id_number

ALARM_FLAG_ATTRS = [
    ("alarmVoltageMinEnabled", "alarm_voltage_min_enabled"),
    ("alarmVoltageMaxEnabled", "alarm_voltage_max_enabled"),
    ("alarmCurrentMaxEnabled", "alarm_current_max_enabled"),
    ("alarmPowerMaxEnabled", "alarm_power_max_enabled"),
    ("alarmFrequencyMinEnabled", "alarm_frequency_min_enabled"),
    ("alarmFrequencyMaxEnabled", "alarm_frequency_max_enabled"),
    ("alarmPowerFactorMinEnabled", "alarm_power_factor_min_enabled"),
    ("alarmTemperatureMaxEnabled", "alarm_temperature_max_enabled"),
    ("alarmHumidityMinEnabled", "alarm_humidity_min_enabled"),
    ("alarmHumidityMaxEnabled", "alarm_humidity_max_enabled"),
]


class AlarmService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def get_or_create_config(self, db: Session, customer_id: str) -> AlarmConfig:
        cfg = db.query(AlarmConfig).filter(AlarmConfig.customer_id == customer_id).first()
        if cfg is None:
            cfg = AlarmConfig(customer_id=customer_id, updated_by="SYSTEM_DEFAULT")
            db.add(cfg)
            db.commit()
            db.refresh(cfg)
        return cfg

    def serialize_config(self, cfg: AlarmConfig) -> dict[str, Any]:
        return {
            "alarmEnabled": cfg.alarm_enabled,
            "alarmDeviceOfflineEnabled": cfg.alarm_device_offline_enabled,
            "buzzerEnabled": cfg.buzzer_enabled,
            "alarmVoltageMinEnabled": cfg.alarm_voltage_min_enabled,
            "alarmVoltageMaxEnabled": cfg.alarm_voltage_max_enabled,
            "alarmCurrentMaxEnabled": cfg.alarm_current_max_enabled,
            "alarmPowerMaxEnabled": cfg.alarm_power_max_enabled,
            "alarmFrequencyMinEnabled": cfg.alarm_frequency_min_enabled,
            "alarmFrequencyMaxEnabled": cfg.alarm_frequency_max_enabled,
            "alarmPowerFactorMinEnabled": cfg.alarm_power_factor_min_enabled,
            "alarmTemperatureMaxEnabled": cfg.alarm_temperature_max_enabled,
            "alarmHumidityMinEnabled": cfg.alarm_humidity_min_enabled,
            "alarmHumidityMaxEnabled": cfg.alarm_humidity_max_enabled,
            "maxTemperatureC": cfg.max_temperature_c,
            "maxCurrentA": cfg.max_current_a,
            "minVoltageV": cfg.min_voltage_v,
            "maxVoltageV": cfg.max_voltage_v,
            "maxPowerW": cfg.max_power_w,
            "minFrequencyHz": cfg.min_frequency_hz,
            "maxFrequencyHz": cfg.max_frequency_hz,
            "minPowerFactor": cfg.min_power_factor,
            "minHumidityPct": cfg.min_humidity_pct,
            "maxHumidityPct": cfg.max_humidity_pct,
            "reminderEnabled": cfg.reminder_enabled,
            "reminderIntervalMinutes": cfg.reminder_interval_minutes,
            "updatedAt": cfg.updated_at.isoformat() if cfg.updated_at else "",
            "updatedBy": cfg.updated_by,
        }

    def save_config(
        self,
        db: Session,
        customer_id: str,
        payload: AlarmConfigPayload,
        actor: str,
    ) -> dict[str, Any]:
        cfg = self.get_or_create_config(db, customer_id)
        now = datetime.now(timezone.utc)

        cfg.alarm_enabled = payload.alarmEnabled
        cfg.alarm_device_offline_enabled = payload.alarmDeviceOfflineEnabled
        cfg.buzzer_enabled = payload.buzzerEnabled
        for camel, snake in ALARM_FLAG_ATTRS:
            setattr(cfg, snake, getattr(payload, camel))

        cfg.min_voltage_v = payload.minVoltageV
        cfg.max_voltage_v = payload.maxVoltageV
        cfg.max_current_a = payload.maxCurrentA
        cfg.max_power_w = payload.maxPowerW
        cfg.min_frequency_hz = payload.minFrequencyHz
        cfg.max_frequency_hz = payload.maxFrequencyHz
        cfg.min_power_factor = payload.minPowerFactor
        cfg.max_temperature_c = payload.maxTemperatureC
        cfg.min_humidity_pct = payload.minHumidityPct
        cfg.max_humidity_pct = payload.maxHumidityPct
        cfg.reminder_enabled = payload.reminderEnabled
        cfg.reminder_interval_minutes = payload.reminderIntervalMinutes
        cfg.updated_at = now
        cfg.updated_by = actor

        # Bidirectional sync of 10 interlock flags to RelayConfig
        relay_cfg = db.query(RelayConfig).filter(RelayConfig.customer_id == customer_id).first()
        if relay_cfg is None:
            relay_cfg = RelayConfig(customer_id=customer_id, updated_by="SYSTEM_DEFAULT")
            db.add(relay_cfg)
        for camel, snake in ALARM_FLAG_ATTRS:
            setattr(relay_cfg, snake, getattr(payload, camel))

        db.commit()
        db.refresh(cfg)
        return self.serialize_config(cfg)

    def evaluate_reading(
        self,
        db: Session,
        reading: dict[str, Any],
        telegram: TelegramService | None = None,
    ) -> dict[str, Any]:
        customer_id = str(reading.get("customerId") or "")
        if not customer_id:
            return {"ok": False, "message": "Data alarm tidak lengkap."}

        cfg = self.get_or_create_config(db, customer_id)
        if not cfg.alarm_enabled:
            return {"ok": True, "sent": False, "disabled": True, "activeCount": 0, "recoveredCount": 0}

        state_row = db.query(AlarmState).filter(AlarmState.customer_id == customer_id).first()
        if state_row is None:
            state_row = AlarmState(customer_id=customer_id, active_alerts={})
            db.add(state_row)

        active: dict[str, dict[str, Any]] = dict(state_row.active_alerts or {})
        now = datetime.now(timezone.utc)

        checks = [
            (
                "voltage_low",
                "Tegangan rendah",
                reading.get("voltageV"),
                "V",
                f"≥ {format_id_number(cfg.min_voltage_v, 2)} V",
                lambda v: v < cfg.min_voltage_v,
                lambda v: v >= cfg.min_voltage_v + 2.0,
                cfg.alarm_voltage_min_enabled,
            ),
            (
                "voltage_high",
                "Tegangan tinggi",
                reading.get("voltageV"),
                "V",
                f"≤ {format_id_number(cfg.max_voltage_v, 2)} V",
                lambda v: v > cfg.max_voltage_v,
                lambda v: v <= cfg.max_voltage_v - 2.0,
                cfg.alarm_voltage_max_enabled,
            ),
            (
                "current_high",
                "Arus tinggi",
                reading.get("currentA"),
                "A",
                f"≤ {format_id_number(cfg.max_current_a, 2)} A",
                lambda v: v > cfg.max_current_a,
                lambda v: v <= cfg.max_current_a * 0.95,
                cfg.alarm_current_max_enabled,
            ),
            (
                "power_high",
                "Daya tinggi",
                reading.get("powerW"),
                "W",
                f"≤ {format_id_number(cfg.max_power_w, 2)} W",
                lambda v: v > cfg.max_power_w,
                lambda v: v <= cfg.max_power_w * 0.95,
                cfg.alarm_power_max_enabled,
            ),
            (
                "frequency_low",
                "Frekuensi rendah",
                reading.get("frequencyHz"),
                "Hz",
                f"≥ {format_id_number(cfg.min_frequency_hz, 2)} Hz",
                lambda v: v < cfg.min_frequency_hz,
                lambda v: v >= cfg.min_frequency_hz + 0.1,
                cfg.alarm_frequency_min_enabled,
            ),
            (
                "frequency_high",
                "Frekuensi tinggi",
                reading.get("frequencyHz"),
                "Hz",
                f"≤ {format_id_number(cfg.max_frequency_hz, 2)} Hz",
                lambda v: v > cfg.max_frequency_hz,
                lambda v: v <= cfg.max_frequency_hz - 0.1,
                cfg.alarm_frequency_max_enabled,
            ),
            (
                "pf_low",
                "Power factor rendah",
                reading.get("powerFactor"),
                "",
                f"≥ {format_id_number(cfg.min_power_factor, 2)}",
                lambda v: v < cfg.min_power_factor,
                lambda v: v >= cfg.min_power_factor + 0.03,
                cfg.alarm_power_factor_min_enabled,
            ),
            (
                "temperature_high",
                "Suhu tinggi",
                reading.get("temperatureC"),
                "°C",
                f"≤ {format_id_number(cfg.max_temperature_c, 2)} °C",
                lambda v: v > cfg.max_temperature_c,
                lambda v: v <= cfg.max_temperature_c - 1.0,
                cfg.alarm_temperature_max_enabled,
            ),
            (
                "humidity_low",
                "Kelembapan rendah",
                reading.get("humidityPct"),
                "%",
                f"≥ {format_id_number(cfg.min_humidity_pct, 2)} %",
                lambda v: v < cfg.min_humidity_pct,
                lambda v: v >= cfg.min_humidity_pct + 2.0,
                cfg.alarm_humidity_min_enabled,
            ),
            (
                "humidity_high",
                "Kelembapan tinggi",
                reading.get("humidityPct"),
                "%",
                f"≤ {format_id_number(cfg.max_humidity_pct, 2)} %",
                lambda v: v > cfg.max_humidity_pct,
                lambda v: v <= cfg.max_humidity_pct - 2.0,
                cfg.alarm_humidity_max_enabled,
            ),
        ]

        newly_abnormal: list[str] = []
        recovered: list[dict[str, Any]] = []

        for key, label, raw_val, unit, limit_txt, is_bad_fn, is_rec_fn, enabled in checks:
            if not enabled:
                active.pop(key, None)
                continue
            if raw_val is None or raw_val == "":
                continue
            try:
                value = float(raw_val)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(value):
                continue

            was_active = key in active
            if is_bad_fn(value):
                active[key] = {"label": label, "value": value, "unit": unit, "limit": limit_txt}
                if not was_active:
                    newly_abnormal.append(key)
            elif was_active and is_rec_fn(value):
                recovered.append({"label": label, "value": value, "unit": unit})
                active.pop(key, None)
            elif was_active:
                active[key]["value"] = value

        customer = db.query(Customer).filter(Customer.customer_id == customer_id).first()
        cust_name = customer.name if customer else customer_id
        device_id = str(reading.get("deviceId") or "-")
        time_str = now.astimezone(self.settings.tz).strftime("%d/%m/%Y %H:%M:%S")

        active_lines = [
            f"• <b>{escape_html(a['label'])}</b>: {format_id_number(a['value'], 2)} {escape_html(a['unit'])} "
            f"<i>(batas {escape_html(a['limit'])})</i>"
            for a in active.values()
        ]
        header = (
            "<b>kWh-Ku | MONITORING ALARM</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>Pelanggan:</b> {escape_html(cust_name)}\n"
            f"🆔 <b>ID:</b> {escape_html(customer_id)}\n"
            f"📟 <b>Perangkat:</b> {escape_html(device_id)}"
        )

        message = ""
        reminder_interval_sec = max(5, cfg.reminder_interval_minutes) * 60
        last_rem = state_row.last_reminder_at
        if last_rem and last_rem.tzinfo is None:
            last_rem = last_rem.replace(tzinfo=timezone.utc)

        if newly_abnormal:
            message = (
                f"🚨 <b>PERINGATAN SISTEM</b>\n{header}\n\n"
                f"<b>⚠️ PARAMETER ABNORMAL ({len(active_lines)})</b>\n"
                + "\n".join(active_lines)
                + f"\n\n🕒 <b>Waktu:</b> {time_str}\n━━━━━━━━━━━━━━━━━━\n"
                "<i>Segera periksa kondisi instalasi dan perangkat.</i>"
            )
            state_row.last_reminder_at = now
        elif recovered:
            rec_lines = "\n".join(
                f"• {escape_html(a['label'])}: {format_id_number(a['value'], 2)} {escape_html(a['unit'])}"
                for a in recovered
            )
            tail = (
                f"\n\n<b>MASIH ABNORMAL ({len(active_lines)})</b>\n" + "\n".join(active_lines)
                if active_lines
                else "\n\n🎉 <b>Semua parameter kembali normal.</b>"
            )
            message = (
                f"✅ <b>PEMBARUAN KONDISI SISTEM</b>\n{header}\n\n"
                f"<b>PARAMETER PULIH ({len(recovered)})</b>\n{rec_lines}{tail}\n\n"
                f"🕒 <b>Waktu:</b> {time_str}"
            )
            if not active_lines:
                state_row.last_reminder_at = None
        elif (
            active_lines
            and cfg.reminder_enabled
            and (last_rem is None or (now - last_rem).total_seconds() >= reminder_interval_sec)
        ):
            message = (
                f"⏰ <b>PENGINGAT KONDISI SISTEM</b>\n{header}\n\n"
                f"<b>MASIH ABNORMAL ({len(active_lines)})</b>\n"
                + "\n".join(active_lines)
                + f"\n\n🕒 <b>Waktu:</b> {time_str}\n"
                f"🔁 <i>Interval pengingat: {cfg.reminder_interval_minutes} menit</i>"
            )
            state_row.last_reminder_at = now

        sent_ok = False
        if message and telegram is not None:
            res = telegram.send_message(db, message, parse_mode="HTML", customer_id=customer_id)
            sent_ok = bool(res.get("ok"))

        state_row.active_alerts = active
        state_row.updated_at = now
        db.commit()

        return {
            "ok": True,
            "sent": sent_ok,
            "activeCount": len(active),
            "recoveredCount": len(recovered),
            "newlyAbnormal": newly_abnormal,
        }
