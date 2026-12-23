// Host unit tests for components/shelly_dimmer/shelly_protocol.h.
// Build: g++ -std=c++20 -Wall -Wextra -Werror -I components/shelly_dimmer tests/cpp/test_protocol.cpp
#include "shelly_protocol.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <initializer_list>

using namespace esphome::shelly_dimmer::proto;

static int failures = 0;
#define CHECK(cond)                                                \
  do {                                                             \
    if (!(cond)) {                                                 \
      std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
      failures++;                                                  \
    }                                                              \
  } while (0)

static bool near(float a, float b) { return std::fabs(a - b) <= 1e-3f * std::fmax(1.0f, std::fabs(b)); }

// Commands each firmware executes with a side effect on the light (switch, fade, relative
// dimming, settings, warmup, calibration).  Detection must never send one of them before the
// protocol is confirmed.
static bool changes_state_on_replacement(uint8_t cmd) {
  return cmd == 0x01 || cmd == 0x02 || cmd == 0x20 || cmd == 0x21 || cmd == 0x30 || cmd == 0x31;
}
static bool changes_state_on_stock(uint8_t cmd) {
  return cmd == 0x02 || cmd == 0x03 || cmd == 0x04 || cmd == 0x05 || cmd == 0x20 || cmd == 0x21 ||
         cmd == 0x30 || cmd == 0x31 || cmd == 0x35 || cmd == 0x40;
}

static void test_detection_is_side_effect_free() {
  // The probe is a poll, which neither firmware treats as a state change.
  CHECK(!changes_state_on_replacement(CMD_POLL));
  CHECK(!changes_state_on_stock(CMD_POLL));

  // After the probe, only the version command of the confirmed protocol is sent, and it is
  // harmless on the firmware that speaks that protocol.
  for (int len = 0; len < 256; len++) {
    for (Protocol forced : {Protocol::UNKNOWN, Protocol::REPLACEMENT, Protocol::STOCK}) {
      const Detection d = detect(true, static_cast<uint8_t>(len), forced);
      const uint8_t v = version_command(d.protocol);
      if (d.protocol == Protocol::STOCK) {
        CHECK(len == STOCK_POLL_SIZE);
        CHECK(!changes_state_on_stock(v));
      } else if (d.protocol == Protocol::REPLACEMENT) {
        CHECK(len >= REPLACEMENT_POLL_SIZE);
        CHECK(!changes_state_on_replacement(v));
      } else {
        CHECK(v == 0);
        CHECK(switch_command(d.protocol) == 0);
      }
    }
  }
  // No reply: nothing identified, nothing may be sent.
  for (Protocol forced : {Protocol::UNKNOWN, Protocol::REPLACEMENT, Protocol::STOCK}) {
    const Detection d = detect(false, 0, forced);
    CHECK(d.protocol == Protocol::UNKNOWN);
    CHECK(!d.forced_mismatch);
  }
}

static void test_detection_results() {
  CHECK(detect(true, 16, Protocol::UNKNOWN).protocol == Protocol::STOCK);
  CHECK(detect(true, 17, Protocol::UNKNOWN).protocol == Protocol::REPLACEMENT);
  CHECK(detect(true, 2, Protocol::UNKNOWN).protocol == Protocol::UNKNOWN);
  // Forced protocol agrees.
  CHECK(detect(true, 16, Protocol::STOCK).protocol == Protocol::STOCK);
  CHECK(detect(true, 17, Protocol::REPLACEMENT).protocol == Protocol::REPLACEMENT);
  // Forced protocol disagrees: blocked, never overridden.
  Detection d = detect(true, 17, Protocol::STOCK);
  CHECK(d.protocol == Protocol::UNKNOWN && d.forced_mismatch && d.answered == Protocol::REPLACEMENT);
  d = detect(true, 16, Protocol::REPLACEMENT);
  CHECK(d.protocol == Protocol::UNKNOWN && d.forced_mismatch && d.answered == Protocol::STOCK);
  // A forced mismatch on a stock device must still keep the stock firmware.
  CHECK(decide_flash(true, FirmwareType::REPLACEMENT, 51, 7, d.answered, 0, 0, false) == FlashDecision::KEEP_STOCK);
}

static void test_command_maps() {
  CHECK(switch_command(Protocol::STOCK) == 0x02);
  CHECK(switch_command(Protocol::REPLACEMENT) == 0x01);
  CHECK(version_command(Protocol::STOCK) == 0x01);
  CHECK(version_command(Protocol::REPLACEMENT) == 0x11);
  CHECK(protocol_of(FirmwareType::STOCK) == Protocol::STOCK);
  CHECK(protocol_of(FirmwareType::RECONSTRUCTED) == Protocol::STOCK);
  CHECK(protocol_of(FirmwareType::REPLACEMENT) == Protocol::REPLACEMENT);
}

static void test_stock_settings() {
  uint8_t p[STOCK_SETTINGS_SIZE];
  CHECK(build_stock_settings(p, true, 0, 100, 20) == 12);
  // level 0, mode 1 (leading), ramp 0 (keeps default), threshold 100, warmup 100 / 20 ms
  const uint8_t expected[12] = {0, 0, 1, 0, 0, 0, 100, 0, 100, 0, 20, 0};
  CHECK(std::memcmp(p, expected, 12) == 0);
  build_stock_settings(p, false, 7, 0x1234, 0xabcd);
  CHECK(p[2] == 2 && p[3] == 0);         // trailing edge
  CHECK(p[4] == 7 && p[5] == 0);         // ramp step
  CHECK(p[8] == 0x34 && p[9] == 0x12);   // warmup level, little endian
  CHECK(p[10] == 0xcd && p[11] == 0xab); // warmup time
  CHECK(p[0] == 0 && p[1] == 0);         // level always 0 (settings ack guaranteed)
}

static void test_stock_poll() {
  const uint8_t payload[16] = {0x10, 0x00, 0xe8, 0x03, 0x34, 0x12, 0x78, 0x56, 0x34, 0x12,
                               0x31, 0x80, 0, 0, 0, 0};
  StockPoll s;
  CHECK(parse_stock_poll(payload, 16, s));
  CHECK(s.protection == STOCK_PROT_OVERCURRENT);
  CHECK(s.level == 1000);
  CHECK(s.measured_mv == 0x1234);
  CHECK(s.power_raw == 0x12345678u);
  CHECK(s.flags == (STOCK_FLAG_READY | STOCK_FLAG_60HZ | STOCK_FLAG_LEADING_EDGE | STOCK_FLAG_ZC_PB2));
  CHECK(!parse_stock_poll(payload, 15, s));
}

static void test_stock_power() {
  StockPowerCalibration none{};
  CHECK(std::isnan(stock_power_watts(1000, false, none)));  // never publish uncalibrated values
  StockPowerCalibration cal{1000000, 0, false};
  CHECK(near(stock_power_watts(60, false, cal), 60.0f));     // k = 1e6: 1 W per raw unit
  cal.k_apparent = 500000;
  CHECK(near(stock_power_watts(100, false, cal), 50.0f));
  CHECK(std::isnan(stock_power_watts(100, true, cal)));      // 60 Hz needs corr60hz
  cal.corr60hz = 1000;
  CHECK(near(stock_power_watts(100, true, cal), 70.0f));     // x 1.4 without bypass
  cal.bypass = true;
  CHECK(near(stock_power_watts(100, true, cal), 50.0f));
  cal.corr60hz = 900;
  CHECK(near(stock_power_watts(100, true, cal), 45.0f));
}

static void test_flash_policy() {
  // update: false never flashes.
  CHECK(decide_flash(false, FirmwareType::REPLACEMENT, 51, 7, Protocol::STOCK, 3, 111, true) ==
        FlashDecision::DISABLED);
  // Stock firmware is kept by default, even with update: true.
  CHECK(decide_flash(true, FirmwareType::REPLACEMENT, 51, 7, Protocol::STOCK, 3, 111, false) ==
        FlashDecision::KEEP_STOCK);
  CHECK(decide_flash(true, FirmwareType::REPLACEMENT, 51, 7, Protocol::STOCK, 3, 111, true) ==
        FlashDecision::FLASH);
  // A stock or reconstructed target on a device that already reports 3.111: no reflash.
  CHECK(decide_flash(true, FirmwareType::RECONSTRUCTED, 3, 111, Protocol::STOCK, 3, 111, false) ==
        FlashDecision::UP_TO_DATE);
  CHECK(decide_flash(true, FirmwareType::STOCK, 3, 111, Protocol::STOCK, 3, 111, false) ==
        FlashDecision::UP_TO_DATE);
  // Reconstructed target on a replacement device: restores the stock behaviour.
  CHECK(decide_flash(true, FirmwareType::RECONSTRUCTED, 3, 111, Protocol::REPLACEMENT, 51, 7, false) ==
        FlashDecision::FLASH);
  // Replacement upgrade on a replacement device (upstream behaviour).
  CHECK(decide_flash(true, FirmwareType::REPLACEMENT, 51, 7, Protocol::REPLACEMENT, 51, 6, false) ==
        FlashDecision::FLASH);
  CHECK(decide_flash(true, FirmwareType::REPLACEMENT, 51, 7, Protocol::REPLACEMENT, 51, 7, false) ==
        FlashDecision::UP_TO_DATE);
  // Silent STM32 (empty or broken flash): flashing allowed, as upstream.
  CHECK(decide_flash(true, FirmwareType::REPLACEMENT, 51, 7, Protocol::UNKNOWN, 0, 0, false) ==
        FlashDecision::FLASH);
}

int main() {
  test_detection_is_side_effect_free();
  test_detection_results();
  test_command_maps();
  test_stock_settings();
  test_stock_poll();
  test_stock_power();
  test_flash_policy();
  if (failures) {
    std::printf("%d failure(s)\n", failures);
    return 1;
  }
  std::printf("all protocol tests passed\n");
  return 0;
}
