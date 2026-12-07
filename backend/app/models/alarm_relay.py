from datetime import datetime, timezone

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.postgres import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


_JSONVariant = JSON().with_variant(JSONB(), "postgresql")


class AlarmConfig(Base):
    __tablename__ = "alarm_configs"

    customer_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("customers.customer_id"), primary_key=True
    )
    alarm_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_device_offline_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    buzzer_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    alarm_voltage_min_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_voltage_max_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_current_max_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_power_max_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_frequency_min_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_frequency_max_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_power_factor_min_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_temperature_max_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_humidity_min_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    alarm_humidity_max_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    min_voltage_v: Mapped[float] = mapped_column(Float, default=198.0, nullable=False)
    max_voltage_v: Mapped[float] = mapped_column(Float, default=231.0, nullable=False)
    max_current_a: Mapped[float] = mapped_column(Float, default=4.0, nullable=False)
    max_power_w: Mapped[float] = mapped_column(Float, default=800.0, nullable=False)
    min_frequency_hz: Mapped[float] = mapped_column(Float, default=49.5, nullable=False)
    max_frequency_hz: Mapped[float] = mapped_column(Float, default=50.5, nullable=False)
    min_power_factor: Mapped[float] = mapped_column(Float, default=0.85, nullable=False)
    max_temperature_c: Mapped[float] = mapped_column(Float, default=30.0, nullable=False)
    min_humidity_pct: Mapped[float] = mapped_column(Float, default=40.0, nullable=False)
    max_humidity_pct: Mapped[float] = mapped_column(Float, default=70.0, nullable=False)

    reminder_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    reminder_interval_minutes: Mapped[int] = mapped_column(Integer, default=30, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="SYSTEM_DEFAULT", nullable=False)


class AlarmState(Base):
    __tablename__ = "alarm_states"

    customer_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("customers.customer_id"), primary_key=True
    )
    active_alerts: Mapped[dict] = mapped_column(_JSONVariant, default=dict, nullable=False)
    last_reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RelayConfig(Base):
    __tablename__ = "relay_configs"

    customer_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("customers.customer_id"), primary_key=True
    )
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mode: Mapped[str] = mapped_column(String(16), default="MANUAL", nullable=False)
    auto_recover: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    recover_stable_seconds: Mapped[int] = mapped_column(Integer, default=60, nullable=False)

    alarm_voltage_min_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_voltage_max_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_current_max_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_power_max_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_frequency_min_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_frequency_max_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_power_factor_min_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_temperature_max_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_humidity_min_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    alarm_humidity_max_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_by: Mapped[str] = mapped_column(String(64), default="SYSTEM_DEFAULT", nullable=False)


class RelayCommand(Base):
    __tablename__ = "relay_commands"

    command_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    customer_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("customers.customer_id"), nullable=False, index=True
    )
    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id"), nullable=False, index=True
    )
    mode: Mapped[str] = mapped_column(String(16), nullable=False)
    desired_state: Mapped[str] = mapped_column(String(8), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="PENDING", index=True)
    actual_state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    ack_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RelayStatus(Base):
    __tablename__ = "relay_statuses"

    device_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("devices.device_id"), primary_key=True
    )
    customer_id: Mapped[str] = mapped_column(
        String(32), ForeignKey("customers.customer_id"), nullable=False, index=True
    )
    output_state: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    decision_state: Mapped[str] = mapped_column(String(16), nullable=False, default="UNKNOWN")
    decision_reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    voltage_v: Mapped[float | None] = mapped_column(Float, nullable=True)
    current_a: Mapped[float | None] = mapped_column(Float, nullable=True)
    power_w: Mapped[float | None] = mapped_column(Float, nullable=True)
    energy_kwh: Mapped[float | None] = mapped_column(Float, nullable=True)
    frequency_hz: Mapped[float | None] = mapped_column(Float, nullable=True)
    power_factor: Mapped[float | None] = mapped_column(Float, nullable=True)
    temperature_c: Mapped[float | None] = mapped_column(Float, nullable=True)
    humidity_pct: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class RelayEvent(Base):
    __tablename__ = "relay_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event: Mapped[str] = mapped_column(String(48), nullable=False)
    state: Mapped[str | None] = mapped_column(String(16), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str | None] = mapped_column(String(255), nullable=True)


class ConnectionLog(Base):
    __tablename__ = "connection_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    last_received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    details: Mapped[str] = mapped_column(String(255), default="", nullable=False)


class IncidentLog(Base):
    __tablename__ = "incident_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False, index=True)
    customer_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    device_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    event_type: Mapped[str] = mapped_column(String(48), nullable=False)
    severity: Mapped[str] = mapped_column(String(16), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
