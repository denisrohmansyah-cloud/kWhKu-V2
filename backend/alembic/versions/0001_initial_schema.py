"""Initial PostgreSQL schema for kWh-Ku V2.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

json_type = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "roles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("name"),
    )
    op.create_table(
        "permissions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("code"),
    )
    op.create_table(
        "role_permissions",
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("permission_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["permission_id"], ["permissions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("role_id", "permission_id"),
    )
    op.create_table(
        "locations",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_locations_code", "locations", ["code"], unique=True)

    op.create_table(
        "customers",
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("location_id", sa.String(length=36), nullable=True),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("tariff_rp_per_kwh", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("power_va", sa.Integer(), nullable=False),
        sa.Column("token_balance_rp", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("monthly_target_rp", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("customer_id"),
    )
    op.create_index("ix_customers_location_id", "customers", ["location_id"])

    op.create_table(
        "users",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("pin_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("failed_login_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.ForeignKeyConstraint(["role_id"], ["roles.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_users_username", "users", ["username"], unique=True)
    op.create_index("ix_users_customer_id", "users", ["customer_id"])

    op.create_table(
        "devices",
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("location_id", sa.String(length=36), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=True),
        sa.Column("hardware_type", sa.String(length=64), nullable=False),
        sa.Column("firmware_version", sa.String(length=32), nullable=True),
        sa.Column("api_key_hash", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status_change_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("device_id"),
    )
    op.create_index("ix_devices_customer_id", "devices", ["customer_id"])
    op.create_index("ix_devices_location_id", "devices", ["location_id"])

    op.create_table(
        "billing_reset_periods",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("reset_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("baseline_energy_kwh", sa.Float(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_billing_reset_periods_customer_id", "billing_reset_periods", ["customer_id"])
    op.create_index("ix_billing_reset_periods_reset_at", "billing_reset_periods", ["reset_at"])

    op.create_table(
        "power_requests",
        sa.Column("request_id", sa.String(length=32), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("current_power_va", sa.Integer(), nullable=False),
        sa.Column("requested_power_va", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("approved_tariff_rp_per_kwh", sa.Numeric(precision=12, scale=4), nullable=True),
        sa.Column("reviewed_by", sa.String(length=64), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("request_id"),
    )
    op.create_index("ix_power_requests_customer_id", "power_requests", ["customer_id"])
    op.create_index("ix_power_requests_status", "power_requests", ["status"])

    op.create_table(
        "token_ledger",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("amount_rp", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("balance_after_rp", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("token_code", sa.String(length=32), nullable=False),
        sa.Column("note", sa.String(length=255), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_token_ledger_customer_id", "token_ledger", ["customer_id"])

    op.create_table(
        "alarm_configs",
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("alarm_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_device_offline_enabled", sa.Boolean(), nullable=False),
        sa.Column("buzzer_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_voltage_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_voltage_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_current_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_power_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_frequency_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_frequency_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_power_factor_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_temperature_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_humidity_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_humidity_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("min_voltage_v", sa.Float(), nullable=False),
        sa.Column("max_voltage_v", sa.Float(), nullable=False),
        sa.Column("max_current_a", sa.Float(), nullable=False),
        sa.Column("max_power_w", sa.Float(), nullable=False),
        sa.Column("min_frequency_hz", sa.Float(), nullable=False),
        sa.Column("max_frequency_hz", sa.Float(), nullable=False),
        sa.Column("min_power_factor", sa.Float(), nullable=False),
        sa.Column("max_temperature_c", sa.Float(), nullable=False),
        sa.Column("min_humidity_pct", sa.Float(), nullable=False),
        sa.Column("max_humidity_pct", sa.Float(), nullable=False),
        sa.Column("reminder_enabled", sa.Boolean(), nullable=False),
        sa.Column("reminder_interval_minutes", sa.Integer(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("customer_id"),
    )

    op.create_table(
        "alarm_states",
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("active_alerts", json_type, nullable=False),
        sa.Column("last_reminder_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("customer_id"),
    )

    op.create_table(
        "relay_configs",
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("auto_recover", sa.Boolean(), nullable=False),
        sa.Column("recover_stable_seconds", sa.Integer(), nullable=False),
        sa.Column("alarm_voltage_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_voltage_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_current_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_power_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_frequency_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_frequency_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_power_factor_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_temperature_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_humidity_min_enabled", sa.Boolean(), nullable=False),
        sa.Column("alarm_humidity_max_enabled", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("customer_id"),
    )

    op.create_table(
        "relay_commands",
        sa.Column("command_id", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("mode", sa.String(length=16), nullable=False),
        sa.Column("desired_state", sa.String(length=8), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("actual_state", sa.String(length=16), nullable=True),
        sa.Column("detail", sa.String(length=255), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ack_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.ForeignKeyConstraint(["device_id"], ["devices.device_id"]),
        sa.PrimaryKeyConstraint("command_id"),
    )
    op.create_index("ix_relay_commands_customer_id", "relay_commands", ["customer_id"])
    op.create_index("ix_relay_commands_device_id", "relay_commands", ["device_id"])
    op.create_index("ix_relay_commands_status", "relay_commands", ["status"])
    op.create_index("ix_relay_commands_created_at", "relay_commands", ["created_at"])

    op.create_table(
        "relay_statuses",
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("output_state", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("decision_state", sa.String(length=16), nullable=False),
        sa.Column("decision_reason", sa.String(length=255), nullable=True),
        sa.Column("voltage_v", sa.Float(), nullable=True),
        sa.Column("current_a", sa.Float(), nullable=True),
        sa.Column("power_w", sa.Float(), nullable=True),
        sa.Column("energy_kwh", sa.Float(), nullable=True),
        sa.Column("frequency_hz", sa.Float(), nullable=True),
        sa.Column("power_factor", sa.Float(), nullable=True),
        sa.Column("temperature_c", sa.Float(), nullable=True),
        sa.Column("humidity_pct", sa.Float(), nullable=True),
        sa.Column("last_reported_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.ForeignKeyConstraint(["device_id"], ["devices.device_id"]),
        sa.PrimaryKeyConstraint("device_id"),
    )
    op.create_index("ix_relay_statuses_customer_id", "relay_statuses", ["customer_id"])

    op.create_table(
        "relay_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("event", sa.String(length=48), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=True),
        sa.Column("reason", sa.String(length=255), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("detail", sa.String(length=255), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_relay_events_timestamp", "relay_events", ["timestamp"])
    op.create_index("ix_relay_events_customer_id", "relay_events", ["customer_id"])
    op.create_index("ix_relay_events_device_id", "relay_events", ["device_id"])

    op.create_table(
        "connection_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("last_received_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("details", sa.String(length=255), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_connection_logs_timestamp", "connection_logs", ["timestamp"])
    op.create_index("ix_connection_logs_customer_id", "connection_logs", ["customer_id"])
    op.create_index("ix_connection_logs_device_id", "connection_logs", ["device_id"])

    op.create_table(
        "incident_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("event_type", sa.String(length=48), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_incident_logs_timestamp", "incident_logs", ["timestamp"])
    op.create_index("ix_incident_logs_customer_id", "incident_logs", ["customer_id"])
    op.create_index("ix_incident_logs_device_id", "incident_logs", ["device_id"])

    op.create_table(
        "telegram_links",
        sa.Column("chat_id", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("telegram_username", sa.String(length=64), nullable=False),
        sa.Column("linked_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("chat_id"),
        sa.UniqueConstraint("customer_id"),
    )
    op.create_index("ix_telegram_links_customer_id", "telegram_links", ["customer_id"])

    op.create_table(
        "telegram_link_codes",
        sa.Column("code", sa.String(length=12), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.PrimaryKeyConstraint("code"),
    )
    op.create_index("ix_telegram_link_codes_customer_id", "telegram_link_codes", ["customer_id"])

    op.create_table(
        "telegram_webhook_updates",
        sa.Column("update_id", sa.BigInteger(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("update_id"),
    )

    op.create_table(
        "anomaly_records",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("device_id", sa.String(length=64), nullable=False),
        sa.Column("customer_id", sa.String(length=32), nullable=False),
        sa.Column("location_id", sa.String(length=36), nullable=True),
        sa.Column("detected_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("anomaly_type", sa.String(length=64), nullable=False),
        sa.Column("severity", sa.String(length=16), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("metric_name", sa.String(length=64), nullable=True),
        sa.Column("metric_value", sa.Float(), nullable=True),
        sa.Column("expected_range", sa.String(length=64), nullable=True),
        sa.Column("model_version", sa.String(length=32), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("acknowledged", sa.Boolean(), nullable=False),
        sa.Column("acknowledged_by", sa.String(length=64), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"]),
        sa.ForeignKeyConstraint(["device_id"], ["devices.device_id"]),
        sa.ForeignKeyConstraint(["location_id"], ["locations.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_anomaly_records_device_id", "anomaly_records", ["device_id"])
    op.create_index("ix_anomaly_records_customer_id", "anomaly_records", ["customer_id"])
    op.create_index("ix_anomaly_records_detected_at", "anomaly_records", ["detected_at"])
    op.create_index("ix_anomaly_records_severity", "anomaly_records", ["severity"])
    op.create_index("ix_anomaly_records_acknowledged", "anomaly_records", ["acknowledged"])

    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("value", json_type, nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
    op.drop_table("anomaly_records")
    op.drop_table("telegram_webhook_updates")
    op.drop_table("telegram_link_codes")
    op.drop_table("telegram_links")
    op.drop_table("incident_logs")
    op.drop_table("connection_logs")
    op.drop_table("relay_events")
    op.drop_table("relay_statuses")
    op.drop_table("relay_commands")
    op.drop_table("relay_configs")
    op.drop_table("alarm_states")
    op.drop_table("alarm_configs")
    op.drop_table("token_ledger")
    op.drop_table("power_requests")
    op.drop_table("billing_reset_periods")
    op.drop_table("devices")
    op.drop_table("users")
    op.drop_table("customers")
    op.drop_table("locations")
    op.drop_table("role_permissions")
    op.drop_table("permissions")
    op.drop_table("roles")
