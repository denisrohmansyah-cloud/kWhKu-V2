# BACKEND MIGRATION PLAN — kWh-Ku (Apps Script → FastAPI + InfluxDB + PostgreSQL)

Dokumen ini menjabarkan rencana migrasi bertahap tanpa memutus layanan lama (`Code.gs` dan Google Sheets) hingga seluruh validasi berhasil.

---

## 1. Prinsip Migrasi Aman

1. **Jangan hapus `Code.gs` sebelum cutover selesai**: `Code.gs`, `app.js`, dan `App.html` tetap dipertahankan selama fase paralel dan pengujian.
2. **Database-first & Idempotensi**: seluruh skema PostgreSQL dikelola oleh Alembic (`alembic upgrade head`), dan inisialisasi bucket InfluxDB + data master dijalankan secara idempoten.
3. **Kontrak Terkoordinasi**: Frontend, IoT/Firmware, dan Analytics mengikuti `docs/API_SPECIFICATION.md`.

---

## 2. Tahapan Migrasi

### Fase 1 — Pondasi Infrastruktur & Skema (Selesai pada PR ini)
- Menyusun Docker Compose (`postgres:16-alpine`, `influxdb:2.7-alpine`, `backend` FastAPI).
- Membuat skema PostgreSQL + Alembic initial migration.
- Membuat inisialisasi 4 bucket InfluxDB (`kwhku_electrical`, `kwhku_environment`, `kwhku_device_status`, `kwhku_anomaly`) beserta retention policy.
- Mengimplementasikan seluruh API FastAPI, layanan energi/biaya, state machine relay, alarm hysteresis, integrasi Telegram, dan anomali.
- Melengkapi test suite (startup, auth, validation, telemetry ingestion, energy math, relay state machine, InfluxDB & PostgreSQL).

### Fase 2 — Migrasi Data Historis dari Google Sheets (Pre-Cutover)
1. Ekspor sheet `Pelanggan`, `Users`, `Pengajuan_Daya`, `Token`, `Periode_Reset`, `Konfigurasi_Alarm`, `Konfigurasi_Relay`, `Perintah_Relay`, `Log_Relay`, `Log_Gangguan` ke CSV/JSON melalui Apps Script admin export atau Google Sheets API.
2. Jalankan skrip importer (ETL) ke PostgreSQL:
   - Petakan pelanggan ke `locations` default atau lokasi hasil mapping properti.
   - Migrasikan akun user dengan flag re-hash atau reset PIN sementara.
   - Migrasikan `Data_Listrik` (memakai kolom raw `L:Q` jika ada!) dan `Data_Suhu` ke InfluxDB (`kwhku_electrical` & `kwhku_environment`) via batch Line Protocol.
3. Verifikasi kesamaan angka agregasi: bandingkan `energyMonthKwh` dan `costMonthRp` antara `Code.gs` `getDashboard` dengan `GET /api/v1/customers/dashboard` FastAPI pada dataset yang sama.

### Fase 3 — Uji Paralel / Dual-Write & Integrasi Tim
1. **IoT/Firmware**: uji firmware ESP32 pada 1 perangkat uji (`ESP32-001`) mengarah ke FastAPI staging (`POST /api/v1/telemetry`, `/relay/device/*`, `/telemetry/lcd-dashboard`).
2. **Frontend**: integrasikan UI portal (`index.html`) menggunakan klien REST `/api/v1/...` (menggantikan mock data dan RPC `Code.gs`).
3. **Analytics**: hubungkan pipeline deteksi anomali ke `GET /api/v1/telemetry/history` dan `POST /api/v1/anomalies`.
4. **Telegram**: pindahkan webhook bot (`setWebhook`) ke `https://<domain-api>/api/v1/telegram/webhook` dengan header secret `X-Telegram-Bot-Api-Secret-Token`.

### Fase 4 — Cutover & Decommission Legacy
1. Putar (rotate) `DEVICE_API_KEY`, `TELEGRAM_BOT_TOKEN` webhook secret, dan `ADMIN_PIN` produksi.
2. Jalankan backup penuh PostgreSQL & InfluxDB sebelum trafik produksi masuk.
3. Arahkan DNS / frontend `config.js` dan firmware produksi ke endpoint FastAPI.
4. Pantau metrik, log error, dan heartbeat perangkat selama 7 hari.
5. Setelah stabil, arsipkan `Code.gs` / nonaktifkan Web App Apps Script.

---

## 3. Rencana Rollback

Jika terjadi kendala kritis saat cutover awal:
- Arahkan kembali webhook Telegram ke URL Apps Script lama.
- Kembalikan `config.js` / firmware staging ke deployment Apps Script (selama fase transisi, Google Sheets belum dihapus).
- Evaluasi log FastAPI (`docker compose logs backend`), perbaiki, dan ulangi uji di staging sebelum cutover ulang.
