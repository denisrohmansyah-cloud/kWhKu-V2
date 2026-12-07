# BACKEND AUDIT — kWh-Ku (Google Apps Script → FastAPI + InfluxDB + PostgreSQL)

Tanggal Audit: 2026-12-07  
Branch Kerja: `feature/backend-influx-migration`  
Baseline yang Diaudit: `Code.gs` (1.801 baris), `app.js` (900 baris), `App.html` (134 baris), `index.html` (3.104 baris), `config.js`, `demo.js`, `firmware/kWhKu_ESP32_Relay_Prototype.ino` (1.048 baris), dan dokumen di `docs/`.

---

## 1. Ringkasan Eksekutif

Backend lama kWh-Ku dibangun di atas **Google Apps Script (`Code.gs`)** dengan **Google Sheets** sebagai satu-satunya penyimpanan persisten (12 sheet utama + 4 sheet relay), `PropertiesService` untuk konfigurasi rahasia & state alarm/Telegram, dan `CacheService` untuk token sesi login (TTL 6 jam) serta rate-limit percobaan login.

Audit kode aktual menunjukkan bahwa `Code.gs` sudah jauh berkembang dari prototipe awal:
- Mendukung **21 fungsi RPC website** (`handleApi_`), **endpoint HTTP POST terpisah untuk perangkat ESP32** (telemetry, LCD snapshot, device config, relay `poll`/`ack`/`status`), serta **Telegram Bot webhook** dengan 11 perintah interaktif dan notifikasi multi-parameter ber-hysteresis.
- Namun arsitektur Apps Script + Google Sheets memiliki batas fundamental untuk sistem IoT real-time dan multi-layanan: latensi cold-start tinggi (client `app.js` memasang timeout 30–40 detik), penguncian serial `LockService.getScriptLock()`, pembacaan full-sheet `getValues()` untuk setiap agregasi energi, tidak adanya database time-series, tidak adanya relasi transaksional/migrasi skema, serta shared secret tunggal `DEVICE_API_KEY` untuk seluruh ESP32.

Selain itu, ditemukan **divergensi frontend** pada repositori:
- `app.js` adalah klien produksi lama yang memanggil `Code.gs` (`POST` JSON `{fn, args}` ke `KWHKU_CONFIG.API_URL`), tetapi menonaktifkan UI token prabayar (`renderTokens()` kosong, `const tk=false`).
- `index.html` (diperbarui pada commit `6349dfe`) adalah portal dashboard UI baru berbasis Tailwind yang saat ini masih memakai data simulasi lokal (`accountsDatabase`, `liveSimEnabled`) dan belum terhubung ke backend API maupun `app.js`.

---

## 2. Inventaris Komponen Backend Lama (`Code.gs`)

### 2.1 Entrypoint HTTP
1. **`doGet(e)`** (`Code.gs:46-54`): Mengembalikan status layanan JSON (`?health=1` memeriksa apakah `SPREADSHEET_ID` sudah dikonfigurasi).
2. **`doPost(e)`** (`Code.gs:591-690`): Router tunggal untuk semua request masuk dengan urutan prioritas:
   - **Telegram Webhook** (`body.update_id !== undefined && body.message`): verifikasi query parameter `?kwhku_secret=...`, deduplikasi `KWHKU_TELEGRAM_LAST_UPDATE` di bawah `LockService.getUserLock()`.
   - **`body.fn === 'getDeviceConfig'`** → `getDeviceAlarmConfig_(body)`
   - **`body.fn === 'getLcdDashboard'`** → `getDeviceLcdDashboard_(body)`
   - **`body.relayAction`** (`poll` | `ack` | `status`) → `relayDeviceApi_(body)`
   - **`body.fn`** → `handleApi_(body)` (RPC dashboard web)
   - **Default POST (tanpa `fn`/`relayAction`/`update_id`)** → Telemetry ingestion dari ESP32 (`Data_Listrik` + `Data_Suhu` + `Data_Perangkat` + evaluasi alarm Telegram).

### 2.2 Struktur Penyimpanan Google Sheets (16 Sheet)
Dari `SHEETS` (`Code.gs:31-44`) dan `RELAY_SHEETS_` (`Code.gs:693`):
1. `Pelanggan`: `customerId, name, meterId, mode, tariffRpPerKwh, powerVa, tokenBalanceRp, monthlyTargetRp, active, createdAt`
2. `Data_Listrik`: kolom A–K (`timestamp, customerId, meterId, voltageV, currentA, powerW, energyKwh, frequencyHz, powerFactor, source, receivedAt`) + kolom L–Q (`rawVoltageV..rawPowerFactor`) yang menyimpan nilai mentah presisi penuh sementara kolom D–I memakai formula `=TRUNC(..., 2)`.
3. `Data_Suhu`: `timestamp, customerId, meterId, temperatureC, humidityPct, receivedAt`
4. `Users`: `username, pin, role, customerId, active`
5. `Pengaturan`: `key, value` (didefinisikan di `SHEETS.settings`, tetapi belum dipakai oleh handler API mana pun di `Code.gs`).
6. `Token`: `createdAt, customerId, amountRp, balanceAfterRp, note, createdBy, tokenCode`
7. `Data_Perangkat`: `customerId, meterId, status, lastReceivedAt, lastStatusChangeAt, updatedAt`
8. `Log_Koneksi`: `timestamp, customerId, meterId, status, lastReceivedAt, details`
9. `Log_Gangguan`: `timestamp, customerId, meterId, eventType, severity, message, resolvedAt`
10. `Pengajuan_Daya`: `requestId, createdAt, customerId, currentPowerVa, requestedPowerVa, reason, status, reviewedAt, reviewedBy, tariffRpPerKwh`
11. `Periode_Reset`: `customerId, resetAt, baselineEnergyKwh, createdAt`
12. `Konfigurasi_Alarm`: 28 kolom (master switch, offline switch, buzzer, 10 flag parameter, 10 threshold, reminder, metadata update).
13. `Perintah_Relay`: `commandId, customerId, meterId, mode, desiredState, reason, createdAt, createdBy, status, ackAt, actualState, detail`
14. `Log_Relay`: `timestamp, customerId, meterId, event, state, reason, source, detail`
15. `Status_Relay`: `customerId, meterId, outputState, reason, lastReportedAt, decisionState, decisionReason, voltageV..humidityPct`
16. `Konfigurasi_Relay`: 19 kolom (enabled, mode, 10 flag interlock, `maxCurrentA`, `maxTemperatureC`, `autoRecover`, `recoverStableSeconds`, metadata update).

### 2.3 Penyimpanan State di `PropertiesService` & `CacheService`
- `PropertiesService` (Script Properties):
  - `SPREADSHEET_ID`, `DEVICE_API_KEY`, `ADMIN_PIN`, `DEFAULT_TARIFF_RP_PER_KWH`
  - `PIN_SALT` (satu salt global untuk semua hash PIN SHA-256)
  - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_CHAT_IDS`, `KWHKU_TELEGRAM_WEBHOOK_SECRET`, `KWHKU_TELEGRAM_LAST_UPDATE`
  - `KWHKU_TELEGRAM_LINKS` (JSON map `chatId -> {customerId, username, telegramUsername, linkedAt}`)
  - `KWHKU_TG_CODE_<6digit>` (kode link sementara, TTL 10 menit dicek saat `/link`)
  - `KWHKU_ALARM_STATE_<customerId>` (state aktif 10 parameter alarm + `lastReminderAt`)
- `CacheService` (Script Cache):
  - `kwhku_session_<token>` (TTL 21.600 detik / 6 jam)
  - `kwhku_login_attempts_<base64_username>` (rate limit: maksimal 5 gagal dalam 900 detik / 15 menit)
  - `kwhku_temp_alert_*` (hanya dipakai di fungsi dead-code `evaluateTemperatureTelegramAlert_`).

---

## 3. Verifikasi Status Fungsi: Aktif vs Legacy/Dead Code vs Celah

### 3.1 Fungsi yang Benar-Benar Aktif dan Dipanggil
- **Website RPC (`handleApi_`)**: 21 operasi terdaftar (`login`, `getDashboard`, `getMonitoring`, `getAlarmConfig`, `saveAlarmConfig`, `getRelayStatus`, `getRelayHistory`, `saveRelayConfig`, `setRelayCommand`, `getTelegramLinkStatus`, `createTelegramLinkCode`, `unlinkTelegram`, `getHistory`, `getTokens`, `adminCreateCustomer`, `adminUpdateCustomer`, `getPowerRequests`, `submitPowerRequest`, `reviewPowerRequest`, `resetCustomerData`, `resetCalculationPeriod`, `adminAddTokenBalance` — total 22 `case` di `switch(body.fn)` pada `Code.gs:1547-1570`).
- **Firmware ESP32 (`kWhKu_ESP32_Relay_Prototype.ino`)**: memanggil 4 jalur di `doPost`:
  1. Telemetry upload (interval `60000 ms`, `uploadReading()`).
  2. `fn: "getLcdDashboard"` (interval `30000 ms`, `fetchDashboardSnapshot()`).
  3. `relayAction: "poll"` (interval `1500 ms`, `pollRelayServer()`).
  4. `relayAction: "ack"` dan `relayAction: "status"` (heartbeat `4000 ms` + on-change, `acknowledgeRelayCommand()` & `reportRelayStatusIfNeeded()`).
  - Catatan penting: `fn: "getDeviceConfig"` ada di `Code.gs:603`, tetapi **ESP32 saat ini mengambil `relayConfig` + threshold dari respons `relayAction: "poll"`**, bukan memanggil `getDeviceConfig` secara terpisah.

### 3.2 Fungsi Tidak Terpakai / Legacy / Inkonsistensi
1. **`evaluateTemperatureTelegramAlert_(reading)`** (`Code.gs:1250-1300`): **Dead code** — tidak pernah dipanggil di mana pun; digantikan oleh `evaluateMultiParameterTelegramAlert_(r)` (`Code.gs:1714-1772`) yang mendukung 10 parameter dan hysteresis seragam dengan firmware.
2. **`SHEETS.settings` (`Pengaturan`)**: didefinisikan di `Code.gs:36`, tetapi tidak ada endpoint `getSettings`/`saveSettings` yang menggunakannya.
3. **Mode `PRABAYAR` dan `Token`**: `Code.gs` masih memiliki `getTokens`, `adminAddTokenBalance`, dan kalkulasi `estimatedDaysLeft` di `getDashboard`. Namun `app.js` sudah menonaktifkan UI token (`renderTokens(){}`, modal pembuatan pelanggan di-hardcode `mode: 'PASCABAYAR'`), dan `getMonitoring` / `checkDeviceStatuses` memfilter `mode === 'PASCABAYAR'` saja! Ini menyebabkan perangkat `PRABAYAR` tidak pernah masuk watchdog offline maupun halaman Monitoring Teknis.
4. **Hapus riwayat vs Reset periode**: `resetCustomerData` (`Code.gs:371-381`) menghapus baris fisik di `Data_Listrik`, sedangkan `resetCalculationPeriod` (`Code.gs:191-222`) membuat anchor non-destruktif di `Periode_Reset`. Pada arsitektur baru, penghapusan raw telemetry oleh user tidak disarankan; baseline periodik adalah metode yang aman.
5. **Tidak ada entitas `Locations` dan `Anomalies`**:
   - `Code.gs` tidak memiliki konsep `Location` (hanya `customerId` + `meterId`). Kebutuhan `locations` muncul pada portal UI baru (`index.html`: kategori properti `Kamar Kost`, `Rumah Tangga`, `UMKM & Bisnis`, `Gedung & Kampus`) dan target arsitektur proyek.
   - `Code.gs` tidak memiliki layanan `anomalies` (hanya `Log_Gangguan` untuk `INVALID_MEASUREMENT`, `ENERGY_COUNTER_DROP`, `CONNECTION_LOST`, `CONNECTION_RESTORED`).

---

## 4. Audit Domain Bisnis & Keamanan

### 4.1 Autentikasi & Otorisasi
- **User Auth**: Menggunakan `username` + `pin` (min 4, max 128 karakter). Hash menggunakan `SHA-256(global_salt + '|' + pin)`, dengan fallback membandingkan plaintext PIN untuk migrasi otomatis. Token sesi adalah dua UUID digabung, disimpan di `CacheService` (6 jam), dikirim di dalam body JSON (`args[0]`), bukan header `Authorization: Bearer`.
- **Kelemahan**: Tidak ada per-user salt (bcrypt/argon2), tidak ada refresh token/revocation list yang persisten di DB, tidak ada RBAC granular (hanya string `ADMIN` vs `PELANGGAN`), dan `CacheService` dapat ter-evict sebelum 6 jam.
- **Device Auth**: Menggunakan satu secret global `DEVICE_API_KEY` yang dicek dengan `safeEqual_` (constant-time comparison). Jika satu ESP32 bocor, seluruh perangkat terdampak.
- **Kredensial di repo**: `config.js` dan `firmware/kWhKu_ESP32_Relay_Prototype.ino` menyimpan URL deployment Apps Script secara langsung (`https://script.google.com/macros/s/.../exec`), sementara `index.html` baru menyimpan password demo plaintext di JS client.

### 4.2 Telemetry, Presisi, dan Kalkulasi Energi & Biaya
- **Validasi range di `Code.gs:620-625`**:
  - `energyKwh`: `[0, 1e9]` (wajib finite)
  - `voltageV`: `[0, 300]`
  - `currentA`: `[0, 1000]`
  - `powerW`: `[0, 1e7]`
  - `frequencyHz`: `[0, 1000]`
  - `powerFactor`: `[0, 1]`
  - `temperatureC`: `[0, 50]` dan `humidityPct`: `[0, 100]` (hanya disimpan jika keduanya valid; kegagalan DHT11 tidak menolak data PZEM).
- **Perhitungan energi (`Code.gs:1133-1193` & `1584-1606`)**:
  - Menggunakan data mentah (`L:Q`), bukan nilai `TRUNC(..., 2)`.
  - **`readingsForCalculation_()`**: jika ada `Periode_Reset`, membaca data setelah `resetAt` dan menyisipkan titik jangkar sintetis `{timestamp: resetAt, energyKwh: baselineEnergyKwh}`.
  - **`energySeriesWithResetOffsets_()`**: jika counter kumulatif turun (`raw < previousRaw`), menambahkan `previousRaw` ke `offset` sehingga segmen reset counter tetap kontinu.
  - **`ENERGY_MAX_GAP_MS_ = 300.000` (5 menit)**: interval antar pembacaan > 5 menit dianggap gap dan **tidak diinterpolasi** menjadi konsumsi.
  - **`dailyUsage_()`**: memecah interval yang melewati tengah malam (`Asia/Jakarta`) secara proporsional per hari kalender (maks 62 hari terakhir).
  - **`estimateDailyCost_()`**: menggunakan jendela 24 jam terakhir dari timestamp sampel terbaru, hanya mengembalikan nilai > 0 jika sampel terbaru ≤ 5 menit dari sekarang dan total durasi interval valid ≥ 18 jam (`DAILY_COST_MIN_COVERAGE_MS_`).
  - **Tarif**: `customer.tariffRpPerKwh` (fallback `1500`). Golongan tarif di frontend/backend: 450 VA (`415`), 900 VA Subsidi (`605`), 900 VA RTM (`1352`), 1300/2200 VA (`1444.70`), ≥3500 VA (`1699.53`).

### 4.3 Alarm, Threshold, Relay Control & Telegram
- **10 Parameter Alarm + Hysteresis** (`Code.gs:1731-1742` & `firmware:748-759`):
  - `voltage_low`: `< minVoltageV`, pulih `>= minVoltageV + 2`
  - `voltage_high`: `> maxVoltageV`, pulih `<= maxVoltageV - 2`
  - `current_high`: `> maxCurrentA`, pulih `<= maxCurrentA * 0.95`
  - `power_high`: `> maxPowerW`, pulih `<= maxPowerW * 0.95`
  - `frequency_low`: `< minFrequencyHz`, pulih `>= minFrequencyHz + 0.1`
  - `frequency_high`: `> maxFrequencyHz`, pulih `<= maxFrequencyHz - 0.1`
  - `pf_low`: `< minPowerFactor`, pulih `>= minPowerFactor + 0.03`
  - `temperature_high`: `> maxTemperatureC`, pulih `<= maxTemperatureC - 1`
  - `humidity_low`: `< minHumidityPct`, pulih `>= minHumidityPct + 2`
  - `humidity_high`: `> maxHumidityPct`, pulih `<= maxHumidityPct - 2`
- **Sinkronisasi dua arah**: mengubah flag alarm di `saveAlarmConfig` atau `saveRelayConfig` menyinkronkan 10 flag interlock relay pada kedua tabel/sheet (`syncRelayAlarmFlags_`), sementara `alarmEnabled` tetap menjadi master switch notifikasi Telegram saja.
- **State Machine Relay**:
  - `mode`: `MANUAL` | `AUTO`; command mode `MANUAL` (`ON`/`OFF`) atau `AUTO_RESET` (`ON` ketika `mode=AUTO` & `autoRecover=false`).
  - `recoverStableSeconds`: integer `10..600` (default `60`).
  - `PENDING` command kedaluwarsa setelah `120` detik (`EXPIRED`).
  - Hanya 1 command `PENDING` per perangkat pada satu waktu (kecuali perintah `OFF` dari Telegram yang dapat menandai `ON`/`RESET` sebelumnya sebagai `SUPERSEDED`).
  - Status relay dianggap `fresh` hanya jika heartbeat terakhir berumur `<= 15` detik; lebih dari 15 detik ditandai `STALE` (berbeda dengan status `ONLINE` dashboard yang memakai batas `3` menit dari pembacaan listrik terakhir).
  - `ack` memverifikasi `outputState === desiredState`; jika berbeda, command ditandai `FAILED` dan dicatat sebagai `COMMAND_STATE_MISMATCH`.

### 4.4 Performa & Skalabilitas Google Sheets
- Setiap `getDashboard` membaca seluruh `Pelanggan` dan seluruh `Data_Listrik` ke memori V8 Apps Script lalu menyortirnya.
- `doPost` menggunakan `LockService.getScriptLock()` hingga 10 detik dan memanggil `compactReadingRowsIfNeeded_()` yang memindai seluruh `Data_Listrik` pada setiap upload ESP32.
- Batas sel Google Sheets (10 juta sel) dan kuota Apps Script (6 menit/eksekusi, batas trigger) membuat migrasi ke **FastAPI + InfluxDB 2 OSS + PostgreSQL** mutlak diperlukan.
