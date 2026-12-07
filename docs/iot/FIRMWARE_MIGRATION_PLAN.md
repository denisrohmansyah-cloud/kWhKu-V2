# FIRMWARE MIGRATION PLAN — Google Apps Script → FastAPI REST

Dokumen ini menjabarkan rencana migrasi firmware ESP32 dari `kWhKu_ESP32_Relay_Prototype.ino` (Apps Script `/exec`) ke firmware target `firmware/kWhKu_ESP32_FastAPI/kWhKu_ESP32_FastAPI.ino` (FastAPI REST API).

---

## 1. Prinsip Migrasi

1. **Pertahankan Hardware & State Machine**: Pin mapping (`GPIO16/17`, `GPIO4`, `GPIO21/22`, `GPIO25`), polaritas `RELAY_ACTIVE_LOW`, pembacaan Modbus PZEM-004T, DHT11, LCD1602, OTA, dan state machine keselamatan relay (`evaluateAutomaticRelay`, `processManualCommand`, `evaluateSelectedRelayAlarms`) **tidak diubah logika keselamatannya**.
2. **Pertahankan File Legacy Selama Transisi**: `firmware/kWhKu_ESP32_Relay_Prototype.ino` tetap disimpan untuk referensi/rollback hingga uji hardware pada FastAPI lulus penuh.
3. **Isolasi Rahasia**: Wi-Fi SSID/password, `DEVICE_API_KEY`, `OTA_PASSWORD`, dan `API_BASE_URL` dipisahkan ke header lokal `secrets.h` (di-template melalui `secrets.example.h`, tidak pernah di-commit). Tidak ada credential InfluxDB atau PostgreSQL di firmware.

---

## 2. Perubahan Transport & Arsitektur Komunikasi

| Aspek | Firmware Lama (Apps Script) | Firmware Baru (FastAPI REST) |
|---|---|---|
| **Base URL** | `APPS_SCRIPT_URL` (`/exec`) | `API_BASE_URL` (contoh `https://api.kwh-ku.local` atau `http://<ip>:8000`) |
| **Autentikasi** | `body["apiKey"]` | Header `X-Device-Key: <DEVICE_API_KEY>` (tanpa token DB/InfluxDB) |
| **Redirect** | Loop manual 5 hop `302` (`POST` → `GET`) | Koneksi langsung `POST` JSON ke endpoint spesifik (tanpa redirect loop) |
| **TLS** | `WiFiClientSecure.setInsecure()` selalu | Mendukung `API_ROOT_CA_PEM` (root CA) untuk HTTPS produksi, atau HTTP lokal saat pengujian LAN |
| **Timestamp** | Kosong `""` (server time only) | Sinkronisasi NTP (`configTime`) menghasilkan ISO-8601 UTC (`YYYY-MM-DDTHH:MM:SSZ`), fallback `""` jika NTP belum sinkron |
| **Offline Resilience** | Pembacaan hilang jika gagal kirim | Ring buffer RAM berkapasitas tetap (`OFFLINE_QUEUE_CAPACITY = 20` sampel) untuk menyimpan reading saat Wi-Fi/server putus dan flush bertahap saat pulih |
| **Retry & Backoff** | Menunggu siklus berikutnya (tanpa backoff) | Exponential backoff (`5s → 10s → 20s → 40s → max 120s`) agar tidak membanjiri server saat gangguan |

---

## 3. Pemetaan Endpoint Firmware (`docs/API_SPECIFICATION.md`)

1. **Telemetry Upload** (tiap 60 detik + drain buffer offline):
   - Lama: `POST /exec` body tanpa `fn`
   - Baru: `POST /api/v1/telemetry`
2. **LCD Dashboard Snapshot** (tiap 30 detik):
   - Lama: `POST /exec` `{"fn": "getLcdDashboard", ...}`
   - Baru: `POST /api/v1/telemetry/lcd-dashboard`
3. **Relay Poll** (tiap 1,5 detik):
   - Lama: `POST /exec` `{"relayAction": "poll", ...}`
   - Baru: `POST /api/v1/relay/device/poll`
4. **Relay ACK**:
   - Lama: `POST /exec` `{"relayAction": "ack", ...}`
   - Baru: `POST /api/v1/relay/device/ack`
5. **Relay Status / Heartbeat** (tiap 4 detik + on-change):
   - Lama: `POST /exec` `{"relayAction": "status", ...}`
   - Baru: `POST /api/v1/relay/device/status`

---

## 4. Langkah Pengujian & Cutover Hardware

1. Salin `secrets.example.h` menjadi `secrets.h` di folder `firmware/kWhKu_ESP32_FastAPI/` dan isi konfigurasi perangkat uji (`ESP32-001` / `PLG-001`).
2. Pastikan relay CH1 masih terputus dari listrik AC PLN (gunakan beban uji DC ekstra-rendah sesuai `firmware/README_Relay_Prototype.md`).
3. Kompilasi dan flash melalui Arduino IDE / PlatformIO dengan target board **ESP32 Dev Module**.
4. Verifikasi Serial Monitor:
   - Wi-Fi terhubung & NTP sinkron (`[NTP] Time synced`).
   - `POST /api/v1/telemetry` mengembalikan HTTP `201` (`"ok": true`).
   - Putuskan Wi-Fi/backend selama 3 menit → pastikan `[QUEUE] Buffered offline reading` tercatat → nyalakan kembali → pastikan buffer terkirim berurutan dengan timestamp asli dan backoff kembali ke `0`.
   - Uji `poll`, `MANUAL ON/OFF`, `ACK`, dan `AUTO` trip/recovery.
