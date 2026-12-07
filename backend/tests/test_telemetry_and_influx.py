from datetime import datetime, timezone
from types import SimpleNamespace

from app.core.config import Settings
from app.db.influx import InfluxService
from tests.conftest import login_token


def test_telemetry_ingestion_and_read_roundtrip(test_env):
    client = test_env["client"]
    influx = test_env["influx"]

    # Unauthorized device rejected
    unauth = client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 220.0,
            "currentA": 1.5,
            "powerW": 300.0,
            "energyKwh": 10.5,
            "frequencyHz": 50.0,
            "powerFactor": 0.91,
        },
        headers={"X-Device-Key": "wrong-key"},
    )
    assert unauth.status_code == 401

    # Invalid sensor range rejected (voltage > 300)
    bad_val = client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 450.0,
            "currentA": 1.5,
            "powerW": 300.0,
            "energyKwh": 10.5,
            "frequencyHz": 50.0,
            "powerFactor": 0.91,
        },
        headers={"X-Device-Key": "test-device-key-123456"},
    )
    assert bad_val.status_code == 422

    # Valid telemetry with DHT11
    ok1 = client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 221.345,
            "currentA": 1.25,
            "powerW": 250.0,
            "energyKwh": 15.25,
            "frequencyHz": 50.01,
            "powerFactor": 0.92,
            "temperatureC": 28.5,
            "humidityPct": 60.0,
            "source": "ESP32-TEST",
        },
        headers={"X-Device-Key": "test-device-key-123456"},
    )
    assert ok1.status_code == 201
    assert ok1.json()["environmentSaved"] is True
    assert len(influx.electrical) == 1
    assert len(influx.environment) == 1
    assert influx.electrical[0]["voltageV"] == 221.345  # full precision preserved

    # Counter drop detection when new energyKwh < previous
    ok2 = client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 220.0,
            "currentA": 1.0,
            "powerW": 200.0,
            "energyKwh": 1.0,
            "frequencyHz": 50.0,
            "powerFactor": 0.9,
            "temperatureC": 99.0,  # invalid DHT11 must NOT block electrical write
            "humidityPct": 50.0,
        },
        headers={"X-Device-Key": "test-device-key-123456"},
    )
    assert ok2.status_code == 201
    assert ok2.json()["environmentSaved"] is False
    assert ok2.json()["counterDropDetected"] is True

    cust_tok = login_token(client, "PLG-001", "123456")
    headers = {"Authorization": f"Bearer {cust_tok}"}

    latest = client.get("/api/v1/telemetry/latest", headers=headers)
    assert latest.status_code == 200
    assert len(latest.json()["rows"]) == 1
    assert latest.json()["rows"][0]["online"] is True

    hist = client.get("/api/v1/telemetry/history?limit=10", headers=headers)
    assert hist.status_code == 200
    assert hist.json()["count"] == 2

    incidents = client.get("/api/v1/devices/ESP32-001/incidents", headers=headers)
    assert incidents.status_code == 200
    assert any(i["eventType"] == "ENERGY_COUNTER_DROP" for i in incidents.json()["rows"])

    # LCD snapshot endpoint for ESP32
    lcd = client.post(
        "/api/v1/telemetry/lcd-dashboard",
        json={"customerId": "PLG-001", "deviceId": "ESP32-001"},
        headers={"X-Device-Key": "test-device-key-123456"},
    )
    assert lcd.status_code == 200
    assert lcd.json()["online"] is True
    assert lcd.json()["temperature"]["temperatureC"] == 28.5


def test_influx_service_without_token_is_safe():
    svc = InfluxService(Settings(influxdb_token=""))
    assert svc.ping() is False
    assert svc.query_electrical() == []


def test_influx_service_write_and_query_mapping():
    written: list[tuple[str, str, object]] = []

    class _FakeWriteApi:
        def write(self, bucket: str, org: str, record: object) -> None:
            written.append((bucket, org, record))

    class _FakeQueryApi:
        def query(self, flux: str, org: str):
            ts = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
            if "kwhku_electrical" in flux:
                rec = SimpleNamespace(
                    values={
                        "_time": ts,
                        "customer_id": "PLG-001",
                        "device_id": "ESP32-001",
                        "location_id": "loc-1",
                        "source": "ESP32",
                        "voltage_v": 220.5,
                        "current_a": 1.2,
                        "power_w": 240.0,
                        "energy_kwh": 50.25,
                        "frequency_hz": 50.0,
                        "power_factor": 0.91,
                    }
                )
                return [SimpleNamespace(records=[rec])]
            return []

    class _FakeClient:
        def ping(self) -> bool:
            return True

        def write_api(self, write_options=None):
            return _FakeWriteApi()

        def query_api(self):
            return _FakeQueryApi()

    svc = InfluxService(Settings(influxdb_token=""))
    svc._client = _FakeClient()  # inject fake client for Flux/Point mapping check
    assert svc.ping() is True

    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    svc.write_electrical(
        customer_id="PLG-001",
        device_id="ESP32-001",
        location_id="loc-1",
        source="ESP32",
        timestamp=now,
        voltage_v=220.5,
        current_a=1.2,
        power_w=240.0,
        energy_kwh=50.25,
        frequency_hz=50.0,
        power_factor=0.91,
    )
    svc.write_environment(
        customer_id="PLG-001",
        device_id="ESP32-001",
        location_id="loc-1",
        source="ESP32",
        timestamp=now,
        temperature_c=29.0,
        humidity_pct=65.0,
    )
    svc.write_device_status(
        customer_id="PLG-001",
        device_id="ESP32-001",
        location_id="loc-1",
        status_type="TELEMETRY_ONLINE",
        timestamp=now,
        online=True,
        status="ONLINE",
    )
    svc.write_anomaly(
        anomaly_id="anom-1",
        customer_id="PLG-001",
        device_id="ESP32-001",
        location_id="loc-1",
        detected_at=now,
        anomaly_type="POWER_SPIKE",
        severity="HIGH",
        score=0.95,
        metric_name="power_w",
        metric_value=1200.0,
        model_version="v1",
        description="spike",
    )
    assert [w[0] for w in written] == [
        "kwhku_electrical",
        "kwhku_environment",
        "kwhku_device_status",
        "kwhku_anomaly",
    ]
    rows = svc.query_electrical(customer_id="PLG-001", limit=10)
    assert len(rows) == 1
    assert rows[0]["energyKwh"] == 50.25
