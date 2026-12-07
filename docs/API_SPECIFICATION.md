# API SPECIFICATION — kWh-Ku V2 (Shared Integration Contract)

Versi Kontrak: `1.0.0`  
Base URL: `/api/v1`  
Pemilik Kontrak: **Backend & Database Engineer / Technical Coordinator**  
Pengguna Kontrak: **Frontend Developer**, **IoT/Firmware Developer**, **Analytics Developer**.

---

## 1. Standar Autentikasi & Format Respons

### 1.1 Autentikasi Pengguna & Analytics (Bearer JWT)
- Endpoint user/admin/analytics menggunakan header:
  `Authorization: Bearer <access_token>`
- Token diperoleh melalui `POST /api/v1/auth/login`.
- Role standar: `ADMIN`, `PELANGGAN`, `ANALYTICS`.
- Pelanggan (`PELANGGAN`) otomatis dibatasi hanya pada `customerId` miliknya; permintaan ke pelanggan lain mengembalikan `403 Forbidden`.

### 1.2 Autentikasi Perangkat ESP32 (`Device Key`)
- Perangkat mengirimkan header:
  `X-Device-Key: <device_api_key>`
- Untuk kompatibilitas masa transisi firmware, endpoint perangkat juga menerima `apiKey` di JSON body jika header `X-Device-Key` belum dipasang, namun header `X-Device-Key` adalah standar utama.
- Backend memverifikasi pasangan `(customerId, deviceId)` aktif di PostgreSQL serta kecocokan key (`api_key_hash` khusus device atau fallback `DEVICE_GLOBAL_API_KEY`).

### 1.3 Format Error Standar
```json
{
  "ok": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Penjelasan error yang jelas"
  }
}
```
Seluruh endpoint sukses menyertakan `"ok": true` (atau payload terstruktur dengan HTTP 200/201) agar konsisten bagi integrasi dashboard dan firmware.

---

## 2. Daftar Endpoint & Kontrak Detail

### A. Health & System

#### `GET /api/v1/health` (dan alias `GET /health`)
- **Auth**: Publik
- **Response 200**:
```json
{
  "ok": true,
  "service": "kWh-Ku API",
  "version": "2.0.0",
  "postgres": "ok",
  "influxdb": "ok",
  "time": "2026-12-07T12:45:00+00:00"
}
```

---

### B. Authentication (`auth`)

#### `POST /api/v1/auth/login`
- **Auth**: Publik (Rate limit: 5 percobaan gagal → lockout 15 menit)
- **Request**:
```json
{
  "username": "PLG-001",
  "pin": "123456"
}
```
- **Validasi**: `username` non-empty; `pin` panjang `4..128`.
- **Response 200**:
```json
{
  "ok": true,
  "accessToken": "<jwt>",
  "tokenType": "bearer",
  "expiresInSeconds": 21600,
  "role": "PELANGGAN",
  "username": "PLG-001",
  "name": "Pelanggan Demo 900 VA Subsidi",
  "customerId": "PLG-001"
}
```

#### `GET /api/v1/auth/me`
- **Auth**: Bearer JWT
- **Response 200**: profil user aktif (`username`, `role`, `name`, `customerId`, `permissions`).

#### `POST /api/v1/auth/change-pin`
- **Auth**: Bearer JWT
- **Request**: `{"currentPin": "123456", "newPin": "654321"}` (`4..128` karakter).

---

### C. Telemetry (`telemetry`) — **Kontrak IoT/Firmware & Frontend**

#### `POST /api/v1/telemetry`
- **Auth**: `X-Device-Key` (atau transisi `body.apiKey`)
- **Request**:
```json
{
  "customerId": "PLG-001",
  "deviceId": "ESP32-001",
  "timestamp": "2026-12-07T12:45:00Z",
  "voltageV": 220.4,
  "currentA": 1.25,
  "powerW": 248.0,
  "energyKwh": 124.512,
  "frequencyHz": 50.0,
  "powerFactor": 0.9,
  "temperatureC": 29.4,
  "humidityPct": 62.0,
  "source": "ESP32-kWhKu-RelayPrototype"
}
```
- **Validasi**:
  - `energyKwh`: `0 <= val <= 1e9` (wajib)
  - `voltageV`: `0 <= val <= 300`
  - `currentA`: `0 <= val <= 1000`
  - `powerW`: `0 <= val <= 1e7`
  - `frequencyHz`: `0 <= val <= 1000`
  - `powerFactor`: `0 <= val <= 1`
  - `temperatureC` (`0..50`) & `humidityPct` (`0..100`) opsional: jika hanya satu atau di luar rentang, data listrik tetap disimpan, data lingkungan dilewati.
  - `timestamp` opsional/kosong → memakai waktu UTC server.
- **Response 201**:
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

#### `GET /api/v1/telemetry/latest`
- **Auth**: Bearer JWT
- **Query**: `customer_id` (opsional untuk ADMIN, diabaikan/di-override untuk PELANGGAN), `device_id` (opsional).
- **Response 200**: daftar snapshot terbaru per perangkat (electrical + environment + online status).

#### `GET /api/v1/telemetry/history`
- **Auth**: Bearer JWT
- **Query**: `customer_id`, `device_id`, `start` (ISO-8601), `end` (ISO-8601), `limit` (`1..1000`, default `300`).
- **Response 200**: `{ "ok": true, "rows": [ ... ], "count": N }`.

#### `GET /api/v1/telemetry/temperature`
- **Auth**: Bearer JWT
- **Query**: `customer_id`, `device_id`, `start`, `end`, `limit` (`1..500`, default `100`).
- **Response 200**: daftar pembacaan suhu & kelembapan dari bucket `kwhku_environment`.

#### `POST /api/v1/telemetry/lcd-dashboard` (dan `GET` alias query `customerId`, `deviceId`)
- **Auth**: `X-Device-Key` (menggantikan `fn: "getLcdDashboard"` untuk LCD ESP32)
- **Response 200**: `{ "ok": true, "customerId", "deviceId", "tariffRpPerKwh", "energyMonthKwh", "costMonthRp", "latest", "temperature", "online", "serverTime" }`.

---

### D. Devices (`devices`)

#### `GET /api/v1/devices`
- **Auth**: Bearer JWT (`ADMIN` semua perangkat; `PELANGGAN` perangkat miliknya)
- **Query**: `location_id`, `customer_id`, `status` (`ONLINE`/`OFFLINE`/`UNKNOWN`).
- **Response 200**: daftar perangkat lengkap dengan status online (batas 3 menit) dan relasi lokasi.

#### `POST /api/v1/devices`
- **Auth**: Bearer JWT (`ADMIN`)
- **Request**: `{ "deviceId": "ESP32-004", "customerId": "PLG-004", "locationId": null, "name": "Meter Kamar 4", "hardwareType": "ESP32+PZEM004T+DHT11", "generateApiKey": true }`
- **Response 201**: data perangkat + `deviceApiKey` sekali tampil jika `generateApiKey=true`.

#### `GET /api/v1/devices/{device_id}` & `PATCH /api/v1/devices/{device_id}`
- **Auth**: Bearer JWT (`GET` user/admin terotorisasi; `PATCH` admin).

#### `GET /api/v1/devices/{device_id}/config`
- **Auth**: `X-Device-Key` atau Bearer JWT
- **Response 200**: gabungan `alarmConfig` + `relayConfig` + `serverTime` untuk perangkat terkait.

#### `GET /api/v1/devices/{device_id}/connections` & `GET /api/v1/devices/{device_id}/incidents`
- **Auth**: Bearer JWT (`ADMIN` atau pemilik perangkat).

---

### E. Locations (`locations`)

#### `GET /api/v1/locations`
- **Auth**: Bearer JWT (`ADMIN` semua lokasi; `PELANGGAN` lokasi terkait perangkat/akunnya).
- **Response 200**: `{ "ok": true, "rows": [ ... ] }`.

#### `POST /api/v1/locations` & `PATCH /api/v1/locations/{location_id}`
- **Auth**: Bearer JWT (`ADMIN`)
- **Request**: `{ "code": "LOC-001", "name": "Kost Melati Lt. 1", "category": "Kamar Kost", "address": "Jl. Mawar No. 10", "timezone": "Asia/Jakarta" }`.

---

### F. Customers, Dashboard, Energy & Tokens (`customers` & `power-requests`)

#### `GET /api/v1/customers` | `POST /api/v1/customers` | `PATCH /api/v1/customers/{customer_id}`
- **Auth**: `GET` (Admin semua; Pelanggan miliknya), `POST/PATCH` (`ADMIN`).
- **`POST` Validasi**: `customerId` cocok `^PLG-[A-Z0-9-]{2,20}$`, `mode` in `["PRABAYAR", "PASCABAYAR"]`, `tariffRpPerKwh > 0`.

#### `GET /api/v1/customers/dashboard` (dan `GET /api/v1/customers/{customer_id}/dashboard`)
- **Auth**: Bearer JWT
- **Response 200**: menggantikan `getDashboard` Apps Script:
  `{ "ok": true, "role", "customers": [ { customerId, name, meterId, locationId, mode, tariffRpPerKwh, powerVa, monthlyTargetRp, energyMonthKwh, costMonthRp, latest, online, tokenBalanceRp, estimatedDaysLeft, dailyCostRp } ], "readings": [...], "daily": [...], "serverTime": "..." }`.

#### `POST /api/v1/customers/{customer_id}/reset-period`
- **Auth**: Bearer JWT (`PELANGGAN` pemilik atau `ADMIN`)
- **Response 200**: `{ "ok": true, "resetAt": "...", "baselineEnergyKwh": 124.512, "message": "..." }`.

#### `GET /api/v1/customers/{customer_id}/tokens` & `POST /api/v1/customers/{customer_id}/tokens`
- **Auth**: `GET` (Admin/Pemilik), `POST` (`ADMIN`)
- **Validasi**: hanya untuk `mode == "PRABAYAR"`, `0 < amountRp <= 10_000_000`.

#### `GET /api/v1/power-requests` | `POST /api/v1/power-requests` | `POST /api/v1/power-requests/{request_id}/review`
- **Auth**: `POST` (`PELANGGAN`), `review` (`ADMIN`).
- **Validasi**: `requestedPowerVa` in `[900, 1300, 2200, 3500, 5500, 6600, 7700, 10600]`, `reason` `5..500` char, tidak ada pengajuan `MENUNGGU`, daya baru `> currentPowerVa`.

---

### G. Alarms (`alarms`)

#### `GET /api/v1/alarms`
- **Auth**: Bearer JWT
- **Response 200**: daftar konfigurasi alarm + status alarm aktif saat ini (`activeAlerts`) per pelanggan yang diizinkan.

#### `GET /api/v1/alarms/config/{customer_id}` & `PUT /api/v1/alarms/config/{customer_id}`
- **Auth**: Bearer JWT (Admin atau pelanggan pemilik)
- **Validasi**:
  - `minVoltageV < maxVoltageV`, `minFrequencyHz < maxFrequencyHz`, `minHumidityPct < maxHumidityPct`
  - `reminderIntervalMinutes` `5..1440`
  - Sinkronisasi otomatis 10 flag parameter ke `relay_configs`.

---

### H. Relay Control (`relay`) — **Kontrak Frontend & IoT/Firmware**

#### `POST /api/v1/relay/command`
- **Auth**: Bearer JWT (`ADMIN` / `PELANGGAN` pemilik)
- **Request**:
```json
{
  "customerId": "PLG-001",
  "mode": "MANUAL",
  "desiredState": "ON"
}
```
- **Validasi**:
  - `mode` in `["MANUAL", "AUTO_RESET"]`, `desiredState` in `["ON", "OFF"]`.
  - Jika `AUTO_RESET`: `desiredState` harus `"ON"`, konfigurasi relay harus `enabled=true`, `mode="AUTO"`, `autoRecover=false`.
  - Maksimal 1 perintah `PENDING` per device (kedaluwarsa setelah 120 detik).
- **Response 201 / 200**: `{ "ok": true, "commandId": "RLY-...", "status": "PENDING", "message": "..." }`.

#### `GET /api/v1/relay/status`
- **Auth**: Bearer JWT (`customer_id` opsional untuk Admin)
- **Response 200**: daftar status relay per perangkat (dengan flag `STALE` jika `statusAgeSeconds > 15`).

#### `PUT /api/v1/relay/config/{customer_id}`
- **Auth**: Bearer JWT
- **Validasi**: `mode` in `["MANUAL", "AUTO"]`, `recoverStableSeconds` `10..600`; jika `AUTO`, minimal 1 flag alarm aktif. Menyinkronkan flag ke `alarm_configs`.

#### `GET /api/v1/relay/history`
- **Auth**: Bearer JWT (`customer_id`, `limit` `1..100`, default `50`).

#### Endpoint Device Relay (`X-Device-Key`):
- `POST /api/v1/relay/device/poll` → `{ "ok": true, "command": {commandId, mode, desiredState, status} | null, "relayConfig": { ... } }`
- `POST /api/v1/relay/device/ack` → validasi `outputState == desiredState` (`ACKNOWLEDGED` vs `FAILED`), update `relay_statuses`, log event, kirim notif Telegram.
- `POST /api/v1/relay/device/status` → update heartbeat `relay_statuses`, catat `STATE_CHANGE` di `relay_events`, tulis ke `kwhku_device_status`.

---

### I. Anomalies (`anomalies`) — **Kontrak Analytics Developer & Frontend**

#### `GET /api/v1/anomalies`
- **Auth**: Bearer JWT
- **Query**: `customer_id`, `device_id`, `severity`, `acknowledged` (`bool`), `start`, `end`, `limit` (`1..500`, default `100`).
- **Response 200**: `{ "ok": true, "rows": [ ... ], "count": N }`.

#### `POST /api/v1/anomalies`
- **Auth**: Bearer JWT (`ADMIN` atau `ANALYTICS`) atau header `X-Analytics-Key` (token service analytics).
- **Request**:
```json
{
  "customerId": "PLG-001",
  "deviceId": "ESP32-001",
  "detectedAt": "2026-12-07T12:46:00Z",
  "anomalyType": "POWER_SPIKE",
  "severity": "HIGH",
  "score": 0.94,
  "metricName": "power_w",
  "metricValue": 1850.5,
  "expectedRange": "150-650 W",
  "modelVersion": "isolation-forest-v1",
  "description": "Lonjakan beban melebihi 3x rata-rata jam yang sama"
}
```
- **Response 201**: menyimpan ke InfluxDB (`kwhku_anomaly`) dan PostgreSQL (`anomaly_records`).

#### `PATCH /api/v1/anomalies/{anomaly_id}/acknowledge`
- **Auth**: Bearer JWT (`ADMIN` atau `PELANGGAN` pemilik).

---

### J. Telegram Integration (`telegram`)
- `POST /api/v1/telegram/webhook`: verifikasi `X-Telegram-Bot-Api-Secret-Token` atau `?kwhku_secret=...`, tangani `/start`, `/link`, `/unlink`, `/help`, `/status`, `/relay`, `/history`, `/mode`, `/on CONFIRM`, `/off`, `/reset CONFIRM`.
- `GET /api/v1/telegram/link-status` (Customer)
- `POST /api/v1/telegram/link-code` (Customer)
- `DELETE /api/v1/telegram/link` (Customer)

### K. Application Settings (`settings`)
- `GET /api/v1/settings` (Bearer JWT)
- `PUT /api/v1/settings/{key}` (`ADMIN`)

---

## 3. Catatan Koordinasi Lintas Tim

1. **Frontend Developer**:
   - Migrasikan `app.js` / `index.html` dari `POST {fn, args}` ke REST endpoints `/api/v1/...` dengan header `Authorization: Bearer <token>`.
   - Jangan pernah menyimpan token admin InfluxDB atau credential DB di `config.js` / browser.
2. **IoT / Firmware Developer**:
   - Arahkan `APPS_SCRIPT_URL` di firmware menjadi base API FastAPI:
     - Telemetry → `POST /api/v1/telemetry`
     - LCD snapshot → `POST /api/v1/telemetry/lcd-dashboard`
     - Relay poll/ack/status → `POST /api/v1/relay/device/poll|ack|status`
   - Kirim `X-Device-Key` di HTTP header dan hilangkan `WiFiClientSecure.setInsecure()` di produksi (gunakan root CA server API).
3. **Analytics Developer**:
   - Baca data deret waktu melalui `GET /api/v1/telemetry/history` dan `GET /api/v1/telemetry/temperature` memakai akun/token `ANALYTICS`.
   - Kirim hasil deteksi ke `POST /api/v1/anomalies`. Jangan menulis langsung ke InfluxDB tanpa melewati FastAPI.
