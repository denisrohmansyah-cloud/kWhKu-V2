#pragma once

#include <cmath>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>

namespace kwhku {

struct TelemetrySample {
  char timestampIso[32];
  float voltageV;
  float currentA;
  float powerW;
  float energyKwh;
  float frequencyHz;
  float powerFactor;
  bool hasEnvironment;
  float temperatureC;
  float humidityPct;
};

inline bool isFiniteFloat(float v) {
  return !std::isnan(v) && !std::isinf(v);
}

inline bool isValidElectricalSample(const TelemetrySample& s) {
  return isFiniteFloat(s.voltageV) && isFiniteFloat(s.currentA) &&
         isFiniteFloat(s.powerW) && isFiniteFloat(s.energyKwh) &&
         isFiniteFloat(s.frequencyHz) && isFiniteFloat(s.powerFactor) &&
         s.voltageV >= 0.0f && s.voltageV <= 300.0f &&
         s.currentA >= 0.0f && s.currentA <= 1000.0f &&
         s.powerW >= 0.0f && s.powerW <= 10000000.0f &&
         s.energyKwh >= 0.0f && s.energyKwh <= 1000000000.0f &&
         s.frequencyHz >= 0.0f && s.frequencyHz <= 1000.0f &&
         s.powerFactor >= 0.0f && s.powerFactor <= 1.0f;
}

inline bool isValidEnvironmentValues(float temperatureC, float humidityPct) {
  return isFiniteFloat(temperatureC) && isFiniteFloat(humidityPct) &&
         temperatureC >= 0.0f && temperatureC <= 50.0f &&
         humidityPct >= 0.0f && humidityPct <= 100.0f;
}

inline void formatIso8601Utc(int year, int month, int day, int hour, int minute, int second,
                             char* out, size_t outLen) {
  if (!out || outLen < 21) return;
  std::snprintf(out, outLen, "%04d-%02d-%02dT%02d:%02d:%02dZ",
                year, month, day, hour, minute, second);
}

template <size_t Capacity>
class OfflineTelemetryQueue {
 public:
  OfflineTelemetryQueue() : head_(0), count_(0), dropped_(0) {}

  bool push(const TelemetrySample& sample) {
    if (Capacity == 0) return false;
    if (count_ == Capacity) {
      // Drop oldest entry to keep newest measurements bounded in fixed RAM.
      head_ = (head_ + 1) % Capacity;
      count_--;
      dropped_++;
    }
    const size_t tail = (head_ + count_) % Capacity;
    buffer_[tail] = sample;
    count_++;
    return true;
  }

  bool peek(TelemetrySample& out) const {
    if (count_ == 0) return false;
    out = buffer_[head_];
    return true;
  }

  bool pop() {
    if (count_ == 0) return false;
    head_ = (head_ + 1) % Capacity;
    count_--;
    return true;
  }

  size_t size() const { return count_; }
  size_t capacity() const { return Capacity; }
  uint32_t droppedCount() const { return dropped_; }
  bool empty() const { return count_ == 0; }

 private:
  TelemetrySample buffer_[Capacity];
  size_t head_;
  size_t count_;
  uint32_t dropped_;
};

class ExponentialBackoff {
 public:
  ExponentialBackoff(uint32_t baseDelayMs = 5000, uint32_t maxDelayMs = 120000)
      : baseMs_(baseDelayMs),
        maxMs_(maxDelayMs),
        failures_(0),
        nextAllowedMs_(0) {}

  bool canAttempt(uint32_t nowMs) const {
    if (failures_ == 0) return true;
    return static_cast<int32_t>(nowMs - nextAllowedMs_) >= 0;
  }

  uint32_t recordFailure(uint32_t nowMs) {
    uint32_t shift = failures_ > 10 ? 10 : failures_;
    uint32_t delay = baseMs_;
    for (uint32_t i = 0; i < shift; i++) {
      if (delay >= maxMs_ / 2) {
        delay = maxMs_;
        break;
      }
      delay *= 2;
    }
    if (delay > maxMs_) delay = maxMs_;
    failures_++;
    nextAllowedMs_ = nowMs + delay;
    return delay;
  }

  void recordSuccess() {
    failures_ = 0;
    nextAllowedMs_ = 0;
  }

  uint32_t failures() const { return failures_; }

 private:
  uint32_t baseMs_;
  uint32_t maxMs_;
  uint32_t failures_;
  uint32_t nextAllowedMs_;
};

struct RelayThresholds {
  bool alarmVoltageMinEnabled = false;
  bool alarmVoltageMaxEnabled = false;
  bool alarmCurrentMaxEnabled = false;
  bool alarmPowerMaxEnabled = false;
  bool alarmFrequencyMinEnabled = false;
  bool alarmFrequencyMaxEnabled = false;
  bool alarmPowerFactorMinEnabled = false;
  bool alarmTemperatureMaxEnabled = false;
  bool alarmHumidityMinEnabled = false;
  bool alarmHumidityMaxEnabled = false;
  float minVoltageV = 198.0f;
  float maxVoltageV = 231.0f;
  float maxCurrentA = 4.0f;
  float maxPowerW = 800.0f;
  float minFrequencyHz = 49.5f;
  float maxFrequencyHz = 50.5f;
  float minPowerFactor = 0.85f;
  float maxTemperatureC = 30.0f;
  float minHumidityPct = 40.0f;
  float maxHumidityPct = 70.0f;
};

inline bool evaluateRelayHysteresis(
    const RelayThresholds& cfg,
    bool electricalValid,
    bool temperatureValid,
    float voltageV,
    float currentA,
    float powerW,
    float frequencyHz,
    float powerFactor,
    float temperatureC,
    float humidityPct,
    uint16_t& latchMask,
    char* reasonOut,
    size_t reasonLen) {
  if (reasonOut && reasonLen > 0) reasonOut[0] = '\0';
  const bool dhtSelected = cfg.alarmTemperatureMaxEnabled ||
                           cfg.alarmHumidityMinEnabled ||
                           cfg.alarmHumidityMaxEnabled;
  if (!electricalValid) {
    if (reasonOut && reasonLen > 0) std::snprintf(reasonOut, reasonLen, "PZEM_SENSOR_FAULT");
    return true;
  }
  if (dhtSelected && !temperatureValid) {
    if (reasonOut && reasonLen > 0) std::snprintf(reasonOut, reasonLen, "DHT_SENSOR_FAULT");
    return true;
  }

  struct Rule {
    uint16_t bit;
    bool enabled;
    bool abnormal;
    bool recovered;
    const char* label;
  };
  Rule rules[] = {
      {1u << 0, cfg.alarmVoltageMinEnabled, voltageV < cfg.minVoltageV, voltageV >= cfg.minVoltageV + 2.0f, "VOLTAGE_LOW"},
      {1u << 1, cfg.alarmVoltageMaxEnabled, voltageV > cfg.maxVoltageV, voltageV <= cfg.maxVoltageV - 2.0f, "VOLTAGE_HIGH"},
      {1u << 2, cfg.alarmCurrentMaxEnabled, currentA > cfg.maxCurrentA, currentA <= cfg.maxCurrentA * 0.95f, "CURRENT_HIGH"},
      {1u << 3, cfg.alarmPowerMaxEnabled, powerW > cfg.maxPowerW, powerW <= cfg.maxPowerW * 0.95f, "POWER_HIGH"},
      {1u << 4, cfg.alarmFrequencyMinEnabled, frequencyHz < cfg.minFrequencyHz, frequencyHz >= cfg.minFrequencyHz + 0.1f, "FREQUENCY_LOW"},
      {1u << 5, cfg.alarmFrequencyMaxEnabled, frequencyHz > cfg.maxFrequencyHz, frequencyHz <= cfg.maxFrequencyHz - 0.1f, "FREQUENCY_HIGH"},
      {1u << 6, cfg.alarmPowerFactorMinEnabled, powerFactor < cfg.minPowerFactor, powerFactor >= cfg.minPowerFactor + 0.03f, "POWER_FACTOR_LOW"},
      {1u << 7, cfg.alarmTemperatureMaxEnabled, temperatureC > cfg.maxTemperatureC, temperatureC <= cfg.maxTemperatureC - 1.0f, "TEMPERATURE_HIGH"},
      {1u << 8, cfg.alarmHumidityMinEnabled, humidityPct < cfg.minHumidityPct, humidityPct >= cfg.minHumidityPct + 2.0f, "HUMIDITY_LOW"},
      {1u << 9, cfg.alarmHumidityMaxEnabled, humidityPct > cfg.maxHumidityPct, humidityPct <= cfg.maxHumidityPct - 2.0f, "HUMIDITY_HIGH"},
  };

  bool active = false;
  for (const Rule& rule : rules) {
    if (!rule.enabled) {
      latchMask &= static_cast<uint16_t>(~rule.bit);
      continue;
    }
    if (rule.abnormal) latchMask |= rule.bit;
    else if (rule.recovered) latchMask &= static_cast<uint16_t>(~rule.bit);

    if (latchMask & rule.bit) {
      active = true;
      if (reasonOut && reasonLen > 0) {
        const size_t cur = std::strlen(reasonOut);
        if (cur > 0 && cur + 1 < reasonLen) {
          std::strncat(reasonOut, "+", reasonLen - cur - 1);
        }
        const size_t afterPlus = std::strlen(reasonOut);
        if (afterPlus + 1 < reasonLen) {
          std::strncat(reasonOut, rule.label, reasonLen - afterPlus - 1);
        }
      }
    }
  }
  return active;
}

}  // namespace kwhku
