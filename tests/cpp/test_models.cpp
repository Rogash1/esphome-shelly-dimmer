// Host unit tests for the Dimmer 1 helpers (shelly_protocol.h) and the shared brightness mapping
// (brightness.h).
// Build: g++ -std=c++20 -Wall -Wextra -Werror -I components/shelly_dimmer tests/cpp/test_models.cpp
#include "brightness.h"
#include "shelly_protocol.h"

#include <cmath>
#include <cstdio>
#include <cstring>

using namespace esphome::shelly_dimmer;
using namespace esphome::shelly_dimmer::proto;

static int failures = 0;
#define CHECK(cond)                                                \
  do {                                                             \
    if (!(cond)) {                                                 \
      std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
      failures++;                                                  \
    }                                                              \
  } while (0)

// ESPHome's remap<uint16_t, float> as used by component 1.0.0 (esphome/core/helpers.h).
template<typename T, typename U> static T esphome_remap(U value, U min, U max, T min_out, T max_out) {
  return (value - min) * (max_out - min_out) / (max - min) + min_out;
}
static float esphome_clamp(float v, float lo, float hi) { return v < lo ? lo : (hi < v ? hi : v); }

/// Component 1.0.0's convert_brightness_(), for the bit-identity check.
static uint16_t v100_convert(float brightness, const BrightnessTransform &t, uint16_t lo, uint16_t hi) {
  if (brightness == 0.0f)
    return 0;
  if (t) {
    const std::optional<float> x = t(brightness);
    if (x.has_value() && std::isfinite(*x))
      brightness = *x;
  }
  brightness = esphome_clamp(brightness, 0.0f, 1.0f);
  return esphome_remap<uint16_t, float>(brightness, 0.0f, 1.0f, lo, hi);
}

static void test_brightness_bit_identical_to_v100() {
  const BrightnessTransform transforms[] = {
      {},
      [](float x) -> std::optional<float> { return x * x; },
      [](float x) -> std::optional<float> {
        if (x < 0.02f)
          return {};
        return x * x;
      },
      [](float) -> std::optional<float> { return NAN; },
      [](float x) -> std::optional<float> { return 2.0f * x - 0.5f; },
  };
  const uint16_t ranges[][2] = {{0, 1000}, {50, 950}, {0, 100}, {100, 100}, {900, 100}};
  for (const auto &t : transforms) {
    for (const auto &r : ranges) {
      for (int i = 0; i <= 10000; i++) {
        const float b = static_cast<float>(i) / 10000.0f;
        CHECK(map_brightness(b, t, r[0], r[1]) == v100_convert(b, t, r[0], r[1]));
      }
    }
  }
  CHECK(map_brightness(0.0f, {}, 50, 950) == 0);
  CHECK(map_brightness(1.0f, {}, 50, 950) == 950);
  CHECK(map_brightness(0.5f, {}, 0, 1000) == 500);
}

static void test_d1_detection() {
  // The Dimmer 1 poll reply has 12 bytes; anything else is not identified.
  CHECK(detect_model(Model::DIMMER_1, true, 12, Protocol::UNKNOWN).protocol == Protocol::STOCK);
  CHECK(detect_model(Model::DIMMER_1, true, 16, Protocol::UNKNOWN).protocol == Protocol::UNKNOWN);
  CHECK(detect_model(Model::DIMMER_1, true, 17, Protocol::UNKNOWN).protocol == Protocol::UNKNOWN);
  CHECK(detect_model(Model::DIMMER_1, false, 0, Protocol::UNKNOWN).protocol == Protocol::UNKNOWN);
  CHECK(detect_model(Model::DIMMER_1, true, 12, Protocol::STOCK).protocol == Protocol::STOCK);
  // The Dimmer 2 path is detect() unchanged.
  for (int len = 0; len < 256; len++) {
    for (Protocol f : {Protocol::UNKNOWN, Protocol::REPLACEMENT, Protocol::STOCK}) {
      const Detection a = detect_model(Model::DIMMER_2, true, static_cast<uint8_t>(len), f);
      const Detection b = detect(true, static_cast<uint8_t>(len), f);
      CHECK(a.protocol == b.protocol && a.forced_mismatch == b.forced_mismatch && a.answered == b.answered);
    }
  }
}

static void test_d1_poll() {
  // error 1, level 500, pulses 3850, debug 0x11223344 (little endian, as the STM32 sends it).
  const uint8_t p[12] = {0x01, 0x00, 0xF4, 0x01, 0x0A, 0x0F, 0x00, 0x00, 0x44, 0x33, 0x22, 0x11};
  D1Poll poll;
  CHECK(parse_d1_poll(p, 12, poll));
  CHECK(poll.error == 1 && poll.level == 500 && poll.pulses == 3850 && poll.debug == 0x11223344);
  CHECK(!parse_d1_poll(p, 11, poll));
  // Power = K / pulses; Shelly's default K gives 500 W at 3850.
  CHECK(std::fabs(d1_power_watts(3850, D1_DEFAULT_K_PULSE) - 500.0f) < 1e-3f);
  CHECK(d1_power_watts(0, D1_DEFAULT_K_PULSE) == 0.0f);
  CHECK(d1_power_watts(1, D1_DEFAULT_K_PULSE) == 0.0f);
  CHECK(d1_power_watts(100, 0) == 0.0f);
}

static void test_d1_settings() {
  uint8_t out[D1_SETTINGS_SIZE];
  CHECK(build_d1_settings(out, false, 5, 100, 20) == 10);
  const uint8_t expect[] = {0x00, 0x00, 0x02, 0x00, 0x05, 0x00, 0x64, 0x00, 0x14, 0x00};
  CHECK(std::memcmp(out, expect, 10) == 0);
  build_d1_settings(out, true, 0, 0, 0);
  CHECK(out[2] == 1 && out[4] == 0);
  // The Dimmer 2 frame is 12 bytes (it has the zero-cross threshold): never mixed up.
  CHECK(D1_SETTINGS_SIZE != STOCK_SETTINGS_SIZE);
}

int main() {
  test_brightness_bit_identical_to_v100();
  test_d1_detection();
  test_d1_poll();
  test_d1_settings();
  if (failures == 0)
    std::printf("all model tests passed\n");
  return failures == 0 ? 0 : 1;
}
