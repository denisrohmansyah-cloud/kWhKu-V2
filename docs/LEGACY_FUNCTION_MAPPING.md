# LEGACY FUNCTION MAPPING — Google Apps Script (`Code.gs`) → FastAPI Backend

Dokumen ini memetakan seluruh fungsi yang benar-benar ada di `Code.gs` ke endpoint, service, dan komponen database pada backend FastAPI yang baru.

---

## 1. Entrypoint HTTP & Webhook (`Code.gs`)

| Fungsi Apps Script | Baris (`Code.gs`) | Status Lama | Target Backend Baru (FastAPI) | Keterangan / Perubahan Kontrak |
|---|---|---|---|---|
| `doGet(e)` | 46–54 | Aktif | `GET /health` & `GET /api/v1/health` | Memeriksa koneksi PostgreSQL & InfluxDB 2 OSS. |
| `doPost(e)` (Telemetry default) | 608–689 | Aktif | `POST /api/v1/telemetry` | Auth via header `X-Device-Key` (atau transisi `apiKey` di body). Menulis ke InfluxDB (`kwhku_electrical`, `kwhku_environment`, `kwhku_device_status`), mengecek counter drop & alarm. |
| `doPost(e)` (Telegram webhook) | 595–602 | Aktif | `POST /api/v1/telegram/webhook` | Validasi header `X-Telegram-Bot-Api-Secret-Token` atau query `?kwhku_secret=...`, deduplikasi `update_id` di tabel `telegram_webhook_updates`. |
| `getDeviceAlarmConfig_(body)` | 1396–1401 | Aktif (tidak dipanggil ESP32 saat ini) | `GET /api/v1/devices/{device_id}/config` | Mengembalikan `alarmConfig` + `relayConfig`. Auth perangkat `X-Device-Key`. |
| `getDeviceLcdDashboard_(body)` | 536–589 | Aktif (dipanggil ESP32 tiap 30 dtk) | `GET /api/v1/telemetry/lcd-dashboard` | Mengembalikan `energyMonthKwh`, `costMonthRp`, `tariffRpPerKwh`, `latest`, `temperature`, `online`. Auth perangkat. |
| `relayDeviceApi_(body)` (`poll`) | 936–945 | Aktif (dipanggil ESP32 tiap 1,5 dtk) | `POST /api/v1/relay/device/poll` | Expire command >120 dtk, kembalikan command `PENDING` + `relayConfig`. |
| `relayDeviceApi_(body)` (`ack`) | 945 | Aktif | `POST /api/v1/relay/device/ack` | Validasi `outputState == desiredState` (`ACKNOWLEDGED` vs `FAILED`), update `relay_statuses`, log event, kirim notif Telegram. |
| `relayDeviceApi_(body)` (`status`) | 945 | Aktif (heartbeat tiap 4 dtk) | `POST /api/v1/relay/device/status` | Update heartbeat `relay_statuses`, catat `STATE_CHANGE` di `relay_events`, tulis status ke InfluxDB `kwhku_device_status`. |

---

## 2. Website RPC (`handleApi_` — 22 Case di `Code.gs:1547-1570`)

| `body.fn` | Fungsi Apps Script | Auth | Target REST Endpoint Baru | Service & Storage |
|---|---|---|---|---|
| `login` | `apiLogin_` | Publik (rate-limited) | `POST /api/v1/auth/login` | `AuthService` (PostgreSQL `users`, bcrypt/PBKDF2, JWT Bearer + lockout 5x/15m). |
| `getDashboard` | `getDashboard` | User/Admin | `GET /api/v1/customers/{customer_id}/dashboard` & `GET /api/v1/customers/dashboard` | `EnergyService` + `InfluxService` (InfluxDB `kwhku_electrical` + PostgreSQL `customers`, `billing_reset_periods`). |
| `getMonitoring` | `getMonitoring` | User/Admin | `GET /api/v1/telemetry/history`, `GET /api/v1/telemetry/temperature`, `GET /api/v1/devices`, `GET /api/v1/devices/{device_id}/connections`, `GET /api/v1/devices/{device_id}/incidents` | Terpecah menjadi endpoint modular; **perbaikan bug lama**: mencakup pelanggan `PRABAYAR` maupun `PASCABAYAR`. |
| `getHistory` | `getHistory` | User/Admin | `GET /api/v1/telemetry/history` | Query InfluxDB `kwhku_electrical` dengan filter `customer_id`, `device_id`, `start`, `end`, `limit`. |
| `getAlarmConfig` | `getAlarmConfig` | User/Admin | `GET /api/v1/alarms/config/{customer_id}` | `AlarmService` (PostgreSQL `alarm_configs`). |
| `saveAlarmConfig` | `saveAlarmConfig` | User/Admin | `PUT /api/v1/alarms/config/{customer_id}` | `AlarmService` (validasi range + sinkronisasi flag ke `relay_configs` dalam 1 transaksi DB). |
| `getRelayStatus` | `getRelayStatus` | User/Admin | `GET /api/v1/relay/status` | `RelayService` (PostgreSQL `relay_statuses`, `relay_commands`, `relay_configs`; freshness 15 dtk). |
| `getRelayHistory` | `getRelayHistory` | User/Admin | `GET /api/v1/relay/history` | `RelayService` (gabungan `relay_events` + `relay_commands` diurutkan descending). |
| `saveRelayConfig` | `saveRelayConfig` | User/Admin | `PUT /api/v1/relay/config/{customer_id}` | `RelayService` (validasi `AUTO` min 1 flag, `recoverStableSeconds` 10..600, sync `alarm_configs`). |
| `setRelayCommand` | `setRelayCommand_` | User/Admin | `POST /api/v1/relay/command` | `RelayService` (antre `MANUAL ON/OFF` atau `AUTO_RESET`, 1 pending per device, expiry 120 dtk). |
| `getTelegramLinkStatus` | `getTelegramLinkStatus_` | Customer | `GET /api/v1/telegram/link-status` | `TelegramService` (PostgreSQL `telegram_links`). |
| `createTelegramLinkCode` | `createTelegramLinkCode_` | Customer | `POST /api/v1/telegram/link-code` | `TelegramService` (PostgreSQL `telegram_link_codes`, 6 digit, TTL 10 menit). |
| `unlinkTelegram` | `unlinkTelegram_` | Customer | `DELETE /api/v1/telegram/link` | `TelegramService` (hapus row di `telegram_links`). |
| `adminCreateCustomer` | `adminCreateCustomer` | Admin | `POST /api/v1/customers` | Membuat `Customer` + `User` + default `AlarmConfig` & `RelayConfig` (dan optional `Device` link) secara transaksional. |
| `adminUpdateCustomer` | `adminUpdateCustomer` | Admin | `PATCH /api/v1/customers/{customer_id}` | Update metadata pelanggan/tarif/daya/status aktif di PostgreSQL. |
| `getPowerRequests` | `getPowerRequests` | User/Admin | `GET /api/v1/power-requests` | PostgreSQL `power_requests`. |
| `submitPowerRequest` | `submitPowerRequest` | Customer | `POST /api/v1/power-requests` | Validasi daya `[900, 1300, 2200, 3500, 5500, 6600, 7700, 10600]`, cegah duplikat `MENUNGGU`. |
| `reviewPowerRequest` | `reviewPowerRequest` | Admin | `POST /api/v1/power-requests/{request_id}/review` | Update `power_requests` + `customers.power_va` & `tariff_rp_per_kwh` atomik. |
| `resetCalculationPeriod` | `resetCalculationPeriod` | Customer | `POST /api/v1/customers/{customer_id}/reset-period` | Menyimpan baseline non-destruktif `billing_reset_periods` dari reading `energy_kwh` terakhir. |
| `resetCustomerData` | `resetCustomerData` | Customer (Legacy) | **Dihentikan / Diganti** oleh `reset-period` | Menghapus raw time-series di InfluxDB tidak dianjurkan; gunakan `resetCalculationPeriod` (atau arsip/purge khusus admin jika diperlukan). |
| `getTokens` | `getTokens` | User/Admin | `GET /api/v1/customers/{customer_id}/tokens` | PostgreSQL `token_ledger` (mempertahankan fitur prabayar secara bersih). |
| `adminAddTokenBalance` | `adminAddTokenBalance` | Admin | `POST /api/v1/customers/{customer_id}/tokens` | Transaksi atomik menambah `token_balance_rp` & mencatat `token_ledger` + kode 20 digit. |

---

## 3. Fungsi Internal, Trigger Terjadwal, dan Utilitas (`Code.gs`)

| Fungsi `Code.gs` | Fungsi pada Sistem Lama | Target pada Sistem Baru |
|---|---|---|
| `setupKWhku()`, `setupMonitoring()`, `seedDemoRows_()` | Setup sheet & seed demo | Alembic migrations (`alembic upgrade head`) + `backend/scripts/seed.py` + `influx_init.sh`. |
| `checkDeviceStatuses()`, `checkEsp32OfflineAll()` | Trigger 1 menit cek device offline >3 menit & kirim Telegram | `SchedulerService` background task di FastAPI (interval 60 dtk) + tulis status ke InfluxDB `kwhku_device_status` & PostgreSQL `devices`/`incident_logs`. |
| `sendTelegramSystemMonitorAll()` | Trigger 30 menit kirim ringkasan sistem ke Telegram | `SchedulerService` opsional (interval dikonfigurasi di `app_settings` / env). |
| `evaluateMultiParameterTelegramAlert_()` | Evaluasi 10 parameter alarm + hysteresis + reminder | `AlarmService.evaluate_reading()` (state disimpan di tabel `alarm_states`, bukan PropertiesService). |
| `evaluateTemperatureTelegramAlert_()` | Dead code (tidak dipanggil) | **Dihapus pada backend baru** (terkonsolidasi ke `AlarmService`). |
| `energySeriesWithResetOffsets_()`, `energyStatsBetween_()`, `dailyUsage_()`, `estimateDailyCost_()` | Kalkulasi energi, reset offset, gap >5m, midnight split, 24h cost | `EnergyService` (unit-tested dengan perilaku identik + presisi float64 penuh). |
| `hashPin_()`, `validateSession_()`, `createSession_()` | Auth custom di Apps Script | `core/security.py` (bcrypt/PBKDF2 per-user salt + JWT HS256 + RBAC permissions). |
| `compactReadingRowsIfNeeded_()`, `ensureRawReadingColumns_()`, `setReadingDisplayRow_()` | Workaround keterbatasan Google Sheets (`TRUNC` vs raw `L:Q`) | **Tidak diperlukan lagi** — InfluxDB menyimpan nilai float64 mentah; pembulatan/truncation hanya di frontend. |

---

## 4. Fitur Baru (Tidak Ada di `Code.gs`)

| Fitur Baru | Sumber Kebutuhan | Implementasi Backend Baru |
|---|---|---|
| **Location Management** | Arsitektur target & kategori properti di `index.html` baru | Tabel `locations` di PostgreSQL + tag `location_id` di InfluxDB + `GET/POST/PATCH /api/v1/locations`. |
| **Anomaly Detection Integration** | Arsitektur target (`kwhku_anomaly`) & koordinasi tim Analytics | Bucket InfluxDB `kwhku_anomaly` + tabel `anomaly_records` (metadata/ack) + `GET/POST /api/v1/anomalies` & `PATCH .../acknowledge`. |
| **Application Settings API** | Mengaktifkan `SHEETS.settings` yang sempat tertunda + tarif global di `index.html` | Tabel `app_settings` di PostgreSQL + `GET/PUT /api/v1/settings`. |
| **RBAC Permissions & Audit** | Keamanan enterprise (`roles`, `permissions`, `role_permissions`) | Skema RBAC di PostgreSQL dengan dependency checker di FastAPI. |
