from datetime import datetime, timedelta, timezone

from app.services.energy_service import (
    apply_reset_baseline,
    daily_usage,
    energy_between,
    estimate_daily_cost,
)
from tests.conftest import login_token


def test_energy_calculations_reset_gaps_and_24h_cost():
    base = datetime(2026, 12, 6, 16, 59, 0, tzinfo=timezone.utc)  # 23:59 WIB
    readings = [
        {"timestamp": base.isoformat(), "energyKwh": 10.0},
        # 2 minutes later (00:01 WIB next day) -> crosses midnight
        {"timestamp": (base + timedelta(minutes=2)).isoformat(), "energyKwh": 12.0},
        # 10 minutes gap -> must be skipped (>5 min)
        {"timestamp": (base + timedelta(minutes=12)).isoformat(), "energyKwh": 50.0},
        # PZEM counter reset from 50.0 down to 1.0, then +0.5
        {"timestamp": (base + timedelta(minutes=13)).isoformat(), "energyKwh": 1.0},
        {"timestamp": (base + timedelta(minutes=14)).isoformat(), "energyKwh": 1.5},
    ]

    total = energy_between(
        readings,
        (base - timedelta(minutes=1)).timestamp() * 1000.0,
        (base + timedelta(minutes=20)).timestamp() * 1000.0,
    )
    # 2.0 kWh across midnight + 1.0 kWh in reset interval (0 -> 1.0) + 0.5 kWh; 10-min gap skipped
    assert abs(total - 3.5) < 1e-6

    days = daily_usage(readings, 1000.0, "PLG-001", tz_name="Asia/Jakarta")
    assert len(days) == 2
    assert days[0]["date"] == "2026-12-06"
    assert abs(days[0]["kwh"] - 1.0) < 1e-6
    assert days[1]["date"] == "2026-12-07"
    assert abs(days[1]["kwh"] - 2.5) < 1e-6

    # 24h daily cost estimation: needs >= 18h valid coverage
    now = datetime(2026, 12, 7, 12, 0, 0, tzinfo=timezone.utc)
    dense = [
        {"timestamp": (now - timedelta(minutes=i)).isoformat(), "energyKwh": 100.0 - (i * 0.01)}
        for i in range(0, 20 * 60 + 1, 2)
    ]
    daily_cost = estimate_daily_cost(dense, tariff_rp_per_kwh=1000.0, now=now)
    # 0.01 kWh per minute => 0.6 kWh/hour => 14.4 kWh/day * 1000 = 14400 Rp
    assert abs(daily_cost - 14400.0) < 10.0

    # Reset period baseline anchoring
    anchored = apply_reset_baseline(
        [{"timestamp": (now + timedelta(minutes=1)).isoformat(), "energyKwh": 105.0}],
        "PLG-001",
        reset_at=now,
        baseline_energy_kwh=100.0,
    )
    assert len(anchored) == 2
    assert abs(
        energy_between(anchored, now.timestamp() * 1000.0, (now + timedelta(minutes=2)).timestamp() * 1000.0)
        - 5.0
    ) < 1e-6


def test_relay_config_command_poll_and_ack_state_machine(test_env):
    client = test_env["client"]
    cust_tok = login_token(client, "PLG-001", "123456")
    user_headers = {"Authorization": f"Bearer {cust_tok}"}
    dev_headers = {"X-Device-Key": "test-device-key-123456"}

    # AUTO mode without any alarm flag enabled must fail validation
    bad_auto = client.put(
        "/api/v1/relay/config/PLG-001",
        json={"enabled": True, "mode": "AUTO", "recoverStableSeconds": 60},
        headers=user_headers,
    )
    assert bad_auto.status_code == 422

    # Enable MANUAL mode
    ok_cfg = client.put(
        "/api/v1/relay/config/PLG-001",
        json={"enabled": True, "mode": "MANUAL", "recoverStableSeconds": 60},
        headers=user_headers,
    )
    assert ok_cfg.status_code == 200

    # Queue MANUAL ON command
    cmd_resp = client.post(
        "/api/v1/relay/command",
        json={"customerId": "PLG-001", "mode": "MANUAL", "desiredState": "ON"},
        headers=user_headers,
    )
    assert cmd_resp.status_code == 200
    cmd_id = cmd_resp.json()["commandId"]

    # Second concurrent PENDING command must be rejected
    dup_resp = client.post(
        "/api/v1/relay/command",
        json={"customerId": "PLG-001", "mode": "MANUAL", "desiredState": "OFF"},
        headers=user_headers,
    )
    assert dup_resp.status_code == 409

    # Device polls and gets PENDING command
    poll_resp = client.post(
        "/api/v1/relay/device/poll",
        json={"customerId": "PLG-001", "deviceId": "ESP32-001"},
        headers=dev_headers,
    )
    assert poll_resp.status_code == 200
    assert poll_resp.json()["command"]["commandId"] == cmd_id

    # Mismatched ACK (ESP32 reports OFF while desiredState was ON) -> FAILED
    mismatch = client.post(
        "/api/v1/relay/device/ack",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "commandId": cmd_id,
            "outputState": "OFF",
            "detail": "Interlock blocked",
            "decisionState": "OFF",
            "decisionReason": "CURRENT_HIGH",
        },
        headers=dev_headers,
    )
    assert mismatch.status_code == 200
    assert mismatch.json()["ok"] is False

    status_after_fail = client.get("/api/v1/relay/status", headers=user_headers)
    assert status_after_fail.json()["rows"][0]["commandStatus"] == "FAILED"

    # Queue a new ON command and ACK matching ON
    cmd2 = client.post(
        "/api/v1/relay/command",
        json={"customerId": "PLG-001", "mode": "MANUAL", "desiredState": "ON"},
        headers=user_headers,
    ).json()["commandId"]

    ack_ok = client.post(
        "/api/v1/relay/device/ack",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "commandId": cmd2,
            "outputState": "ON",
            "detail": "MANUAL_ON_ALLOWED",
            "decisionState": "ON",
            "decisionReason": "NORMAL",
        },
        headers=dev_headers,
    )
    assert ack_ok.status_code == 200
    assert ack_ok.json()["ok"] is True

    hist = client.get("/api/v1/relay/history?limit=10", headers=user_headers)
    assert hist.status_code == 200
    assert any(r.get("type") == "COMMAND_ACKNOWLEDGED" for r in hist.json()["rows"])
