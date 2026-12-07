#pragma once

// Salin file ini menjadi "secrets.h" di folder yang sama dan isi nilai sebenarnya.
// JANGAN PERNAH commit secrets.h, password Wi-Fi, atau DEVICE_API_KEY ke repository.
// JANGAN PERNAH menanam credential database (PostgreSQL) atau token InfluxDB di firmware.

static const char* WIFI_SSID = "YOUR_WIFI_SSID";
static const char* WIFI_PASSWORD = "YOUR_WIFI_PASSWORD";

// Password OTA minimal 8 karakter (jangan samakan dengan password Wi-Fi).
static const char* OTA_PASSWORD = "CHANGE_THIS_OTA_PASSWORD";
static const char* OTA_HOSTNAME = "kWhKu-ESP32-001";

// Base URL backend FastAPI tanpa trailing slash, contoh:
// - LAN testing: "http://192.168.1.100:8000"
// - Production HTTPS: "https://api.kwh-ku.id"
static const char* API_BASE_URL = "http://192.168.1.100:8000";

// Device API key yang cocok dengan PostgreSQL devices.api_key_hash atau DEVICE_GLOBAL_API_KEY.
static const char* DEVICE_API_KEY = "YOUR_DEVICE_API_KEY";
static const char* CUSTOMER_ID = "PLG-001";
static const char* DEVICE_ID = "ESP32-001";

// Opsional untuk HTTPS produksi: tempel Root CA PEM server API di sini.
// Biarkan nullptr jika menggunakan HTTP pada jaringan lokal terisolasi.
static const char* API_ROOT_CA_PEM = nullptr;
