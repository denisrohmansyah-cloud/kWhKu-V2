/*
 * kWh-Ku — ESP32 + PZEM004T v4 + DHT11 + LCD1602 + Relay CH1 (FastAPI REST Client)
 *
 * WARNING:
 * - Relay CH1 is for an isolated extra-low-voltage DC prototype load ONLY.
 * - Do not connect this relay PCB to the room mains circuit.
 * - This firmware is NOT a certified electrical protection controller (not a substitute for MCB/fuse).
 * - Keep independent fuse/overcurrent protection in the test circuit.
 *
 * Pin map (unchanged from validated hardware prototype):
 *   PZEM TX -> GPIO16 (ESP32 RX2)
 *   PZEM RX -> GPIO17 (ESP32 TX2)
 *   DHT11 DATA -> GPIO4
 *   LCD SDA -> GPIO21, SCL -> GPIO22
 *   Relay module IN1 -> GPIO25
 */

#include <WiFi.h>
#include <ArduinoOTA.h>
#include <HTTPClient.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>
#include <ArduinoJson.h>
#include <HardwareSerial.h>
#include <DHT.h>
#include <Wire.h>
#include <LiquidCrystal_I2C.h>
#include <time.h>
#include <math.h>

#include "telemetry_logic.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

// ---------------- HARDWARE & TIMING CONFIGURATION ----------------
static const bool RELAY_ACTIVE_LOW = true;
static const bool ENABLE_RELAY_OUTPUT = true;
static const uint8_t RELAY_PIN = 25;
static const uint8_t DHT_PIN = 4;
static const uint8_t DHT_TYPE = DHT11;
static const uint8_t LCD_ADDRESS = 0x27;

static const uint32_t SENSOR_INTERVAL_MS = 2500;
static const uint32_t READING_UPLOAD_INTERVAL_MS = 60000;
static const uint32_t RELAY_POLL_INTERVAL_MS = 1500;
static const uint32_t RELAY_HEARTBEAT_INTERVAL_MS = 4000;
static const uint32_t DASHBOARD_SYNC_INTERVAL_MS = 30000;
static const uint32_t WIFI_RETRY_INTERVAL_MS = 15000;
static const uint32_t WIFI_CONNECT_TIMEOUT_MS = 20000;
static const uint32_t LCD_PAGE_INTERVAL_MS = 2500;
static const uint32_t HTTP_TIMEOUT_MS = 8000;

static const size_t OFFLINE_QUEUE_CAPACITY = 20;

// ---------------- DEVICES ----------------
HardwareSerial PZEMSerial(2);
static const uint8_t PZEM_ADDRESS = 0xF8;
static const uint32_t PZEM_BAUD_RATE = 9600;
static const uint32_t PZEM_RESPONSE_TIMEOUT_MS = 500;

DHT dht(DHT_PIN, DHT_TYPE);
LiquidCrystal_I2C lcd(LCD_ADDRESS, 16, 2);

// ---------------- SENSOR & NETWORK STATE ----------------
float voltageV = NAN;
float currentA = NAN;
float powerW = NAN;
float energyKwh = NAN;
float frequencyHz = NAN;
float powerFactor = NAN;
float temperatureC = NAN;
float humidityPct = NAN;

bool electricalDataValid = false;
bool temperatureDataValid = false;
bool ntpSynced = false;

uint32_t lastSensorReadMs = 0;
uint32_t lastReadingUploadMs = 0;
uint32_t lastRelayPollMs = 0;
uint32_t lastRelayStatusReportMs = 0;
uint32_t lastWifiAttemptMs = 0;
uint32_t lastLcdPageMs = 0;
uint32_t lastDashboardSyncMs = 0;
uint8_t lcdPage = 0;

bool wifiConnectionInProgress = false;
bool otaStarted = false;
uint32_t wifiConnectStartedMs = 0;

kwhku::OfflineTelemetryQueue<OFFLINE_QUEUE_CAPACITY> offlineQueue;
kwhku::ExponentialBackoff telemetryBackoff(5000, 120000);
kwhku::ExponentialBackoff relayPollBackoff(2000, 30000);

// Dashboard snapshot for LCD
bool dashboardDataValid = false;
bool dashboardOnline = false;
bool dashboardTemperatureValid = false;
float dashboardVoltageV = NAN, dashboardCurrentA = NAN, dashboardPowerW = NAN;
float dashboardPowerFactor = NAN, dashboardFrequencyHz = NAN;
float dashboardEnergyMonthKwh = NAN, dashboardCostMonthRp = NAN;
float dashboardTariffRpPerKwh = NAN, dashboardTemperatureC = NAN, dashboardHumidityPct = NAN;

// ---------------- RELAY CONFIG & STATE MACHINE ----------------
struct RelayConfig {
  bool enabled = false;
  String mode = "MANUAL";
  kwhku::RelayThresholds thresholds;
  bool autoRecover = true;
  uint16_t recoverStableSeconds = 60;
};

RelayConfig relayConfig;
bool relayConfigValid = false;
bool relayActualOn = false;
String relayDecisionState = "UNKNOWN";
String relayDecisionReason = "MENUNGGU_DATA_PZEM";
String manualRequestedState = "OFF";
bool autoTripLatched = true;
uint16_t relayAlarmLatchMask = 0;
uint32_t normalSinceMs = 0;
String relayReason = "BOOT_SAFE_OFF";
String lastProcessedCommandId = "";
String lastProcessedCommandDetail = "";
bool relayStatusNeedsReport = true;

// ---------------- PZEM MODBUS READER ----------------
uint16_t pzemCRC16(const uint8_t* data, size_t length) {
  uint16_t crc = 0xFFFF;
  for (size_t i = 0; i < length; i++) {
    crc ^= data[i];
    for (uint8_t bit = 0; bit < 8; bit++) {
      crc = (crc & 1) ? (crc >> 1) ^ 0xA001 : (crc >> 1);
    }
  }
  return crc;
}

bool readPZEMModbus(float& voltage, float& current, float& power,
                    float& energy, float& frequency, float& powerFactorOut) {
  uint8_t request[8] = {PZEM_ADDRESS, 0x04, 0x00, 0x00, 0x00, 0x0A, 0, 0};
  const uint16_t crc = pzemCRC16(request, 6);
  request[6] = static_cast<uint8_t>(crc);
  request[7] = static_cast<uint8_t>(crc >> 8);

  while (PZEMSerial.available() > 0) PZEMSerial.read();
  PZEMSerial.write(request, sizeof(request));
  PZEMSerial.flush();

  uint8_t response[25];
  size_t received = 0;
  const uint32_t started = millis();
  while (received < sizeof(response) &&
         static_cast<uint32_t>(millis() - started) < PZEM_RESPONSE_TIMEOUT_MS) {
    while (PZEMSerial.available() > 0 && received < sizeof(response)) {
      response[received++] = static_cast<uint8_t>(PZEMSerial.read());
    }
    if (received < sizeof(response)) yield();
  }

  if (received != sizeof(response) || response[0] != PZEM_ADDRESS ||
      response[1] != 0x04 || response[2] != 0x14) {
    return false;
  }

  const uint16_t receivedCrc = static_cast<uint16_t>(response[23]) |
                               (static_cast<uint16_t>(response[24]) << 8);
  if (pzemCRC16(response, 23) != receivedCrc) return false;

  const uint16_t voltageRaw = (uint16_t(response[3]) << 8) | response[4];
  const uint32_t currentRaw = (uint32_t(response[8]) << 24) |
                              (uint32_t(response[7]) << 16) |
                              (uint32_t(response[5]) << 8) | response[6];
  const uint32_t powerRaw = (uint32_t(response[12]) << 24) |
                            (uint32_t(response[11]) << 16) |
                            (uint32_t(response[9]) << 8) | response[10];
  const uint32_t energyRaw = (uint32_t(response[16]) << 24) |
                             (uint32_t(response[15]) << 16) |
                             (uint32_t(response[13]) << 8) | response[14];
  const uint16_t frequencyRaw = (uint16_t(response[17]) << 8) | response[18];
  const uint16_t pfRaw = (uint16_t(response[19]) << 8) | response[20];

  voltage = voltageRaw / 10.0f;
  current = currentRaw / 1000.0f;
  power = powerRaw / 10.0f;
  energy = energyRaw / 1000.0f;
  frequency = frequencyRaw / 10.0f;
  powerFactorOut = pfRaw / 100.0f;

  kwhku::TelemetrySample check{};
  check.voltageV = voltage;
  check.currentA = current;
  check.powerW = power;
  check.energyKwh = energy;
  check.frequencyHz = frequency;
  check.powerFactor = powerFactorOut;
  return kwhku::isValidElectricalSample(check);
}

// ---------------- RELAY GPIO FAIL-SAFE ----------------
String boolText(bool value) { return value ? "ON" : "OFF"; }

void setRelayOutput(bool on, const String& reason) {
  if (!ENABLE_RELAY_OUTPUT || !relayConfigValid || !relayConfig.enabled) on = false;

  const String effectiveReason = !ENABLE_RELAY_OUTPUT
    ? "RELAY_OUTPUT_DISABLED_IN_FIRMWARE"
    : (!relayConfigValid ? "RELAY_CONFIG_NOT_VALID" :
       (!relayConfig.enabled ? "RELAY_CONTROL_DISABLED" : reason));
  const bool changed = (relayActualOn != on) || (relayReason != effectiveReason);
  relayActualOn = on;
  relayReason = effectiveReason;

  const uint8_t onLevel = RELAY_ACTIVE_LOW ? LOW : HIGH;
  const uint8_t offLevel = RELAY_ACTIVE_LOW ? HIGH : LOW;
  digitalWrite(RELAY_PIN, on ? onLevel : offLevel);

  if (changed) {
    relayStatusNeedsReport = true;
    Serial.printf("[RELAY] %s | %s\n", boolText(relayActualOn).c_str(), relayReason.c_str());
  }
}

void safeRelayStartup() {
  const uint8_t offLevel = RELAY_ACTIVE_LOW ? HIGH : LOW;
  digitalWrite(RELAY_PIN, offLevel);
  pinMode(RELAY_PIN, OUTPUT);
  digitalWrite(RELAY_PIN, offLevel);
  relayActualOn = false;
  relayReason = "BOOT_SAFE_OFF";
  relayStatusNeedsReport = true;
}

void setRelayDecision(const String& state, const String& reason) {
  if (relayDecisionState != state || relayDecisionReason != reason) {
    relayDecisionState = state;
    relayDecisionReason = reason;
    relayStatusNeedsReport = true;
    Serial.printf("[RELAY DECISION] %s | %s\n", state.c_str(), reason.c_str());
  }
}

// ---------------- TIME & WI-FI ----------------
void syncNtpIfNeeded() {
  if (WiFi.status() != WL_CONNECTED || ntpSynced) return;
  configTime(0, 0, "pool.ntp.org", "time.nist.gov");
  struct tm timeinfo;
  if (getLocalTime(&timeinfo, 250)) {
    if (timeinfo.tm_year + 1900 >= 2024) {
      ntpSynced = true;
      Serial.println("[NTP] UTC time synchronized.");
    }
  }
}

void currentUtcIso8601(char* out, size_t outLen) {
  if (!out || outLen == 0) return;
  out[0] = '\0';
  struct tm timeinfo;
  if (getLocalTime(&timeinfo, 20) && (timeinfo.tm_year + 1900 >= 2024)) {
    ntpSynced = true;
    kwhku::formatIso8601Utc(
        timeinfo.tm_year + 1900,
        timeinfo.tm_mon + 1,
        timeinfo.tm_mday,
        timeinfo.tm_hour,
        timeinfo.tm_min,
        timeinfo.tm_sec,
        out,
        outLen);
  }
}

void connectWiFiNonBlocking() {
  const uint32_t now = millis();
  if (WiFi.status() == WL_CONNECTED) {
    wifiConnectionInProgress = false;
    syncNtpIfNeeded();
    return;
  }

  if (wifiConnectionInProgress) {
    if (now - wifiConnectStartedMs < WIFI_CONNECT_TIMEOUT_MS) return;
    Serial.println("[WiFi] Timeout koneksi; menyiapkan percobaan ulang.");
    WiFi.disconnect(false, false);
    wifiConnectionInProgress = false;
    lastWifiAttemptMs = now;
    return;
  }

  if (now - lastWifiAttemptMs < WIFI_RETRY_INTERVAL_MS) return;
  lastWifiAttemptMs = now;
  wifiConnectStartedMs = now;
  wifiConnectionInProgress = true;
  Serial.println("[WiFi] Memulai koneksi ulang...");
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
}

// ---------------- FASTAPI HTTP CLIENT ----------------
bool postFastApiJson(const char* endpointPath, const String& payload, String& response, int& statusOut) {
  statusOut = 0;
  if (WiFi.status() != WL_CONNECTED) return false;

  if (String(DEVICE_API_KEY).startsWith("YOUR_") ||
      String(DEVICE_API_KEY).startsWith("REPLACE_")) {
    Serial.println("[HTTP] DEVICE_API_KEY belum dikonfigurasi pada secrets.h.");
    return false;
  }

  String url = String(API_BASE_URL) + String(endpointPath);
  const bool isHttps = url.startsWith("https://");

  HTTPClient http;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setReuse(false);

  WiFiClient plainClient;
  WiFiClientSecure secureClient;
  bool began = false;

  if (isHttps) {
    if (API_ROOT_CA_PEM != nullptr) {
      secureClient.setCACert(API_ROOT_CA_PEM);
    } else {
      // Development fallback only; set API_ROOT_CA_PEM for production TLS validation.
      secureClient.setInsecure();
    }
    began = http.begin(secureClient, url);
  } else {
    began = http.begin(plainClient, url);
  }

  if (!began) {
    Serial.println("[HTTP] Gagal membuka URL: " + url);
    return false;
  }

  http.addHeader("Content-Type", "application/json");
  http.addHeader("X-Device-Key", DEVICE_API_KEY);
  http.addHeader("Connection", "close");

  statusOut = http.POST(payload);
  if (statusOut > 0) {
    response = http.getString();
  } else {
    Serial.printf("[HTTP] POST %s gagal (%d): %s\n",
                  endpointPath, statusOut, http.errorToString(statusOut).c_str());
    http.end();
    return false;
  }
  http.end();

  if (statusOut < 200 || statusOut >= 300) {
    Serial.printf("[HTTP] POST %s HTTP %d: %s\n",
                  endpointPath, statusOut, response.substring(0, 180).c_str());
    return false;
  }

  if (response.length()) {
    DynamicJsonDocument responseDoc(2048);
    if (deserializeJson(responseDoc, response) == DeserializationError::Ok &&
        responseDoc.containsKey("ok") && !(responseDoc["ok"] | false)) {
      Serial.println("[HTTP] API menolak permintaan: " +
                     String((const char*)(responseDoc["message"] | "unknown error")));
      return false;
    }
  }
  return true;
}

// ---------------- TELEMETRY SERIALIZATION & QUEUE ----------------
String serializeTelemetryPayload(const kwhku::TelemetrySample& s) {
  DynamicJsonDocument doc(768);
  doc["customerId"] = CUSTOMER_ID;
  doc["deviceId"] = DEVICE_ID;
  doc["timestamp"] = s.timestampIso;
  doc["voltageV"] = s.voltageV;
  doc["currentA"] = s.currentA;
  doc["powerW"] = s.powerW;
  doc["energyKwh"] = s.energyKwh;
  doc["frequencyHz"] = s.frequencyHz;
  doc["powerFactor"] = s.powerFactor;
  if (s.hasEnvironment && kwhku::isValidEnvironmentValues(s.temperatureC, s.humidityPct)) {
    doc["temperatureC"] = s.temperatureC;
    doc["humidityPct"] = s.humidityPct;
  }
  doc["source"] = "ESP32-kWhKu-FastAPI";
  String out;
  serializeJson(doc, out);
  return out;
}

void enqueueCurrentReading() {
  if (!electricalDataValid) return;
  kwhku::TelemetrySample sample{};
  currentUtcIso8601(sample.timestampIso, sizeof(sample.timestampIso));
  sample.voltageV = voltageV;
  sample.currentA = currentA;
  sample.powerW = powerW;
  sample.energyKwh = energyKwh;
  sample.frequencyHz = frequencyHz;
  sample.powerFactor = powerFactor;
  sample.hasEnvironment = temperatureDataValid;
  sample.temperatureC = temperatureC;
  sample.humidityPct = humidityPct;

  if (!kwhku::isValidElectricalSample(sample)) {
    Serial.println("[TELEMETRY] Sampel tidak lolos validasi range; tidak diantrekan.");
    return;
  }
  offlineQueue.push(sample);
}

void flushTelemetryQueue() {
  if (WiFi.status() != WL_CONNECTED || offlineQueue.empty()) return;
  const uint32_t now = millis();
  if (!telemetryBackoff.canAttempt(now)) return;

  // Send at most 2 queued items per loop pass to keep sensor/relay timing responsive.
  for (uint8_t sent = 0; sent < 2 && !offlineQueue.empty(); sent++) {
    kwhku::TelemetrySample sample{};
    if (!offlineQueue.peek(sample)) break;
    String payload = serializeTelemetryPayload(sample);
    String response;
    int httpCode = 0;
    if (postFastApiJson("/api/v1/telemetry", payload, response, httpCode)) {
      offlineQueue.pop();
      telemetryBackoff.recordSuccess();
      Serial.printf("[CLOUD] Telemetry terkirim (sisa antrean=%u).\n",
                    static_cast<unsigned>(offlineQueue.size()));
    } else {
      // Drop permanently invalid 422 payload so it does not poison the head of the queue.
      if (httpCode == 422) {
        offlineQueue.pop();
        Serial.println("[CLOUD] Sampel ditolak 422 oleh API; dibuang dari antrean.");
      } else {
        const uint32_t waitMs = telemetryBackoff.recordFailure(now);
        Serial.printf("[CLOUD] Upload gagal; retry berikutnya dalam %lu ms (antrean=%u).\n",
                      static_cast<unsigned long>(waitMs),
                      static_cast<unsigned>(offlineQueue.size()));
      }
      break;
    }
  }
}

// ---------------- DASHBOARD SNAPSHOT FOR LCD ----------------
bool fetchDashboardSnapshot() {
  if (WiFi.status() != WL_CONNECTED) return false;
  DynamicJsonDocument req(256);
  req["customerId"] = CUSTOMER_ID;
  req["deviceId"] = DEVICE_ID;
  String payload, response;
  serializeJson(req, payload);
  int httpCode = 0;
  if (!postFastApiJson("/api/v1/telemetry/lcd-dashboard", payload, response, httpCode)) {
    Serial.println("[LCD-DASHBOARD] Sinkronisasi gagal; memakai snapshot terakhir.");
    return false;
  }

  DynamicJsonDocument reply(3072);
  if (deserializeJson(reply, response) != DeserializationError::Ok || !(reply["ok"] | false)) {
    return false;
  }
  JsonObjectConst latest = reply["latest"].as<JsonObjectConst>();
  if (latest.isNull()) {
    dashboardDataValid = false;
    return false;
  }

  dashboardVoltageV = latest["voltageV"] | NAN;
  dashboardCurrentA = latest["currentA"] | NAN;
  dashboardPowerW = latest["powerW"] | NAN;
  dashboardPowerFactor = latest["powerFactor"] | NAN;
  dashboardFrequencyHz = latest["frequencyHz"] | NAN;
  dashboardEnergyMonthKwh = reply["energyMonthKwh"] | 0.0f;
  dashboardCostMonthRp = reply["costMonthRp"] | 0.0f;
  dashboardTariffRpPerKwh = reply["tariffRpPerKwh"] | 0.0f;
  dashboardOnline = reply["online"] | false;

  JsonObjectConst temp = reply["temperature"].as<JsonObjectConst>();
  dashboardTemperatureValid = !temp.isNull();
  if (dashboardTemperatureValid) {
    dashboardTemperatureC = temp["temperatureC"] | NAN;
    dashboardHumidityPct = temp["humidityPct"] | NAN;
  }

  dashboardDataValid = kwhku::isFiniteFloat(dashboardVoltageV) &&
                       kwhku::isFiniteFloat(dashboardCurrentA) &&
                       kwhku::isFiniteFloat(dashboardPowerW) &&
                       kwhku::isFiniteFloat(dashboardEnergyMonthKwh) &&
                       kwhku::isFiniteFloat(dashboardCostMonthRp);
  return dashboardDataValid;
}

// ---------------- SENSOR ACQUISITION ----------------
void readSensors() {
  float v = NAN, a = NAN, w = NAN, e = NAN, hz = NAN, pf = NAN;
  electricalDataValid = readPZEMModbus(v, a, w, e, hz, pf);

  voltageV = electricalDataValid ? v : NAN;
  currentA = electricalDataValid ? a : NAN;
  powerW = electricalDataValid ? w : NAN;
  energyKwh = electricalDataValid ? e : NAN;
  frequencyHz = electricalDataValid ? hz : NAN;
  powerFactor = electricalDataValid ? pf : NAN;

  const float t = dht.readTemperature();
  const float h = dht.readHumidity();
  temperatureC = t;
  humidityPct = h;
  temperatureDataValid = kwhku::isValidEnvironmentValues(t, h);

  Serial.printf("[SENSOR] valid=%s V=%.2f A=%.2f W=%.2f kWh=%.3f Hz=%.2f PF=%.2f T=%.2f H=%.2f\n",
                electricalDataValid ? "YES" : "NO", voltageV, currentA, powerW,
                energyKwh, frequencyHz, powerFactor, temperatureC, humidityPct);
}

// ---------------- LOCAL ALARM & RELAY STATE MACHINE ----------------
bool evaluateSelectedRelayAlarms(String& reason) {
  char buf[192] = {0};
  const bool active = kwhku::evaluateRelayHysteresis(
      relayConfig.thresholds,
      electricalDataValid,
      temperatureDataValid,
      voltageV,
      currentA,
      powerW,
      frequencyHz,
      powerFactor,
      temperatureC,
      humidityPct,
      relayAlarmLatchMask,
      buf,
      sizeof(buf));
  reason = String(buf);
  return active;
}

void evaluateAutomaticRelay() {
  if (!relayConfigValid) {
    setRelayDecision("UNKNOWN", "RELAY_CONFIG_NOT_RECEIVED");
    setRelayOutput(false, "RELAY_CONFIG_NOT_RECEIVED");
    return;
  }
  if (!relayConfig.enabled) {
    setRelayDecision("OFF", "RELAY_CONTROL_DISABLED");
    setRelayOutput(false, "RELAY_DISABLED");
    return;
  }

  String alarmReason;
  const bool blockingAlarm = evaluateSelectedRelayAlarms(alarmReason);

  if (relayConfig.mode == "MANUAL") {
    if (manualRequestedState != "ON") {
      setRelayDecision("OFF", "MANUAL_OFF_REQUESTED");
      setRelayOutput(false, "MANUAL_OFF_REQUESTED");
      return;
    }
    if (blockingAlarm) {
      manualRequestedState = "OFF";
      setRelayDecision("OFF", "MANUAL_ON_BLOCKED:" + alarmReason);
      setRelayOutput(false, "MANUAL_ON_BLOCKED");
      return;
    }
    setRelayDecision("ON", "MANUAL_ON_ALLOWED_SENSOR_VALID_WARMUP");
    setRelayOutput(true, "MANUAL_ON_REQUESTED");
    return;
  }

  if (relayConfig.mode != "AUTO") {
    setRelayDecision("UNKNOWN", "INVALID_RELAY_MODE");
    setRelayOutput(false, "INVALID_RELAY_MODE");
    return;
  }

  if (blockingAlarm) {
    autoTripLatched = true;
    normalSinceMs = 0;
    setRelayDecision("OFF", "AUTO_ALARM:" + alarmReason);
    setRelayOutput(false, "AUTO_ALARM");
    return;
  }

  if (normalSinceMs == 0) normalSinceMs = millis();
  const uint32_t stableMs = static_cast<uint32_t>(relayConfig.recoverStableSeconds) * 1000UL;
  const bool stable = (millis() - normalSinceMs) >= stableMs;

  if (autoTripLatched) {
    if (!relayConfig.autoRecover) {
      setRelayDecision("OFF", "AUTO_NORMAL_MANUAL_RESET_REQUIRED");
      setRelayOutput(false, "AUTO_MANUAL_RESET_REQUIRED");
      return;
    }
    if (!stable) {
      setRelayDecision("WAIT", "AUTO_WAITING_FOR_STABLE_NORMAL_DATA");
      setRelayOutput(false, "AUTO_WAITING_STABLE");
      return;
    }
    autoTripLatched = false;
  }

  setRelayDecision("ON", "AUTO_NORMAL_STABLE");
  setRelayOutput(true, "AUTO_NORMAL_STABLE");
}

// ---------------- RELAY CLOUD SYNC ----------------
void appendSensorSnapshot(JsonDocument& doc) {
  if (electricalDataValid) {
    doc["voltageV"] = voltageV;
    doc["currentA"] = currentA;
    doc["powerW"] = powerW;
    doc["energyKwh"] = energyKwh;
    doc["frequencyHz"] = frequencyHz;
    doc["powerFactor"] = powerFactor;
  }
  if (temperatureDataValid) {
    doc["temperatureC"] = temperatureC;
    doc["humidityPct"] = humidityPct;
  }
}

void reportRelayStatusIfNeeded() {
  if (WiFi.status() != WL_CONNECTED) return;
  const bool heartbeatDue = (millis() - lastRelayStatusReportMs) >= RELAY_HEARTBEAT_INTERVAL_MS;
  if (!relayStatusNeedsReport && !heartbeatDue) return;

  DynamicJsonDocument doc(768);
  doc["customerId"] = CUSTOMER_ID;
  doc["deviceId"] = DEVICE_ID;
  doc["outputState"] = relayActualOn ? "ON" : "OFF";
  doc["detail"] = relayReason;
  doc["decisionState"] = relayDecisionState;
  doc["decisionReason"] = relayDecisionReason;
  appendSensorSnapshot(doc);

  String payload, response;
  serializeJson(doc, payload);
  int httpCode = 0;
  if (postFastApiJson("/api/v1/relay/device/status", payload, response, httpCode)) {
    relayStatusNeedsReport = false;
    lastRelayStatusReportMs = millis();
  }
}

void acknowledgeRelayCommand(const String& commandId, const String& detail) {
  DynamicJsonDocument doc(768);
  doc["customerId"] = CUSTOMER_ID;
  doc["deviceId"] = DEVICE_ID;
  doc["commandId"] = commandId;
  doc["outputState"] = relayActualOn ? "ON" : "OFF";
  doc["detail"] = detail;
  doc["decisionState"] = relayDecisionState;
  doc["decisionReason"] = relayDecisionReason;
  appendSensorSnapshot(doc);

  String payload, response;
  serializeJson(doc, payload);
  int httpCode = 0;
  postFastApiJson("/api/v1/relay/device/ack", payload, response, httpCode);
}

void applyRelayConfig(JsonObjectConst cfg) {
  RelayConfig next;
  next.enabled = cfg["enabled"] | false;
  next.mode = String((const char*)(cfg["mode"] | "MANUAL"));
  next.thresholds.alarmVoltageMinEnabled = cfg["alarmVoltageMinEnabled"] | false;
  next.thresholds.alarmVoltageMaxEnabled = cfg["alarmVoltageMaxEnabled"] | false;
  next.thresholds.alarmCurrentMaxEnabled = cfg["alarmCurrentMaxEnabled"] | false;
  next.thresholds.alarmPowerMaxEnabled = cfg["alarmPowerMaxEnabled"] | false;
  next.thresholds.alarmFrequencyMinEnabled = cfg["alarmFrequencyMinEnabled"] | false;
  next.thresholds.alarmFrequencyMaxEnabled = cfg["alarmFrequencyMaxEnabled"] | false;
  next.thresholds.alarmPowerFactorMinEnabled = cfg["alarmPowerFactorMinEnabled"] | false;
  next.thresholds.alarmTemperatureMaxEnabled = cfg["alarmTemperatureMaxEnabled"] | false;
  next.thresholds.alarmHumidityMinEnabled = cfg["alarmHumidityMinEnabled"] | false;
  next.thresholds.alarmHumidityMaxEnabled = cfg["alarmHumidityMaxEnabled"] | false;
  next.thresholds.minVoltageV = cfg["minVoltageV"] | 198.0f;
  next.thresholds.maxVoltageV = cfg["maxVoltageV"] | 231.0f;
  next.thresholds.maxCurrentA = cfg["maxCurrentA"] | 4.0f;
  next.thresholds.maxPowerW = cfg["maxPowerW"] | 800.0f;
  next.thresholds.minFrequencyHz = cfg["minFrequencyHz"] | 49.5f;
  next.thresholds.maxFrequencyHz = cfg["maxFrequencyHz"] | 50.5f;
  next.thresholds.minPowerFactor = cfg["minPowerFactor"] | 0.85f;
  next.thresholds.maxTemperatureC = cfg["maxTemperatureC"] | 30.0f;
  next.thresholds.minHumidityPct = cfg["minHumidityPct"] | 40.0f;
  next.thresholds.maxHumidityPct = cfg["maxHumidityPct"] | 70.0f;
  next.autoRecover = cfg["autoRecover"] | true;
  next.recoverStableSeconds = cfg["recoverStableSeconds"] | 60;

  const bool configChanged = relayConfigValid && (
      next.enabled != relayConfig.enabled || next.mode != relayConfig.mode ||
      next.autoRecover != relayConfig.autoRecover ||
      next.recoverStableSeconds != relayConfig.recoverStableSeconds ||
      memcmp(&next.thresholds, &relayConfig.thresholds, sizeof(kwhku::RelayThresholds)) != 0);

  relayConfig = next;
  relayConfigValid = true;

  if (!relayConfig.enabled) {
    autoTripLatched = true;
    normalSinceMs = 0;
    manualRequestedState = "OFF";
    setRelayDecision("OFF", "RELAY_CONTROL_DISABLED");
    setRelayOutput(false, "RELAY_DISABLED");
  } else if (relayConfig.mode != "MANUAL" && relayConfig.mode != "AUTO") {
    autoTripLatched = true;
    normalSinceMs = 0;
    manualRequestedState = "OFF";
    setRelayDecision("UNKNOWN", "INVALID_RELAY_MODE");
    setRelayOutput(false, "INVALID_RELAY_MODE");
  } else if (configChanged) {
    autoTripLatched = true;
    normalSinceMs = 0;
    manualRequestedState = "OFF";
    setRelayDecision("OFF", "MODE_CHANGED_SAFE_OFF");
    setRelayOutput(false, "MODE_CHANGED_SAFE_OFF");
  }
}

void processManualCommand(JsonObjectConst command) {
  if (command.isNull()) return;
  const String id = String((const char*)(command["commandId"] | ""));
  const String mode = String((const char*)(command["mode"] | ""));
  const String desired = String((const char*)(command["desiredState"] | ""));
  if (!id.length()) return;

  if (id == lastProcessedCommandId) {
    acknowledgeRelayCommand(id, lastProcessedCommandDetail);
    return;
  }
  lastProcessedCommandId = id;

  if (mode == "AUTO_RESET") {
    String resetAlarmReason;
    const bool resetBlocked = evaluateSelectedRelayAlarms(resetAlarmReason);
    const uint32_t stableMs = static_cast<uint32_t>(relayConfig.recoverStableSeconds) * 1000UL;
    const bool stable = normalSinceMs != 0 && (millis() - normalSinceMs) >= stableMs;
    if (!relayConfigValid || !relayConfig.enabled || relayConfig.mode != "AUTO" ||
        relayConfig.autoRecover || resetBlocked || !stable || !autoTripLatched) {
      lastProcessedCommandDetail = "RESET ditolak: syarat mode/stabil/normal belum terpenuhi. " + resetAlarmReason;
      setRelayDecision("OFF", "AUTO_MANUAL_RESET_REJECTED");
      setRelayOutput(false, "AUTO_MANUAL_RESET_REJECTED");
    } else {
      autoTripLatched = false;
      setRelayDecision("ON", "AUTO_MANUAL_RESET_ACCEPTED");
      setRelayOutput(true, "AUTO_MANUAL_RESET_ACCEPTED");
      lastProcessedCommandDetail = "RESET diterima setelah kondisi normal stabil.";
    }
    acknowledgeRelayCommand(id, lastProcessedCommandDetail);
    return;
  }

  if (desired != "ON" && desired != "OFF") {
    manualRequestedState = "OFF";
    setRelayDecision("OFF", "INVALID_MANUAL_COMMAND_STATE");
    setRelayOutput(false, "INVALID_MANUAL_COMMAND_STATE");
    lastProcessedCommandDetail = "Ditolak: state perintah harus ON atau OFF.";
    acknowledgeRelayCommand(id, lastProcessedCommandDetail);
    return;
  }

  if (desired == "OFF") {
    manualRequestedState = "OFF";
    setRelayDecision("OFF", "WEBSITE_MANUAL_OFF_REQUEST");
    setRelayOutput(false, "WEBSITE_MANUAL_OFF");
    lastProcessedCommandDetail = "OFF diminta dari server; " + relayDecisionReason;
    acknowledgeRelayCommand(id, lastProcessedCommandDetail);
    return;
  }

  if (!relayConfigValid || !relayConfig.enabled || relayConfig.mode != "MANUAL" || mode != "MANUAL") {
    manualRequestedState = "OFF";
    setRelayDecision("OFF", "MANUAL_COMMAND_REJECTED");
    setRelayOutput(false, "MANUAL_COMMAND_REJECTED_SAFE_OFF");
    lastProcessedCommandDetail = "Ditolak: konfigurasi tidak aktif atau mode bukan MANUAL.";
    acknowledgeRelayCommand(id, lastProcessedCommandDetail);
    return;
  }

  manualRequestedState = "ON";
  String alarmReason;
  if (evaluateSelectedRelayAlarms(alarmReason)) {
    manualRequestedState = "OFF";
    setRelayDecision("OFF", "MANUAL_ON_BLOCKED:" + alarmReason);
    setRelayOutput(false, "MANUAL_ON_BLOCKED");
    lastProcessedCommandDetail = "ON ditolak oleh interlock sensor/alarm: " + alarmReason;
    acknowledgeRelayCommand(id, lastProcessedCommandDetail);
    return;
  }

  setRelayDecision("ON", "MANUAL_ON_ALLOWED_SENSOR_VALID_WARMUP");
  setRelayOutput(true, "WEBSITE_MANUAL_ON");
  lastProcessedCommandDetail = "ON diterima: sensor valid dan tidak ada alarm aktif.";
  acknowledgeRelayCommand(id, lastProcessedCommandDetail);
}

void pollRelayServer() {
  if (WiFi.status() != WL_CONNECTED) return;
  const uint32_t now = millis();
  if (!relayPollBackoff.canAttempt(now)) return;

  DynamicJsonDocument req(256);
  req["customerId"] = CUSTOMER_ID;
  req["deviceId"] = DEVICE_ID;
  String payload, response;
  serializeJson(req, payload);
  int httpCode = 0;
  if (!postFastApiJson("/api/v1/relay/device/poll", payload, response, httpCode)) {
    relayPollBackoff.recordFailure(now);
    return;
  }
  relayPollBackoff.recordSuccess();

  DynamicJsonDocument reply(4096);
  if (deserializeJson(reply, response) != DeserializationError::Ok || !(reply["ok"] | false)) {
    return;
  }
  if (reply["relayConfig"].is<JsonObjectConst>()) {
    applyRelayConfig(reply["relayConfig"].as<JsonObjectConst>());
  }
  if (reply["command"].is<JsonObjectConst>()) {
    processManualCommand(reply["command"].as<JsonObjectConst>());
  }
  reportRelayStatusIfNeeded();
}

// ---------------- LCD ----------------
void printLcdLine(uint8_t row, const String& value) {
  lcd.setCursor(0, row);
  String line = value.substring(0, 16);
  lcd.print(line);
  for (uint8_t i = line.length(); i < 16; i++) lcd.print(' ');
}

void updateLcd() {
  switch (lcdPage) {
    case 0:
      printLcdLine(0, electricalDataValid
        ? "V:" + String(voltageV, 2) + " A:" + String(currentA, 2)
        : "PZEM: Sensor Error");
      printLcdLine(1, electricalDataValid
        ? "P:" + String(powerW, 2) + " PF:" + String(powerFactor, 2)
        : "Data lokal invalid");
      break;
    case 1:
      printLcdLine(0, dashboardDataValid
        ? "Energi:" + String(dashboardEnergyMonthKwh, 2) + "kWh"
        : "Energi bln: --");
      printLcdLine(1, dashboardDataValid
        ? "Biaya:Rp" + String((unsigned long)(dashboardCostMonthRp + 0.5f))
        : "Biaya: cloud --");
      break;
    case 2:
      if (temperatureDataValid) {
        printLcdLine(0, "Suhu:" + String(temperatureC, 2) + " C");
        printLcdLine(1, "RH:" + String(humidityPct, 2) + " %");
      } else {
        printLcdLine(0, "DHT11: Sensor Error");
        printLcdLine(1, "Suhu/Kelembapan --");
      }
      break;
    case 3:
      printLcdLine(0, WiFi.status() == WL_CONNECTED ? "Wi-Fi: Online" : "Wi-Fi: Offline");
      printLcdLine(1, "Q:" + String(offlineQueue.size()) + (dashboardDataValid ? " Cloud:OK" : " Cloud:--"));
      break;
    case 4:
      printLcdLine(0, "Mode: " + relayConfig.mode);
      printLcdLine(1, "Relay: " + String(relayActualOn ? "ON" : "OFF"));
      break;
    default:
      printLcdLine(0, "Tarif Rp/kWh");
      printLcdLine(1, dashboardDataValid
        ? String((unsigned long)(dashboardTariffRpPerKwh + 0.5f))
        : String("Cloud: data --"));
      break;
  }
  lcdPage = (lcdPage + 1) % 6;
}

// ---------------- SETUP / LOOP ----------------
void setup() {
  Serial.begin(115200);
  delay(150);
  safeRelayStartup();

  PZEMSerial.begin(PZEM_BAUD_RATE, SERIAL_8N1, 16, 17);
  dht.begin();
  Wire.begin(21, 22);
  lcd.init();
  lcd.backlight();
  lcd.clear();
  lcd.setCursor(0, 0);
  lcd.print("kWh-Ku FastAPI");
  lcd.setCursor(0, 1);
  lcd.print("Relay SAFE OFF");

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  wifiConnectionInProgress = true;
  wifiConnectStartedMs = millis();
  lastWifiAttemptMs = wifiConnectStartedMs;
  lastSensorReadMs = millis() - SENSOR_INTERVAL_MS;
  lastReadingUploadMs = millis();
  lastRelayPollMs = millis() - RELAY_POLL_INTERVAL_MS;
  lastLcdPageMs = millis();
}

void loop() {
  const uint32_t now = millis();

  connectWiFiNonBlocking();

  if (WiFi.status() == WL_CONNECTED && !otaStarted) {
    if (String(OTA_PASSWORD).length() >= 8 &&
        String(OTA_PASSWORD) != "CHANGE_THIS_OTA_PASSWORD") {
      ArduinoOTA.setHostname(OTA_HOSTNAME);
      ArduinoOTA.setPassword(OTA_PASSWORD);
      ArduinoOTA.onStart([]() {
        Serial.println("[OTA] Update dimulai; relay OFF.");
        setRelayOutput(false, "OTA_UPDATE_IN_PROGRESS");
      });
      ArduinoOTA.begin();
      otaStarted = true;
    } else {
      otaStarted = true;
    }
  }
  if (otaStarted && WiFi.status() == WL_CONNECTED &&
      String(OTA_PASSWORD) != "CHANGE_THIS_OTA_PASSWORD" &&
      String(OTA_PASSWORD).length() >= 8) {
    ArduinoOTA.handle();
  }

  if (now - lastSensorReadMs >= SENSOR_INTERVAL_MS) {
    lastSensorReadMs = now;
    readSensors();

    if (!electricalDataValid ||
        (relayConfigValid &&
         (relayConfig.thresholds.alarmTemperatureMaxEnabled ||
          relayConfig.thresholds.alarmHumidityMinEnabled ||
          relayConfig.thresholds.alarmHumidityMaxEnabled) &&
         !temperatureDataValid)) {
      if (relayActualOn) setRelayOutput(false, "SENSOR_INVALID_SAFE_OFF");
    }
    evaluateAutomaticRelay();
  }

  if (WiFi.status() == WL_CONNECTED && now - lastRelayPollMs >= RELAY_POLL_INTERVAL_MS) {
    lastRelayPollMs = now;
    pollRelayServer();
  }

  if (WiFi.status() == WL_CONNECTED &&
      (lastDashboardSyncMs == 0 || now - lastDashboardSyncMs >= DASHBOARD_SYNC_INTERVAL_MS)) {
    lastDashboardSyncMs = now;
    fetchDashboardSnapshot();
  }

  if (now - lastReadingUploadMs >= READING_UPLOAD_INTERVAL_MS) {
    lastReadingUploadMs = now;
    enqueueCurrentReading();
  }

  flushTelemetryQueue();
  reportRelayStatusIfNeeded();

  if (now - lastLcdPageMs >= LCD_PAGE_INTERVAL_MS) {
    lastLcdPageMs = now;
    updateLcd();
  }

  delay(10);
}
