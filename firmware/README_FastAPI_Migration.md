# Firmware ESP32 kWh-Ku — Migrasi ke FastAPI REST

Folder `firmware/kWhKu_ESP32_FastAPI/` berisi firmware yang dimigrasikan dari Google Apps Script ke backend FastAPI.

## 1. Perbedaan Utama dari Firmware Lama (`kWhKu_ESP32_Relay_Prototype.ino`)

- Komunikasi langsung ke endpoint REST FastAPI (`POST /api/v1/telemetry`, `/api/v1/telemetry/lcd-dashboard`, `/api/v1/relay/device/poll|ack|status`) tanpa loop redirect 302 Apps Script.
- Autentikasi perangkat menggunakan header `X-Device-Key` (rahasia diletakkan di `secrets.h`, bukan di source code utama).
- Sinkronisasi waktu NTP (`pool.ntp.org`) untuk mengirim `timestamp` ISO-8601 UTC yang konsisten.
- **Ring Buffer Offline (`OfflineTelemetryQueue<20>`)**: menyimpan pembacaan sensor di RAM ketika Wi-Fi/server terputus dan mengirimkannya bertahap saat koneksi pulih.
- **Exponential Backoff**: mencegah spam request ke server saat gangguan jaringan (`5s -> 10s -> ... -> 120s`).
- Seluruh pin mapping (`GPIO16/17` PZEM, `GPIO4` DHT11, `GPIO21/22` LCD, `GPIO25` Relay CH1) dan logika keselamatan interlock lokal dipertahankan utuh.

## 2. Cara Konfigurasi & Build (Arduino IDE / PlatformIO)

1. Salin `firmware/kWhKu_ESP32_FastAPI/secrets.example.h` menjadi `firmware/kWhKu_ESP32_FastAPI/secrets.h`.
2. Isi `WIFI_SSID`, `WIFI_PASSWORD`, `OTA_PASSWORD`, `API_BASE_URL`, `DEVICE_API_KEY`, `CUSTOMER_ID`, `DEVICE_ID` (dan `API_ROOT_CA_PEM` bila memakai HTTPS).
3. Buka `firmware/kWhKu_ESP32_FastAPI/kWhKu_ESP32_FastAPI.ino` di Arduino IDE, pilih board **ESP32 Dev Module**, pastikan library terpasang (`DHT sensor library`, `LiquidCrystal_I2C`, `ArduinoJson`), lalu Verify/Compile.

## 3. Pengujian Logika C++ di Host (Tanpa Hardware)

```bash
g++ -std=c++17 -Wall -Wextra -Ifirmware/kWhKu_ESP32_FastAPI firmware/tests/test_firmware_logic.cpp -o /tmp/test_fw && /tmp/test_fw
```
