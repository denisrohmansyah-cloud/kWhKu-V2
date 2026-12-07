# FIRMWARE AUDIT — ESP32 kWh-Ku

Tanggal Audit: 2026-12-07  
Target Audit: `firmware/kWhKu_ESP32_Relay_Prototype.ino` (1.048 baris) dan `firmware/README_Relay_Prototype.md` (116 baris)  
Branch: `feature/iot-analytics`

---

## 1. Ringkasan Eksekutif

Firmware saat ini (`kWhKu_ESP32_Relay_Prototype.ino`) sudah mengimplementasikan akuisisi sensor PZEM-004T v4 dan DHT11, tampilan LCD1602 I2C, OTA update (`ArduinoOTA`), kendali relay CH1 berbasis state machine lokal (`MANUAL` / `AUTO` dengan hysteresis & interlock fail-safe), serta komunikasi HTTPS ke Google Apps Script (`/exec`).

Namun integrasi cloud lama masih bergantung pada **Google Apps Script Web App**, yang mengharuskan ESP32 mengikuti redirect HTTP 302 hingga 5 hop (`script.google.com` → `script.googleusercontent.com`), tidak memiliki antrean/buffer saat koneksi terputus, mengirim `timestamp` kosong, memakai `WiFiClientSecure.setInsecure()`, serta menyertakan URL deployment Apps Script secara langsung di source code.

---

## 2. Inventaris Hardware & Pin Mapping

Dari `firmware/kWhKu_ESP32_Relay_Prototype.ino:17-25, 56-61`:

| Komponen | Board / Protokol | Pin ESP32 DevKit V1 | Catatan Konfigurasi |
|---|---|---|---|
| **MCU** | ESP32 DevKit V1 | — | Wi-Fi STA, `Serial` 115200 bps |
| **PZEM-004T v4** | UART2 / Modbus RTU (9600 bps, addr `0xF8`) | `GPIO16` (RX2 ← TX), `GPIO17` (TX2 → RX) | Pembacaan native register `0x04` (10 register mulai `0x0000`) + verifikasi CRC16 |
| **DHT11** | Single-wire digital | `GPIO4` | `DHT_TYPE = DHT11`, validasi `0..50 °C` dan `0..100 %` |
| **LCD 16x2** | I2C (`Wire`) | `GPIO21` (SDA), `GPIO22` (SCL) | Alamat default `0x27` (alternatif `0x3F`), 6 halaman bergantian tiap 2,5 detik |
| **Relay CH1** | GPIO Digital Output | `GPIO25` (IN1) | `RELAY_ACTIVE_LOW = true`, `ENABLE_RELAY_OUTPUT = true`, IN2 tidak dipakai, tanpa buzzer |

**Catatan Keselamatan Hardware (`README_Relay_Prototype.md:5, 74-76` & `ALGORITMA_FINAL_KWHKU.md:30-31`)**:
- Header firmware dan README memperingatkan bahwa relay CH1 adalah prototipe beban DC tegangan ekstra-rendah dan **bukan pengganti MCB/fuse/proteksi listrik bersertifikat**.
- Pin mapping, polaritas `RELAY_ACTIVE_LOW`, dan logika boot `safeRelayStartup()` (preload `OFF` sebelum `pinMode(..., OUTPUT)`) **wajib dipertahankan**.

---

## 3. Library yang Digunakan

Dari `firmware/kWhKu_ESP32_Relay_Prototype.ino:30-39`:
- Core ESP32 Arduino: `WiFi.h`, `ArduinoOTA.h`, `HTTPClient.h`, `WiFiClientSecure.h`, `HardwareSerial.h`, `Wire.h`
- Eksternal:
  - `DHT sensor library` by Adafruit (`DHT.h`)
  - `LiquidCrystal_I2C` (`LiquidCrystal_I2C.h`)
  - `ArduinoJson` v6/v7 (`ArduinoJson.h`)
- Catatan: PZEM-004T dibaca langsung via `HardwareSerial PZEMSerial(2)` + fungsi `pzemCRC16()` dan `readPZEMModbus()`, sehingga tidak bergantung pada library eksternal PZEM004Tv30 di kode `.ino` aktif (meski README menyebutnya).

---

## 4. Audit Komunikasi, Interval & Payload Lama

### 4.1 Mekanisme Koneksi Wi-Fi & OTA
- **Wi-Fi (`connectWiFiNonBlocking`)**: non-blocking dengan timeout asosiasi `20.000 ms` (`WIFI_CONNECT_TIMEOUT_MS`) dan jeda retry `15.000 ms` (`WIFI_RETRY_INTERVAL_MS`). Tidak memblokir evaluasi lokal relay/sensor saat Wi-Fi mati.
- **OTA (`ArduinoOTA`)**: aktif setelah Wi-Fi terhubung jika `OTA_PASSWORD` >= 8 karakter dan bukan placeholder; memaksa relay `OFF` (`OTA_UPDATE_IN_PROGRESS`) saat update dimulai.

### 4.2 Transport HTTP Apps Script (`postJson`)
- Mengirim `POST` JSON ke `APPS_SCRIPT_URL`, lalu menangani redirect `301/302/303/307/308` hingga 5 hop (`sendPost = false` untuk hop `GET`).
- **Masalah**:
  1. Overhead TLS handshake berulang (`setReuse(false)`, hingga 2–5 koneksi TLS per request).
  2. `secureClient.setInsecure()` menonaktifkan verifikasi sertifikat TLS.
  3. Tidak ada *exponential backoff* untuk kegagalan HTTP (hanya menunggu siklus interval berikutnya).
  4. Tidak ada buffer offline: jika upload telemetry (`60 detik`) gagal karena Wi-Fi/server putus, pembacaan tersebut hilang.
  5. `timestamp` dikirim string kosong (`""`), sehingga saat offline/retry tidak mencerminkan waktu akuisisi sensor sebenarnya.

### 4.3 Interval Operasional Aktif (`kWhKu_ESP32_Relay_Prototype.ino:63-69, 161`)
| Tugas | Interval | Keterangan |
|---|---|---|
| `readSensors()` + `evaluateAutomaticRelay()` | `2.500 ms` | Evaluasi lokal terus berjalan meski offline |
| `pollRelayServer()` | `1.500 ms` | Mengambil `relayConfig` dan command `PENDING` |
| `reportRelayStatusIfNeeded()` | `4.000 ms` (atau on-change) | Heartbeat `outputState`, `decisionState`, dan snapshot sensor |
| `fetchDashboardSnapshot()` | `30.000 ms` | Sinkronisasi data bulanan & tarif untuk LCD |
| `uploadReading()` | `60.000 ms` | Kirim telemetry listrik + DHT11 ke cloud |
| `updateLcd()` | `2.500 ms` | Rotasi 6 halaman LCD1602 |

---

## 5. Audit Logika Keselamatan & Error Handling

1. **Startup & Fail-Safe**: `safeRelayStartup()` memaksa GPIO25 ke level OFF saat boot; `relayConfigValid` default `false` dan `autoTripLatched` default `true`. Output tidak pernah ON sebelum konfigurasi diterima dan validasi sensor lolos.
2. **Validasi Sensor Independen**:
   - `electricalDataValid` mengecek panjang frame Modbus (`25` byte), header `0xF8 0x04 0x14`, CRC16, finite float, dan rentang non-negatif (`PF <= 1`).
   - `temperatureDataValid` mengecek finite + `0 <= T <= 50` dan `0 <= H <= 100`. Kegagalan DHT11 tidak membatalkan pengiriman data PZEM (`uploadReading` tetap jalan jika `electricalDataValid == true`), kecuali jika parameter suhu/kelembapan diaktifkan sebagai interlock relay.
3. **Hysteresis 10 Parameter (`evaluateSelectedRelayAlarms`)**: sudah diselaraskan dengan backend (tegangan `±2V`, arus/daya `*0.95`, frekuensi `±0.1Hz`, PF `+0.03`, suhu `-1°C`, kelembapan `±2%`).
4. **Celah Keamanan**:
   - `APPS_SCRIPT_URL` terisi URL deployment aktual di baris 47 `kWhKu_ESP32_Relay_Prototype.ino`.
   - Autentikasi perangkat dikirim di body JSON (`apiKey`) bukan HTTP header `X-Device-Key`.
