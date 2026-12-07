from datetime import datetime, timedelta, timezone

from app.models.customer_device import Device
from app.services.scheduler_service import run_offline_watchdog_once
from tests.conftest import login_token


def test_dashboard_reset_power_requests_settings_and_watchdog(test_env):
    client = test_env["client"]
    admin_tok = login_token(client, "admin", "admin123")
    cust_tok = login_token(client, "PLG-001", "123456")
    admin_h = {"Authorization": f"Bearer {admin_tok}"}
    cust_h = {"Authorization": f"Bearer {cust_tok}"}
    dev_h = {"X-Device-Key": "test-device-key-123456"}

    # Ingest two readings 1 minute apart
    now = datetime.now(timezone.utc)
    client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "timestamp": (now - timedelta(minutes=2)).isoformat(),
            "voltageV": 220.0,
            "currentA": 1.0,
            "powerW": 220.0,
            "energyKwh": 100.0,
            "frequencyHz": 50.0,
            "powerFactor": 0.9,
        },
        headers=dev_h,
    )
    client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "timestamp": (now - timedelta(minutes=1)).isoformat(),
            "voltageV": 220.0,
            "currentA": 1.0,
            "powerW": 220.0,
            "energyKwh": 102.0,
            "frequencyHz": 50.0,
            "powerFactor": 0.9,
        },
        headers=dev_h,
    )

    dash = client.get("/api/v1/customers/dashboard", headers=cust_h)
    assert dash.status_code == 200
    c_row = dash.json()["customers"][0]
    assert abs(c_row["energyMonthKwh"] - 2.0) < 1e-6
    assert abs(c_row["costMonthRp"] - 2.0 * 605.0) < 1e-3

    # Reset billing period
    rst = client.post("/api/v1/customers/PLG-001/reset-period", headers=cust_h)
    assert rst.status_code == 200
    assert rst.json()["baselineEnergyKwh"] == 102.0

    # Power upgrade request & admin approval
    pr = client.post(
        "/api/v1/power-requests",
        json={"requestedPowerVa": 2200, "reason": "Penambahan beban AC baru"},
        headers=cust_h,
    )
    assert pr.status_code == 201
    req_id = pr.json()["requestId"]

    rev = client.post(
        f"/api/v1/power-requests/{req_id}/review",
        json={"decision": "DISETUJUI"},
        headers=admin_h,
    )
    assert rev.status_code == 200

    # Settings CRUD
    put_set = client.put(
        "/api/v1/settings/maintenance_mode",
        json={"value": False, "description": "Maintenance flag"},
        headers=admin_h,
    )
    assert put_set.status_code == 200
    get_set = client.get("/api/v1/settings", headers=cust_h)
    assert any(s["key"] == "maintenance_mode" for s in get_set.json()["rows"])

    # Offline watchdog marks stale device OFFLINE
    SessionLocal = test_env["session_factory"]
    with SessionLocal() as db:
        dev = db.query(Device).filter(Device.device_id == "ESP32-001").first()
        dev.last_seen_at = now - timedelta(minutes=10)
        db.commit()
        marked = run_offline_watchdog_once(db, test_env["settings"])
        assert marked == 1
        db.refresh(dev)
        assert dev.status == "OFFLINE"
