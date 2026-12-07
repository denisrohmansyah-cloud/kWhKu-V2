from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Protocol

from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS

from app.core.config import Settings

logger = logging.getLogger(__name__)


def _escape_flux(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _iso_utc(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class InfluxBackendProtocol(Protocol):
    def ping(self) -> bool: ...

    def write_electrical(
        self,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        source: str,
        timestamp: datetime,
        voltage_v: float,
        current_a: float,
        power_w: float,
        energy_kwh: float,
        frequency_hz: float,
        power_factor: float,
    ) -> None: ...

    def write_environment(
        self,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        source: str,
        timestamp: datetime,
        temperature_c: float,
        humidity_pct: float,
    ) -> None: ...

    def write_device_status(
        self,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        status_type: str,
        timestamp: datetime,
        online: bool,
        status: str,
        output_state: str = "UNKNOWN",
        decision_state: str = "UNKNOWN",
        detail: str = "",
    ) -> None: ...

    def write_anomaly(
        self,
        *,
        anomaly_id: str,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        detected_at: datetime,
        anomaly_type: str,
        severity: str,
        score: float,
        metric_name: str | None,
        metric_value: float | None,
        model_version: str,
        description: str | None,
    ) -> None: ...

    def query_electrical(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 300,
    ) -> list[dict[str, Any]]: ...

    def query_latest_electrical(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def query_environment(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]: ...

    def query_latest_environment(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]: ...

    def query_anomalies(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        severity: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]: ...


class InfluxService:
    """InfluxDB 2 OSS client wrapper for kWh-Ku buckets."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: InfluxDBClient | None = None
        if settings.influxdb_token:
            self._client = InfluxDBClient(
                url=settings.influxdb_url,
                token=settings.influxdb_token,
                org=settings.influxdb_org,
                timeout=10_000,
            )

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def ping(self) -> bool:
        if self._client is None:
            return False
        try:
            return bool(self._client.ping())
        except Exception as exc:
            logger.warning("InfluxDB ping failed: %s", exc)
            return False

    def _write_point(self, bucket: str, point: Point) -> None:
        if self._client is None:
            raise RuntimeError("InfluxDB client is not configured (INFLUXDB_TOKEN missing)")
        write_api = self._client.write_api(write_options=SYNCHRONOUS)
        write_api.write(bucket=bucket, org=self.settings.influxdb_org, record=point)

    def write_electrical(
        self,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        source: str,
        timestamp: datetime,
        voltage_v: float,
        current_a: float,
        power_w: float,
        energy_kwh: float,
        frequency_hz: float,
        power_factor: float,
    ) -> None:
        p = (
            Point("electrical_reading")
            .tag("customer_id", customer_id)
            .tag("device_id", device_id)
            .tag("location_id", location_id or "")
            .tag("source", source)
            .field("voltage_v", float(voltage_v))
            .field("current_a", float(current_a))
            .field("power_w", float(power_w))
            .field("energy_kwh", float(energy_kwh))
            .field("frequency_hz", float(frequency_hz))
            .field("power_factor", float(power_factor))
            .time(timestamp, WritePrecision.NS)
        )
        self._write_point(self.settings.influxdb_bucket_electrical, p)

    def write_environment(
        self,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        source: str,
        timestamp: datetime,
        temperature_c: float,
        humidity_pct: float,
    ) -> None:
        p = (
            Point("environment_reading")
            .tag("customer_id", customer_id)
            .tag("device_id", device_id)
            .tag("location_id", location_id or "")
            .tag("source", source)
            .field("temperature_c", float(temperature_c))
            .field("humidity_pct", float(humidity_pct))
            .time(timestamp, WritePrecision.NS)
        )
        self._write_point(self.settings.influxdb_bucket_environment, p)

    def write_device_status(
        self,
        *,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        status_type: str,
        timestamp: datetime,
        online: bool,
        status: str,
        output_state: str = "UNKNOWN",
        decision_state: str = "UNKNOWN",
        detail: str = "",
    ) -> None:
        p = (
            Point("device_status")
            .tag("customer_id", customer_id)
            .tag("device_id", device_id)
            .tag("location_id", location_id or "")
            .tag("status_type", status_type)
            .field("online", bool(online))
            .field("status", status)
            .field("output_state", output_state)
            .field("decision_state", decision_state)
            .field("detail", detail[:250])
            .time(timestamp, WritePrecision.NS)
        )
        self._write_point(self.settings.influxdb_bucket_device_status, p)

    def write_anomaly(
        self,
        *,
        anomaly_id: str,
        customer_id: str,
        device_id: str,
        location_id: str | None,
        detected_at: datetime,
        anomaly_type: str,
        severity: str,
        score: float,
        metric_name: str | None,
        metric_value: float | None,
        model_version: str,
        description: str | None,
    ) -> None:
        p = (
            Point("anomaly_event")
            .tag("customer_id", customer_id)
            .tag("device_id", device_id)
            .tag("location_id", location_id or "")
            .tag("anomaly_type", anomaly_type)
            .tag("severity", severity)
            .tag("model_version", model_version)
            .field("anomaly_id", anomaly_id)
            .field("score", float(score))
            .field("metric_name", metric_name or "")
            .field("metric_value", float(metric_value) if metric_value is not None else 0.0)
            .field("description", (description or "")[:500])
            .time(detected_at, WritePrecision.NS)
        )
        self._write_point(self.settings.influxdb_bucket_anomaly, p)

    def _run_flux_pivot(self, flux: str) -> list[dict[str, Any]]:
        if self._client is None:
            return []
        tables = self._client.query_api().query(flux, org=self.settings.influxdb_org)
        rows: list[dict[str, Any]] = []
        for table in tables:
            for record in table.records:
                rows.append(dict(record.values))
        return rows

    @staticmethod
    def _range_clause(start: datetime | None, end: datetime | None, default_days: int = 62) -> str:
        s = _iso_utc(start) if start else _iso_utc(datetime.now(timezone.utc) - timedelta(days=default_days))
        if end:
            return f"range(start: {s}, stop: {_iso_utc(end)})"
        return f"range(start: {s})"

    def query_electrical(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        filters = ['r._measurement == "electrical_reading"']
        if customer_id:
            filters.append(f'r.customer_id == "{_escape_flux(customer_id)}"')
        if device_id:
            filters.append(f'r.device_id == "{_escape_flux(device_id)}"')
        flux = (
            f'from(bucket: "{_escape_flux(self.settings.influxdb_bucket_electrical)}")\n'
            f'  |> {self._range_clause(start, end)}\n'
            f'  |> filter(fn: (r) => {" and ".join(filters)})\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> sort(columns: ["_time"], desc: true)\n'
            f'  |> limit(n: {int(limit)})'
        )
        raw = self._run_flux_pivot(flux)
        return [
            {
                "timestamp": r["_time"],
                "customerId": r.get("customer_id", ""),
                "deviceId": r.get("device_id", ""),
                "locationId": r.get("location_id") or None,
                "source": r.get("source", "ESP32"),
                "voltageV": float(r.get("voltage_v", 0.0)),
                "currentA": float(r.get("current_a", 0.0)),
                "powerW": float(r.get("power_w", 0.0)),
                "energyKwh": float(r.get("energy_kwh", 0.0)),
                "frequencyHz": float(r.get("frequency_hz", 0.0)),
                "powerFactor": float(r.get("power_factor", 0.0)),
            }
            for r in raw
        ]

    def query_latest_electrical(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]:
        filters = ['r._measurement == "electrical_reading"']
        if customer_id:
            filters.append(f'r.customer_id == "{_escape_flux(customer_id)}"')
        if device_id:
            filters.append(f'r.device_id == "{_escape_flux(device_id)}"')
        flux = (
            f'from(bucket: "{_escape_flux(self.settings.influxdb_bucket_electrical)}")\n'
            '  |> range(start: -30d)\n'
            f'  |> filter(fn: (r) => {" and ".join(filters)})\n'
            '  |> last()\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'
        )
        raw = self._run_flux_pivot(flux)
        return [
            {
                "timestamp": r["_time"],
                "customerId": r.get("customer_id", ""),
                "deviceId": r.get("device_id", ""),
                "locationId": r.get("location_id") or None,
                "source": r.get("source", "ESP32"),
                "voltageV": float(r.get("voltage_v", 0.0)),
                "currentA": float(r.get("current_a", 0.0)),
                "powerW": float(r.get("power_w", 0.0)),
                "energyKwh": float(r.get("energy_kwh", 0.0)),
                "frequencyHz": float(r.get("frequency_hz", 0.0)),
                "powerFactor": float(r.get("power_factor", 0.0)),
            }
            for r in raw
        ]

    def query_environment(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        filters = ['r._measurement == "environment_reading"']
        if customer_id:
            filters.append(f'r.customer_id == "{_escape_flux(customer_id)}"')
        if device_id:
            filters.append(f'r.device_id == "{_escape_flux(device_id)}"')
        flux = (
            f'from(bucket: "{_escape_flux(self.settings.influxdb_bucket_environment)}")\n'
            f'  |> {self._range_clause(start, end, default_days=30)}\n'
            f'  |> filter(fn: (r) => {" and ".join(filters)})\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> sort(columns: ["_time"], desc: true)\n'
            f'  |> limit(n: {int(limit)})'
        )
        raw = self._run_flux_pivot(flux)
        return [
            {
                "timestamp": r["_time"],
                "customerId": r.get("customer_id", ""),
                "deviceId": r.get("device_id", ""),
                "locationId": r.get("location_id") or None,
                "temperatureC": float(r.get("temperature_c", 0.0)),
                "humidityPct": float(r.get("humidity_pct", 0.0)),
            }
            for r in raw
        ]

    def query_latest_environment(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]:
        filters = ['r._measurement == "environment_reading"']
        if customer_id:
            filters.append(f'r.customer_id == "{_escape_flux(customer_id)}"')
        if device_id:
            filters.append(f'r.device_id == "{_escape_flux(device_id)}"')
        flux = (
            f'from(bucket: "{_escape_flux(self.settings.influxdb_bucket_environment)}")\n'
            '  |> range(start: -30d)\n'
            f'  |> filter(fn: (r) => {" and ".join(filters)})\n'
            '  |> last()\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")'
        )
        raw = self._run_flux_pivot(flux)
        return [
            {
                "timestamp": r["_time"],
                "customerId": r.get("customer_id", ""),
                "deviceId": r.get("device_id", ""),
                "locationId": r.get("location_id") or None,
                "temperatureC": float(r.get("temperature_c", 0.0)),
                "humidityPct": float(r.get("humidity_pct", 0.0)),
            }
            for r in raw
        ]

    def query_anomalies(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        severity: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        filters = ['r._measurement == "anomaly_event"']
        if customer_id:
            filters.append(f'r.customer_id == "{_escape_flux(customer_id)}"')
        if device_id:
            filters.append(f'r.device_id == "{_escape_flux(device_id)}"')
        if severity:
            filters.append(f'r.severity == "{_escape_flux(severity)}"')
        flux = (
            f'from(bucket: "{_escape_flux(self.settings.influxdb_bucket_anomaly)}")\n'
            f'  |> {self._range_clause(start, end, default_days=90)}\n'
            f'  |> filter(fn: (r) => {" and ".join(filters)})\n'
            '  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
            '  |> sort(columns: ["_time"], desc: true)\n'
            f'  |> limit(n: {int(limit)})'
        )
        raw = self._run_flux_pivot(flux)
        return [
            {
                "detectedAt": r["_time"],
                "anomalyId": r.get("anomaly_id", ""),
                "customerId": r.get("customer_id", ""),
                "deviceId": r.get("device_id", ""),
                "locationId": r.get("location_id") or None,
                "anomalyType": r.get("anomaly_type", ""),
                "severity": r.get("severity", ""),
                "modelVersion": r.get("model_version", "v1"),
                "score": float(r.get("score", 0.0)),
                "metricName": r.get("metric_name") or None,
                "metricValue": r.get("metric_value"),
                "description": r.get("description") or None,
            }
            for r in raw
        ]


_influx_singleton: InfluxBackendProtocol | None = None


def get_influx_service(settings: Settings | None = None) -> InfluxBackendProtocol:
    global _influx_singleton
    if _influx_singleton is None:
        from app.core.config import get_settings

        _influx_singleton = InfluxService(settings or get_settings())
    return _influx_singleton


def set_influx_service_override(service: InfluxBackendProtocol | None) -> None:
    global _influx_singleton
    _influx_singleton = service
