from tests.conftest import login_token


def test_alarm_bidirectional_sync_and_hysteresis(test_env):
    client = test_env["client"]
    cust_tok = login_token(client, "PLG-001", "123456")
    headers = {"Authorization": f"Bearer {cust_tok}"}

    # Invalid bounds rejected
    bad_alarm = client.put(
        "/api/v1/alarms/config/PLG-001",
        json={"minVoltageV": 240.0, "maxVoltageV": 220.0},
        headers=headers,
    )
    assert bad_alarm.status_code == 422

    # Save alarm config with specific flags
    save_alarm = client.put(
        "/api/v1/alarms/config/PLG-001",
        json={
            "alarmEnabled": True,
            "alarmCurrentMaxEnabled": True,
            "alarmTemperatureMaxEnabled": False,
            "maxCurrentA": 3.0,
            "maxTemperatureC": 32.0,
        },
        headers=headers,
    )
    assert save_alarm.status_code == 200

    # Verify relay config interlock flags synced automatically
    relay_st = client.get("/api/v1/relay/status", headers=headers)
    rcfg = relay_st.json()["rows"][0]["relayConfig"]
    assert rcfg["alarmCurrentMaxEnabled"] is True
    assert rcfg["alarmTemperatureMaxEnabled"] is False

    # Trigger current_high (> 3.0 A) via telemetry
    dev_headers = {"X-Device-Key": "test-device-key-123456"}
    client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 220.0,
            "currentA": 3.5,
            "powerW": 770.0,
            "energyKwh": 10.0,
            "frequencyHz": 50.0,
            "powerFactor": 0.9,
        },
        headers=dev_headers,
    )
    alarms = client.get("/api/v1/alarms", headers=headers).json()["rows"][0]["activeAlerts"]
    assert "current_high" in alarms

    # Inside hysteresis band (2.90 A > 3.0 * 0.95 = 2.85 A) -> still latched
    client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 220.0,
            "currentA": 2.90,
            "powerW": 638.0,
            "energyKwh": 10.1,
            "frequencyHz": 50.0,
            "powerFactor": 0.9,
        },
        headers=dev_headers,
    )
    alarms_band = client.get("/api/v1/alarms", headers=headers).json()["rows"][0]["activeAlerts"]
    assert "current_high" in alarms_band

    # Below recovery threshold (2.80 A <= 2.85 A) -> cleared
    client.post(
        "/api/v1/telemetry",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "voltageV": 220.0,
            "currentA": 2.80,
            "powerW": 616.0,
            "energyKwh": 10.2,
            "frequencyHz": 50.0,
            "powerFactor": 0.9,
        },
        headers=dev_headers,
    )
    alarms_clear = client.get("/api/v1/alarms", headers=headers).json()["rows"][0]["activeAlerts"]
    assert "current_high" not in alarms_clear


def test_anomalies_and_telegram_webhook(test_env):
    client = test_env["client"]
    cust_tok = login_token(client, "PLG-001", "123456")
    user_headers = {"Authorization": f"Bearer {cust_tok}"}

    # Analytics ingests an anomaly via X-Analytics-Key
    anom_resp = client.post(
        "/api/v1/anomalies",
        json={
            "customerId": "PLG-001",
            "deviceId": "ESP32-001",
            "anomalyType": "POWER_SPIKE",
            "severity": "HIGH",
            "score": 0.96,
            "metricName": "power_w",
            "metricValue": 1800.0,
            "expectedRange": "150-600 W",
            "description": "Lonjakan beban tidak wajar",
        },
        headers={"X-Analytics-Key": "test-analytics-key-123456"},
    )
    assert anom_resp.status_code == 201
    anom_id = anom_resp.json()["anomaly"]["id"]

    # Customer lists and acknowledges anomaly
    list_resp = client.get("/api/v1/anomalies", headers=user_headers)
    assert list_resp.status_code == 200
    assert list_resp.json()["count"] == 1

    ack_resp = client.patch(f"/api/v1/anomalies/{anom_id}/acknowledge", headers=user_headers)
    assert ack_resp.status_code == 200
    assert ack_resp.json()["anomaly"]["acknowledged"] is True

    # Telegram link code + webhook /link + deduplication
    code = client.post("/api/v1/telegram/link-code", headers=user_headers).json()["code"]
    bad_hook = client.post(
        "/api/v1/telegram/webhook?kwhku_secret=wrong",
        json={"update_id": 1, "message": {"chat": {"id": 999, "type": "private"}, "text": "/help"}},
    )
    assert bad_hook.status_code == 401

    good_hook = client.post(
        "/api/v1/telegram/webhook",
        json={
            "update_id": 1001,
            "message": {
                "chat": {"id": 777001, "type": "private"},
                "from": {"username": "budi_tg"},
                "text": f"/link {code}",
            },
        },
        headers={"X-Telegram-Bot-Api-Secret-Token": "test-tg-webhook-secret-123"},
    )
    assert good_hook.status_code == 200
    link_status = client.get("/api/v1/telegram/link-status", headers=user_headers).json()
    assert link_status["linked"] is True
    assert link_status["chatId"] == "777001"
