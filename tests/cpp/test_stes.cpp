// Host unit tests for components/shelly_dimmer/stes_protocol.h (Dimmer Gen3 / Gen4 / Gen4 US).
// Build: g++ -std=c++20 -Wall -Wextra -Werror -I components/shelly_dimmer tests/cpp/test_stes.cpp
//
// Written from the documented interface only (docs/STES_PROTOCOL.md):
//   frame   AA 55 LEN CMD DATA CS, LEN = 1 + len(DATA), LEN + CMD + DATA + CS == 0 (mod 256)
//   reply   CMD | 0x80, STATUS first; requests carry at most 13 data bytes
// The golden frames below were worked out by hand from that rule.
#include "stes_protocol.h"

#include <cmath>
#include <cstdio>
#include <cstring>
#include <vector>

using namespace esphome::shelly_dimmer::stes;

static int failures = 0;
#define CHECK(cond)                                                \
  do {                                                             \
    if (!(cond)) {                                                 \
      std::printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
      failures++;                                                  \
    }                                                              \
  } while (0)

static bool feed_all(Parser &p, const std::vector<uint8_t> &bytes, Reply &out) {
  bool got = false;
  for (uint8_t b : bytes) {
    if (p.feed(b))
      got = decode_reply(p.frame(), p.frame_len(), out);
  }
  return got;
}

static void test_golden_requests() {
  uint8_t f[MAX_REQUEST_LEN + 4];
  const uint8_t zero = 0;
  // Version query with hw_rev 0: 02 + 30 + 00 = 0x32 -> CS 0xCE.
  CHECK(build_frame(f, CMD_VERSION, &zero, 1) == 6);
  const uint8_t version_req[] = {0xAA, 0x55, 0x02, 0x30, 0x00, 0xCE};
  CHECK(std::memcmp(f, version_req, 6) == 0);
  // Read state, channel 0: 02 + 60 = 0x62 -> 0x9E.
  build_frame(f, CMD_GET_STATE, &zero, 1);
  const uint8_t state_req[] = {0xAA, 0x55, 0x02, 0x60, 0x00, 0x9E};
  CHECK(std::memcmp(f, state_req, 6) == 0);
  // Measurement, channel 0: 02 + 65 = 0x67 -> 0x99.
  build_frame(f, CMD_MEASURE, &zero, 1);
  const uint8_t meas_req[] = {0xAA, 0x55, 0x02, 0x65, 0x00, 0x99};
  CHECK(std::memcmp(f, meas_req, 6) == 0);
  // Set level 500 (01 F4), 1.0 s (00 0A), gamma 1.0 (0x32):
  // 07 + 61 + 00 + 01 + F4 + 00 + 0A + 32 = 0x199 -> low byte 99 -> CS 0x67.
  uint8_t set[6];
  CHECK(build_set_level(set, 500, 10, 1.0f) == 6);
  CHECK(build_frame(f, CMD_SET_LEVEL, set, 6) == 11);
  const uint8_t set_req[] = {0xAA, 0x55, 0x07, 0x61, 0x00, 0x01, 0xF4, 0x00, 0x0A, 0x32, 0x67};
  CHECK(std::memcmp(f, set_req, 11) == 0);
  // Documented size limit: 13 data bytes; reply command bytes are never built.
  uint8_t big[14] = {};
  CHECK(build_frame(f, CMD_GET_STATE, big, 13) == 18);
  CHECK(build_frame(f, CMD_GET_STATE, big, 14) == 0);
  CHECK(build_frame(f, 0x80 | CMD_VERSION, &zero, 1) == 0);
}

static void test_checksum_rule() {
  // Every built frame satisfies the documented rule.
  uint8_t f[MAX_REQUEST_LEN + 4];
  for (unsigned len = 0; len <= 13; len++) {
    uint8_t data[13];
    for (unsigned i = 0; i < len; i++)
      data[i] = static_cast<uint8_t>(0x37 * (i + 1) + len);
    const size_t n = build_frame(f, CMD_GET_STATE, data, len);
    CHECK(n == len + 5);
    uint8_t sum = 0;
    for (size_t i = 2; i < n; i++)
      sum = static_cast<uint8_t>(sum + f[i]);
    CHECK(sum == 0);
    CHECK(f[2] == len + 1);
  }
}

static void test_version_replies() {
  Parser p;
  Reply r;
  uint8_t v0 = 0xff, v1 = 0xff;
  // EU firmware [0, 20]: B0 status 00, 00 14 -> 04 + B0 + 00 + 00 + 14 = 0xC8 -> CS 0x38.
  CHECK(feed_all(p, {0xAA, 0x55, 0x04, 0xB0, 0x00, 0x00, 0x14, 0x38}, r));
  CHECK(r.cmd == CMD_VERSION && r.status == STATUS_OK && r.data_len == 2);
  CHECK(parse_version(r, v0, v1) && v0 == 0 && v1 == 20);
  // US firmware [60, 20]: 04 + B0 + 00 + 3C + 14 = 0x104 -> CS 0xFC.
  CHECK(feed_all(p, {0xAA, 0x55, 0x04, 0xB0, 0x00, 0x3C, 0x14, 0xFC}, r));
  CHECK(parse_version(r, v0, v1) && v0 == 60 && v1 == 20);
  // Rejected as malformed: error status (status only), one version byte, three version bytes.
  CHECK(feed_all(p, {0xAA, 0x55, 0x02, 0xB0, 0x10, 0x3E}, r));  // 02 + B0 + 10 = 0xC2
  CHECK(!parse_version(r, v0, v1));
  CHECK(feed_all(p, {0xAA, 0x55, 0x03, 0xB0, 0x00, 0x00, 0x4D}, r));
  CHECK(!parse_version(r, v0, v1));
  CHECK(feed_all(p, {0xAA, 0x55, 0x05, 0xB0, 0x00, 0x00, 0x14, 0x01, 0x36}, r));
  CHECK(!parse_version(r, v0, v1));
  // A version-shaped reply to another command is not a version.
  CHECK(feed_all(p, {0xAA, 0x55, 0x04, 0xE0, 0x00, 0x00, 0x14, 0x08}, r));
  CHECK(!parse_version(r, v0, v1));
}

static void test_state_and_measurement() {
  Parser p;
  Reply r;
  State s;
  Measurement m;
  // 0x60 reply: status 0, ch 0, DimmerStatus 1, condition 0x08 (uncalibrated), 500, 450.
  // 09 + E0 + 00 + 00 + 01 + 08 + 01 + F4 + 01 + C2 = 0x2AA -> AA -> CS 0x56.
  CHECK(feed_all(p, {0xAA, 0x55, 0x09, 0xE0, 0x00, 0x00, 0x01, 0x08, 0x01, 0xF4, 0x01, 0xC2, 0x56}, r));
  CHECK(parse_state(r, s));
  CHECK(s.channel == 0 && s.dimmer_status == 1 && s.condition == COND_UNCALIBRATED);
  CHECK(s.requested_level == 500 && s.actual_level == 450);
  // Refused set (status 0x12) with the protection latch bit: still a valid block.
  // 09 + E1 + 12 + 00 + 00 + 02 + 03 + E8 + 00 + 00 = 0x1E9 -> E9 -> CS 0x17.
  CHECK(feed_all(p, {0xAA, 0x55, 0x09, 0xE1, 0x12, 0x00, 0x00, 0x02, 0x03, 0xE8, 0x00, 0x00, 0x17}, r));
  CHECK(parse_state(r, s));
  CHECK(s.status == STATUS_REFUSED && (s.condition & COND_PROTECTION_LATCH));
  // 0x65 reply: 1234 dW, 230 V, 537 mA.
  // 09 + E5 + 00 + 00 + 04 + D2 + 00 + E6 + 02 + 19 = 0x2C5 -> C5 -> CS 0x3B.
  CHECK(feed_all(p, {0xAA, 0x55, 0x09, 0xE5, 0x00, 0x00, 0x04, 0xD2, 0x00, 0xE6, 0x02, 0x19, 0x3B}, r));
  CHECK(parse_measurement(r, m));
  CHECK(std::fabs(m.power_w - 123.4f) < 1e-3f && m.voltage_v == 230.0f && std::fabs(m.current_a - 0.537f) < 1e-6f);
  // Status-only replies are neither.
  CHECK(feed_all(p, {0xAA, 0x55, 0x02, 0xE0, 0x10, 0x0E}, r));
  CHECK(!parse_state(r, s));
  CHECK(feed_all(p, {0xAA, 0x55, 0x02, 0xE5, 0x11, 0x08}, r));
  CHECK(!parse_measurement(r, m));
}

static void test_parser_robustness() {
  Parser p;
  Reply r;
  // Text, a lone header byte, a doubled header, then a frame with a wrong checksum: nothing.
  std::vector<uint8_t> noise = {'S', 'T', 'E', 'S', '\r', '\n', 0xAA, 0x00, 0xAA, 0xAA, 0x55, 0x04, 0xB0, 0x00, 0x00, 0x14, 0x39};
  int frames = 0;
  for (uint8_t b : noise)
    frames += p.feed(b) ? 1 : 0;
  CHECK(frames == 0);
  // The next good frame is still found.
  CHECK(feed_all(p, {0xAA, 0x55, 0x04, 0xB0, 0x00, 0x00, 0x14, 0x38}, r));
  // A request (no reply flag) is not a reply.
  CHECK(!feed_all(p, {0xAA, 0x55, 0x02, 0x30, 0x00, 0xCE}, r));
}

static void test_set_level_clamps() {
  uint8_t d[6];
  build_set_level(d, 1500, 0, 0.0f);  // level <= 1000, td >= 1, gamma >= 0.4 (byte 20)
  CHECK(d[1] == 0x03 && d[2] == 0xE8 && d[3] == 0 && d[4] == 1 && d[5] == 20);
  build_set_level(d, 0, 65535, 9.0f);  // td <= 2000, gamma <= 4.0 (byte 200)
  CHECK(d[1] == 0 && d[2] == 0 && d[3] == 0x07 && d[4] == 0xD0 && d[5] == 200);
  build_set_level(d, 1, 15, NAN);
  CHECK(d[2] == 1 && d[4] == 15 && d[5] == 20);
}

static void test_only_safe_commands() {
  int allowed = 0;
  for (int c = 0; c < 256; c++)
    allowed += is_allowed_command(static_cast<uint8_t>(c)) ? 1 : 0;
  CHECK(allowed == 5);
  CHECK(is_allowed_command(CMD_VERSION) && is_allowed_command(CMD_GET_STATE) && is_allowed_command(CMD_SET_LEVEL) &&
        is_allowed_command(CMD_SET_RESET) && is_allowed_command(CMD_MEASURE));
  CHECK(!is_allowed_command(CMD_SET_CONFIG) && !is_allowed_command(CMD_CALIBRATE) &&
        !is_allowed_command(CMD_GET_CONFIG));
}

int main() {
  test_golden_requests();
  test_checksum_rule();
  test_version_replies();
  test_state_and_measurement();
  test_parser_robustness();
  test_set_level_clamps();
  test_only_safe_commands();
  if (failures == 0)
    std::printf("all STES tests passed\n");
  return failures == 0 ? 0 : 1;
}
