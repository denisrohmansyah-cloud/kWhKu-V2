# TELEMETRY & DEVICE CONTRACT FORMAT — kWh-Ku ESP32 ↔ FastAPI

Dokumen ini mendefinisikan format payload resmi antara firmware ESP32 dan FastAPI sesuai `docs/API_SPECIFICATION.md`.

---

## 1. Header Autentikasi Perangkat

Setiap request dari ESP32 wajib menyertakan header HTTP:
- `Content-Type: application/json`
- `X-Device-Key: <DEVICE_API_KEY>`

---

## 2. Telemetry Upload (`POST /api/v1/telemetry`)

### Request Payload
```json
{
  "customerId": "PLG-001",
  "deviceId": "ESP32-001",
  "timestamp": "2026-12-07T12:45:00Z",
  "voltageV": 220.45,
  "currentA": 1.253,
  "powerW": 248.6,
  "energyKwh": 124.512,
  "frequencyHz": 50.0,
  "powerFactor": 0.9,
  "temperatureC": 29.4,
  "humidityPct": 62.0,
  "source": "ESP32-kWhKu-FastAPI"
}
```

### Aturan Field & Batas Validasi Backend
| Field | Tipe | Wajib | Batas Valid | Catatan |
|---|---|---|---|---|
| `customerId` | string | Ya | 1..32 char | Harus cocok dengan `devices.customer_id` |
| `deviceId` | string | Ya | 1..64 char | Harus terdaftar & aktif |
| `timestamp` | string (ISO-8601 UTC) | Opsional | Valid ISO-8601 | Dari NTP; jika `""`/null, server memakai UTC saat diterima |
| `voltageV` | float | Ya | `0.0 .. 300.0` | Presisi penuh dari PZEM (`/ 10.0`) |
| `currentA` | float | Ya | `0.0 .. 1000.0` | Presisi penuh dari PZEM (`/ 1000.0`) |
| `powerW` | float | Ya | `0.0 .. 1e7` | Presisi penuh dari PZEM (`/ 10.0`) |
| `energyKwh` | float | Ya | `0.0 .. 1e9` | Counter kumulatif PZEM (`/ 1000.0`) |
| `frequencyHz` | float | Ya | `0.0 .. 1000.0` | Presisi penuh dari PZEM (`/ 10.0`) |
| `powerFactor` | float | Ya | `0.0 .. 1.0` | Presisi penuh dari PZEM (`/ 100.0`) |
| `temperatureC` | float | Tidak | `0.0 .. 50.0` | Disertakan hanya bila `temperatureDataValid == true` |
| `humidityPct` | float | Tidak | `0.0 .. 100.0` | Disertakan hanya bila `temperatureDataValid == true` |
| `source` | string | Tidak | max 64 char | Default `"ESP32-kWhKu-FastAPI"` |

### Response Sukses (`201 Created`)
```json
{
  "ok": true,
  "message": "Reading saved",
  "customerId": "PLG-001",
  "deviceId": "ESP32-001",
  "timestamp": "2026-12-07T12:45:00+00:00",
  "receivedAt": "2026-12-07T12:45:00.120000+00:00",
  "environmentSaved": true,
  "counterDropDetected": false
}
```

---

## 3. LCD Dashboard Snapshot (`POST /api/v1/telemetry/lcd-dashboard`)

- **Request**: `{"customerId": "PLG-001", "deviceId": "ESP32-001"}`
- **Response (`200 OK`)**:
  - `tariffRpPerKwh`, `energyMonthKwh`, `costMonthRp`, `online`
  - `latest`: `{voltageV, currentA, powerW, energyKwh, frequencyHz, powerFactor, ...}`
  - `temperature`: `{temperatureC, humidityPct, timestamp} | null`

---

## 4. Relay Synchronization (`POST /api/v1/relay/device/*`)

1. **`/poll`**:
   - Request: `{"customerId": "PLG-001", "deviceId": "ESP32-001"}`
   - Response: `{"ok": true, "command": {"commandId", "mode", "desiredState", "status"} | null, "relayConfig": { ...24 fields... }}`
2. **`/ack`**:
   - Request: `{"customerId", "deviceId", "commandId", "outputState": "ON|OFF", "detail", "decisionState", "decisionReason", ...optional sensor snapshot...}`
   - Response: `{"ok": true}` jika `outputState == desiredState`, atau `{"ok": false, "message": "...", "expected", "actual"}`.
3. **`/status`** (Heartbeat):
   - Request: `{"customerId", "deviceId", "outputState": "ON|OFF", "detail", "decisionState", "decisionReason", ...optional sensor snapshot...}`
   - Response: `{"ok": true, "receivedAt": "..."}`
