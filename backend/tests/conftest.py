from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings, get_settings
from app.db.influx import set_influx_service_override
from app.db.postgres import get_db
from app.main import create_app
from scripts.seed import seed_database


class InMemoryInfluxService:
    """In-memory implementation of InfluxBackendProtocol for deterministic API tests."""

    def __init__(self) -> None:
        self.electrical: list[dict[str, Any]] = []
        self.environment: list[dict[str, Any]] = []
        self.device_status: list[dict[str, Any]] = []
        self.anomalies: list[dict[str, Any]] = []

    def ping(self) -> bool:
        return True

    def write_electrical(self, **kwargs: Any) -> None:
        self.electrical.append(
            {
                "timestamp": kwargs["timestamp"],
                "customerId": kwargs["customer_id"],
                "deviceId": kwargs["device_id"],
                "locationId": kwargs.get("location_id"),
                "source": kwargs.get("source", "ESP32"),
                "voltageV": float(kwargs["voltage_v"]),
                "currentA": float(kwargs["current_a"]),
                "powerW": float(kwargs["power_w"]),
                "energyKwh": float(kwargs["energy_kwh"]),
                "frequencyHz": float(kwargs["frequency_hz"]),
                "powerFactor": float(kwargs["power_factor"]),
            }
        )

    def write_environment(self, **kwargs: Any) -> None:
        self.environment.append(
            {
                "timestamp": kwargs["timestamp"],
                "customerId": kwargs["customer_id"],
                "deviceId": kwargs["device_id"],
                "locationId": kwargs.get("location_id"),
                "temperatureC": float(kwargs["temperature_c"]),
                "humidityPct": float(kwargs["humidity_pct"]),
            }
        )

    def write_device_status(self, **kwargs: Any) -> None:
        self.device_status.append(dict(kwargs))

    def write_anomaly(self, **kwargs: Any) -> None:
        self.anomalies.append(
            {
                "detectedAt": kwargs["detected_at"],
                "anomalyId": kwargs["anomaly_id"],
                "customerId": kwargs["customer_id"],
                "deviceId": kwargs["device_id"],
                "locationId": kwargs.get("location_id"),
                "anomalyType": kwargs["anomaly_type"],
                "severity": kwargs["severity"],
                "modelVersion": kwargs["model_version"],
                "score": float(kwargs["score"]),
                "metricName": kwargs.get("metric_name"),
                "metricValue": kwargs.get("metric_value"),
                "description": kwargs.get("description"),
            }
        )

    @staticmethod
    def _norm_dt(dt: datetime) -> datetime:
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def query_electrical(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 300,
    ) -> list[dict[str, Any]]:
        rows = self.electrical
        if customer_id:
            rows = [r for r in rows if r["customerId"] == customer_id]
        if device_id:
            rows = [r for r in rows if r["deviceId"] == device_id]
        if start:
            s = self._norm_dt(start)
            rows = [r for r in rows if self._norm_dt(r["timestamp"]) >= s]
        if end:
            e = self._norm_dt(end)
            rows = [r for r in rows if self._norm_dt(r["timestamp"]) <= e]
        return sorted(rows, key=lambda r: self._norm_dt(r["timestamp"]), reverse=True)[:limit]

    def query_latest_electrical(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.query_electrical(customer_id=customer_id, device_id=device_id, limit=10000)
        latest: dict[str, dict[str, Any]] = {}
        for r in rows:
            if r["deviceId"] not in latest:
                latest[r["deviceId"]] = r
        return list(latest.values())

    def query_environment(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        rows = self.environment
        if customer_id:
            rows = [r for r in rows if r["customerId"] == customer_id]
        if device_id:
            rows = [r for r in rows if r["deviceId"] == device_id]
        if start:
            s = self._norm_dt(start)
            rows = [r for r in rows if self._norm_dt(r["timestamp"]) >= s]
        if end:
            e = self._norm_dt(end)
            rows = [r for r in rows if self._norm_dt(r["timestamp"]) <= e]
        return sorted(rows, key=lambda r: self._norm_dt(r["timestamp"]), reverse=True)[:limit]

    def query_latest_environment(
        self,
        *,
        customer_id: str | None = None,
        device_id: str | None = None,
    ) -> list[dict[str, Any]]:
        rows = self.query_environment(customer_id=customer_id, device_id=device_id, limit=10000)
        latest: dict[str, dict[str, Any]] = {}
        for r in rows:
            if r["deviceId"] not in latest:
                latest[r["deviceId"]] = r
        return list(latest.values())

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
        rows = self.anomalies
        if customer_id:
            rows = [r for r in rows if r["customerId"] == customer_id]
        if device_id:
            rows = [r for r in rows if r["deviceId"] == device_id]
        if severity:
            rows = [r for r in rows if r["severity"] == severity]
        return sorted(rows, key=lambda r: self._norm_dt(r["detectedAt"]), reverse=True)[:limit]


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_kwhku.db"
    db_url = f"sqlite:///{db_file}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET_KEY", "test-jwt-secret-key-for-pytest-only-123456")
    monkeypatch.setenv("DEVICE_GLOBAL_API_KEY", "test-device-key-123456")
    monkeypatch.setenv("ANALYTICS_API_KEY", "test-analytics-key-123456")
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "test-tg-webhook-secret-123")
    monkeypatch.setenv("ENABLE_BACKGROUND_SCHEDULER", "false")
    monkeypatch.setenv("SEED_ADMIN_PIN", "admin123")
    get_settings.cache_clear()

    # Run real Alembic migrations against the test database
    alembic_cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    engine = create_engine(db_url, connect_args={"check_same_thread": False})
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    with TestingSessionLocal() as s:
        seed_database(s)

    fake_influx = InMemoryInfluxService()
    set_influx_service_override(fake_influx)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app = create_app()
    app.dependency_overrides[get_db] = _override_get_db

    with TestClient(app) as client:
        yield {
            "client": client,
            "influx": fake_influx,
            "session_factory": TestingSessionLocal,
            "settings": get_settings(),
        }

    set_influx_service_override(None)
    get_settings.cache_clear()


def login_token(client: TestClient, username: str, pin: str) -> str:
    resp = client.post("/api/v1/auth/login", json={"username": username, "pin": pin})
    assert resp.status_code == 200, resp.text
    return resp.json()["accessToken"]
