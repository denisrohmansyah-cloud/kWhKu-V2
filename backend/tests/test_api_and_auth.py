from tests.conftest import login_token


def test_startup_and_health_endpoint(test_env):
    client = test_env["client"]
    r1 = client.get("/health")
    assert r1.status_code == 200
    body = r1.json()
    assert body["ok"] is True
    assert body["postgres"] == "ok"
    assert body["influxdb"] == "ok"

    r2 = client.get("/api/v1/health")
    assert r2.status_code == 200
    assert r2.json()["service"] == "kWh-Ku API"


def test_auth_login_rbac_and_lockout(test_env):
    client = test_env["client"]

    # Valid admin login
    admin_tok = login_token(client, "admin", "admin123")
    me_admin = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {admin_tok}"})
    assert me_admin.status_code == 200
    assert me_admin.json()["role"] == "ADMIN"

    # Valid customer login
    cust_tok = login_token(client, "PLG-001", "123456")
    me_cust = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {cust_tok}"})
    assert me_cust.status_code == 200
    assert me_cust.json()["role"] == "PELANGGAN"
    assert me_cust.json()["customerId"] == "PLG-001"

    # Customer cannot access another customer's dashboard or admin endpoints
    forbidden = client.get(
        "/api/v1/customers/PLG-002/dashboard",
        headers={"Authorization": f"Bearer {cust_tok}"},
    )
    assert forbidden.status_code == 403

    admin_only = client.post(
        "/api/v1/locations",
        json={"code": "LOC-TEST", "name": "Test Loc", "category": "Kamar Kost"},
        headers={"Authorization": f"Bearer {cust_tok}"},
    )
    assert admin_only.status_code == 403

    # Lockout after 5 failed attempts on PLG-002
    for _ in range(5):
        bad = client.post("/api/v1/auth/login", json={"username": "PLG-002", "pin": "000000"})
        assert bad.status_code == 401
    locked = client.post("/api/v1/auth/login", json={"username": "PLG-002", "pin": "123456"})
    assert locked.status_code == 429


def test_locations_devices_customers_and_validation(test_env):
    client = test_env["client"]
    admin_tok = login_token(client, "admin", "admin123")
    headers = {"Authorization": f"Bearer {admin_tok}"}

    # Create location
    loc_resp = client.post(
        "/api/v1/locations",
        json={
            "code": "LOC-UMKM-01",
            "name": "Kedai Kopi Nusantara",
            "category": "UMKM & Bisnis",
            "address": "Jl. Sudirman 5",
        },
        headers=headers,
    )
    assert loc_resp.status_code == 201
    loc_id = loc_resp.json()["location"]["id"]

    # Create prepaid customer + device
    cust_resp = client.post(
        "/api/v1/customers",
        json={
            "customerId": "PLG-010",
            "name": "Kedai Kopi",
            "meterId": "ESP32-010",
            "locationId": loc_id,
            "mode": "PRABAYAR",
            "tariffRpPerKwh": 1444.70,
            "powerVa": 2200,
        },
        headers=headers,
    )
    assert cust_resp.status_code == 201
    assert cust_resp.json()["customerId"] == "PLG-010"

    # Invalid customerId format rejected
    bad_cust = client.post(
        "/api/v1/customers",
        json={
            "customerId": "BADID",
            "name": "Invalid",
            "meterId": "ESP32-999",
            "tariffRpPerKwh": 1500,
        },
        headers=headers,
    )
    assert bad_cust.status_code == 422

    # Add token balance to PRABAYAR customer
    tok_resp = client.post(
        "/api/v1/customers/PLG-010/tokens",
        json={"amountRp": 50000, "note": "Topup perdana"},
        headers=headers,
    )
    assert tok_resp.status_code == 201
    assert tok_resp.json()["balanceRp"] == 50000.0
    assert len(tok_resp.json()["tokenCode"].split("-")) == 5

    # List devices filtered by location
    devs = client.get(f"/api/v1/devices?location_id={loc_id}", headers=headers)
    assert devs.status_code == 200
    assert devs.json()["count"] == 1
    assert devs.json()["rows"][0]["deviceId"] == "ESP32-010"
