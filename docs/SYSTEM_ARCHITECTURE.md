# SYSTEM ARCHITECTURE — kWh-Ku V2

Dokumen ini menetapkan arsitektur target kWh-Ku menggantikan Google Apps Script & Google Sheets dengan stack **Python FastAPI + InfluxDB 2 OSS + PostgreSQL** di atas **Docker Compose**.

---

## 1. Gambaran Arsitektur Target

```
┌───────────────────────────┐
│   ESP32 + PZEM-004T v4    │
│   + DHT11 + LCD + Relay   │
└─────────────┬─────────────┘
              │ HTTPS (X-Device-Key + deviceId/customerId)
              ▼
┌─────────────────────────────────────────────────────────────┐
│                   FastAPI Backend (Python)                  │
│  ┌─────────────┬──────────────┬──────────────┬───────────┐  │
│  │ Auth & RBAC │ Telemetry &  │ Alarm &      │ Energy &  │  │
│  │ (JWT/Key)   │ Relay Engine │ Telegram Bot │ Cost Calc │  │
│  └──────┬──────┴──────┬───────┴──────┬───────┴─────┬─────┘  │
└─────────┼─────────────┼──────────────┼─────────────┼────────┘
          │             │              │             │
          ▼             ▼              ▼             ▼
┌──────────────────┐  ┌─────────────────────────┐  ┌──────────────────┐
│  PostgreSQL 16   │  │   InfluxDB 2 OSS (v2.7) │  │  Telegram Bot    │
│  (Relasional &   │  │   Buckets:              │  │  API (Webhook &  │
│   Transaksional) │  │   • kwhku_electrical    │  │  Outbound Alert) │
│  • users / roles │  │   • kwhku_environment   │  │                  │
│  • locations     │  │   • kwhku_device_status │  │                  │
│  • devices       │  │   • kwhku_anomaly       │  │                  │
│  • alarm_configs │  └─────────────────────────┘  └──────────────────┘
│  • relay_state   │               ▲
│  • app_settings  │               │
└──────────────────┘               │ (via FastAPI API)
          ▲                        │
          └────────────┬───────────┘
                       │ REST JSON (Bearer JWT)
        ┌──────────────┴──────────────┐
        ▼                             ▼
┌──────────────────┐         ┌──────────────────┐
│  Frontend Web    │         │ Analytics / ML   │
│  (Dashboard UI)  │         │ Anomaly Engine   │
└──────────────────┘         └──────────────────┘
```

---

## 2. Prinsip Arsitektur & Keamanan

1. **Single Database Gateway**: Hanya **FastAPI** yang berkomunikasi langsung dengan **InfluxDB 2 OSS** dan **PostgreSQL**. Frontend, ESP32, maupun layanan analytics tidak pernah menerima InfluxDB admin token atau kredensial PostgreSQL.
2. **Pemisahan Data Relasional vs Time-Series**:
   - **PostgreSQL** menyimpan entitas master, otorisasi, konfigurasi, status sinkronisasi terkini (seperti relay heartbeat, active alarm state), antrean perintah relay, dan audit log transaksional.
   - **InfluxDB 2 OSS** menyimpan seluruh deret waktu (time-series) berfrekuensi tinggi: pembacaan listrik, suhu/kelembapan, status koneksi/heartbeat historis, dan peristiwa anomali.
3. **Fail-Safe Perangkat Tetap di Firmware**:
   - Sebagaimana ditetapkan di `docs/ALGORITMA_FINAL_KWHKU.md`, keputusan interlock keselamatan relay tetap dievaluasi lokal di ESP32. Backend bertugas mengelola konfigurasi, mengantrekan perintah (`MANUAL` / `AUTO_RESET`), memvalidasi kesesuaian state pada `ack`, dan mendeteksi heartbeat stale (`> 15 detik`).
4. **Presisi Penuh**:
   - Backend dan InfluxDB menyimpan seluruh angka pengukuran dalam presisi floating-point penuh (`float64`). Pemotongan 2 desimal (`TRUNC`) hanya dilakukan pada layer presentasi UI/Telegram.
5. **Isolasi Rahasia**:
   - Seluruh secret (`DATABASE_URL`, `INFLUXDB_TOKEN`, `JWT_SECRET_KEY`, `DEVICE_GLOBAL_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`) dibaca dari environment variable (`.env`), tidak pernah di-hardcode di source code.

---

## 3. Alur Data Utama

### 3.1 Telemetry Ingestion (`ESP32 → FastAPI → InfluxDB + PostgreSQL`)
1. ESP32 mengirim `POST /api/v1/telemetry` dengan header `X-Device-Key` (atau body `apiKey` pada fase transisi) serta payload PZEM + DHT11 opsional.
2. FastAPI memvalidasi perangkat terdaftar & aktif di PostgreSQL (`devices` + `customers`).
3. FastAPI memvalidasi rentang numerik listrik; jika di luar batas aman, mencatat insiden `INVALID_MEASUREMENT` di `incident_logs` dan menolak payload (`422`).
4. Jika `energyKwh` turun dibanding pembacaan terakhir device, FastAPI mencatat insiden `ENERGY_COUNTER_DROP` di `incident_logs` (sementara perhitungan energi tetap kontinu lewat segmentasi offset).
5. FastAPI menulis measurement `electrical_reading` ke bucket `kwhku_electrical`, dan jika DHT11 valid (`0..50 °C`, `0..100 %`) menulis `environment_reading` ke bucket `kwhku_environment`.
6. FastAPI memperbarui status device (`ONLINE` + `last_seen_at`) di PostgreSQL dan menulis titik `device_status` ke bucket `kwhku_device_status`. Jika sebelumnya `OFFLINE`, insiden `CONNECTION_LOST` diselesaikan dan notifikasi pemulihan Telegram dikirim.
7. FastAPI menjalankan `AlarmService.evaluate_reading()` (non-blocking terhadap penyimpanan: kegagalan Telegram tidak membatalkan HTTP `201`/`200`).

### 3.2 Energy & Cost Calculation
1. Query pembacaan historis untuk rentang waktu yang dibutuhkan dari `kwhku_electrical`.
2. Jika pelanggan memiliki `billing_reset_periods` terbaru, potong deret sebelum `reset_at` dan sisipkan titik jangkar `{timestamp: reset_at, energy_kwh: baseline_energy_kwh}`.
3. Terapkan `energy_series_with_reset_offsets` untuk menjaga kontinuitas jika counter PZEM pernah reset.
4. Abaikan interval antar sampel `> 300 detik` (5 menit) agar gap offline tidak diinterpolasi menjadi konsumsi fiktif.
5. Distribusikan energi lintas batas hari (`Asia/Jakarta`) secara proporsional untuk rekap harian, dan hitung estimasi biaya harian dari jendela 24 jam terakhir dengan syarat cakupan minimal 18 jam interval valid.

### 3.3 Relay Command & Heartbeat Flow
1. Frontend / Telegram mengirim `POST /api/v1/relay/command`.
2. Backend memeriksa policy (`enabled`, `mode`, heartbeat freshness `<= 15 detik` untuk Telegram ON/RESET, antrean `PENDING` tunggal dengan expiry `120 detik`).
3. ESP32 polling `POST /api/v1/relay/device/poll` setiap 1,5 detik untuk mengambil `relayConfig` terbaru dan 1 command `PENDING` (jika ada).
4. Setelah eksekusi GPIO + interlock lokal, ESP32 mengirim `POST /api/v1/relay/device/ack`. Backend membandingkan `outputState` aktual vs `desiredState`: cocok → `ACKNOWLEDGED`, berbeda → `FAILED` (`COMMAND_STATE_MISMATCH`).
5. ESP32 mengirim heartbeat `POST /api/v1/relay/device/status` setiap 4 detik dan saat ada perubahan state; backend memperbarui `relay_statuses` di PostgreSQL dan menulis ke `kwhku_device_status` di InfluxDB.

### 3.4 Anomaly Detection Integration
1. Service Analytics membaca telemetry melalui endpoint terotorisasi (`GET /api/v1/telemetry/history` atau stream internal) dan mengirim temuan anomali ke `POST /api/v1/anomalies`.
2. FastAPI menyimpan data deret waktu anomali (skor, label, parameter pemicu, severity) ke bucket `kwhku_anomaly` dan metadata audit/acknowledgement ke tabel `anomaly_records` di PostgreSQL.
3. Frontend dan dashboard mengambil daftar anomali via `GET /api/v1/anomalies`.

---

## 4. Topologi Docker Compose

Layanan yang didefinisikan pada `docker-compose.yml`:
1. **`postgres`** (`postgres:16-alpine`): menyimpan data relasional pada volume `postgres_data`, dilengkapi healthcheck `pg_isready`.
2. **`influxdb`** (`influxdb:2.7-alpine`): automated setup (`DOCKER_INFLUXDB_INIT_MODE=setup`) + skrip inisialisasi 4 bucket (`kwhku_electrical`, `kwhku_environment`, `kwhku_device_status`, `kwhku_anomaly`) dengan retention policy masing-masing.
3. **`backend`** (build dari `./backend/Dockerfile`): menjalankan migrasi Alembic (`alembic upgrade head`), seed awal idempoten jika diminta, lalu menjalankan `uvicorn app.main:app` pada port `8000`.
