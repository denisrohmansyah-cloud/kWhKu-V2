#include <cassert>
#include <cmath>
#include <cstring>
#include <iostream>

#include "telemetry_logic.h"

int main() {
  // 1. Telemetry range validation
  kwhku::TelemetrySample valid{};
  kwhku::formatIso8601Utc(2026, 12, 7, 12, 45, 0, valid.timestampIso, sizeof(valid.timestampIso));
  assert(std::strcmp(valid.timestampIso, "2026-12-07T12:45:00Z") == 0);
  valid.voltageV = 220.5f;
  valid.currentA = 1.5f;
  valid.powerW = 300.0f;
  valid.energyKwh = 125.125f;
  valid.frequencyHz = 50.0f;
  valid.powerFactor = 0.92f;
  assert(kwhku::isValidElectricalSample(valid));

  kwhku::TelemetrySample invalid = valid;
  invalid.voltageV = 350.0f;  // > 300 V rejected
  assert(!kwhku::isValidElectricalSample(invalid));

  assert(kwhku::isValidEnvironmentValues(28.5f, 60.0f));
  assert(!kwhku::isValidEnvironmentValues(65.0f, 60.0f));

  // 2. Offline ring buffer capacity & FIFO overwrite
  kwhku::OfflineTelemetryQueue<3> q;
  for (int i = 1; i <= 4; i++) {
    kwhku::TelemetrySample s = valid;
    s.energyKwh = static_cast<float>(i * 10);
    assert(q.push(s));
  }
  assert(q.size() == 3);
  assert(q.droppedCount() == 1);
  kwhku::TelemetrySample head{};
  assert(q.peek(head));
  assert(std::fabs(head.energyKwh - 20.0f) < 1e-4f);
  assert(q.pop());
  assert(q.peek(head));
  assert(std::fabs(head.energyKwh - 30.0f) < 1e-4f);

  // 3. Exponential backoff
  kwhku::ExponentialBackoff backoff(5000, 20000);
  assert(backoff.canAttempt(0));
  assert(backoff.recordFailure(1000) == 5000);
  assert(!backoff.canAttempt(3000));
  assert(backoff.canAttempt(6000));
  assert(backoff.recordFailure(6000) == 10000);
  assert(backoff.recordFailure(16000) == 20000);
  assert(backoff.recordFailure(36000) == 20000);  // capped
  backoff.recordSuccess();
  assert(backoff.failures() == 0);
  assert(backoff.canAttempt(36001));

  // 4. Relay hysteresis interlock
  kwhku::RelayThresholds cfg{};
  cfg.alarmCurrentMaxEnabled = true;
  cfg.maxCurrentA = 4.0f;
  uint16_t mask = 0;
  char reason[128] = {0};

  // Trigger > 4.0 A
  assert(kwhku::evaluateRelayHysteresis(cfg, true, true, 220, 4.2f, 800, 50, 0.9f, 28, 60, mask, reason, sizeof(reason)));
  assert(std::strcmp(reason, "CURRENT_HIGH") == 0);
  // Inside hysteresis band (3.9 A > 3.8 A) remains latched
  assert(kwhku::evaluateRelayHysteresis(cfg, true, true, 220, 3.9f, 700, 50, 0.9f, 28, 60, mask, reason, sizeof(reason)));
  // Below 0.95 * 4.0 = 3.8 A recovers
  assert(!kwhku::evaluateRelayHysteresis(cfg, true, true, 220, 3.7f, 650, 50, 0.9f, 28, 60, mask, reason, sizeof(reason)));

  // Invalid PZEM blocks relay
  assert(kwhku::evaluateRelayHysteresis(cfg, false, true, 0, 0, 0, 0, 0, 28, 60, mask, reason, sizeof(reason)));
  assert(std::strcmp(reason, "PZEM_SENSOR_FAULT") == 0);

  std::cout << "All firmware C++ logic unit tests passed.\n";
  return 0;
}
