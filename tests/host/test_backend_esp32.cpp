// Host tests of the real Gen3 / Gen4 / Gen4 US backend (components/shelly_dimmer/
// shelly_stes_dimmer.cpp) against a simulated coprocessor on a recording UART.
//
// The simulated coprocessor follows the documented interface only (docs/STES_PROTOCOL.md):
// frame AA 55 LEN CMD DATA CS with LEN + CMD + DATA + CS == 0 (mod 256); a reply carries
// CMD | 0x80 and a STATUS byte first.
#include "shelly_stes_dimmer.h"

#include <algorithm>
#include <cstdio>
#include <string>
#include <vector>

using namespace esphome;
using namespace esphome::shelly_dimmer;

static int failures = 0;
static std::string current;
#define CHECK(cond)                                                                       \
  do {                                                                                    \
    if (!(cond)) {                                                                        \
      std::printf("FAIL [%s] %s:%d: %s\n", current.c_str(), __FILE__, __LINE__, #cond); \
      failures++;                                                                         \
    }                                                                                     \
  } while (0)

static std::vector<uint8_t> frame(uint8_t cmd, std::vector<uint8_t> body) {
  std::vector<uint8_t> f = {0xAA, 0x55, static_cast<uint8_t>(body.size() + 1), cmd};
  f.insert(f.end(), body.begin(), body.end());
  uint8_t sum = 0;
  for (size_t i = 2; i < f.size(); i++)
    sum += f[i];
  f.push_back(static_cast<uint8_t>(-sum));
  return f;
}

/// Simulated STES coprocessor.
struct Coproc {
  bool answer_version = true;
  std::vector<uint8_t> version_reply = {0x00, 0x00, 20};  // STATUS, version bytes
  std::vector<uint8_t> raw_version_reply;                 // if set: sent instead (e.g. corrupt)
  std::vector<uint8_t> commands;

  void operator()(const uint8_t *d, size_t n) {
    if (n < 5 || d[0] != 0xAA || d[1] != 0x55 || d[2] + 4u != n)
      return;
    uint8_t sum = 0;
    for (size_t i = 2; i < n; i++)
      sum += d[i];
    if (sum != 0)
      return;
    const uint8_t cmd = d[3];
    this->commands.push_back(cmd);
    std::vector<uint8_t> reply;
    switch (cmd) {
      case 0x30:
        if (!this->answer_version)
          return;
        reply = this->raw_version_reply.empty() ? frame(0xB0, this->version_reply) : this->raw_version_reply;
        break;
      case 0x60:
      case 0x61:
      case 0x62:
        reply = frame(cmd | 0x80, {0x00, 0x00, 0x01, 0x00, 0x01, 0xF4, 0x01, 0xF4});
        break;
      case 0x65:
        reply = frame(0xE5, {0x00, 0x00, 0x00, 0x64, 0x00, 0xE6, 0x00, 0x32});
        break;
      default:
        reply = frame(cmd | 0x80, {0x10});
    }
    sim.rx.insert(sim.rx.end(), reply.begin(), reply.end());
  }
};

struct Rig {
  GPIOPin nrst{"NRST"}, boot0{"BOOT0"};
  ShellyStesDimmer dimmer;
  light::LightState state;
  Coproc cop;

  Rig(proto::Model model, const Coproc &c) : cop(c) {
    sim.reset();
    sim.on_write = [this](const uint8_t *d, size_t n) { this->cop(d, n); };
    dimmer.set_model(model);
    dimmer.set_nrst_pin(&nrst);
    dimmer.set_boot0_pin(&boot0);
    dimmer.setup_state(&state);
    // A restored "on" state reaches the output before its setup.
    state.on = true;
    state.brightness = 0.5f;
    dimmer.write_state(&state);
  }
  void run(int loops) {
    for (int i = 0; i < loops; i++) {
      sim.now += 5;
      dimmer.loop();
    }
  }
  bool gpio(const char *event) const { return std::count(sim.gpio.begin(), sim.gpio.end(), std::string(event)) > 0; }
  bool logged(const char *text) const {
    return std::any_of(sim.log.begin(), sim.log.end(), [text](const std::string &l) { return l.find(text) != std::string::npos; });
  }
};

static void expect_rejected(proto::Model model, const std::string &name, const Coproc &c, const char *log_text) {
  current = std::string(proto::model_to_string(model)) + ": " + name;
  Rig r(model, c);
  r.dimmer.setup();
  CHECK(r.dimmer.is_failed());
  CHECK(r.dimmer.poller_stopped());
  CHECK(!r.dimmer.is_ready());
  CHECK(r.logged(log_text));
  CHECK(r.logged("Coprocessor firmware version"));
  CHECK(!r.gpio("BOOT0=1"));
  CHECK(!r.gpio("NRST=0"));  // the coprocessor is never reset (its protection latch is left alone)
  // Only version queries were sent.
  for (uint8_t cmd : r.cop.commands)
    CHECK(cmd == 0x30);
  // Nothing after the failure: loop, periodic update, brightness, restored state, protection reset.
  const size_t tx = sim.tx.size();
  for (int i = 0; i < 3; i++) {
    sim.now += 5000;
    r.dimmer.update();
    r.run(200);
  }
  r.state.brightness = 1.0f;
  r.dimmer.write_state(&r.state);
  r.dimmer.reset_protection();
  r.run(200);
  r.dimmer.dump_config();
  CHECK(sim.tx.size() == tx);
}

static void expect_accepted(proto::Model model, const std::string &name, const Coproc &c) {
  current = std::string(proto::model_to_string(model)) + ": " + name;
  Rig r(model, c);
  r.dimmer.setup();
  CHECK(!r.dimmer.is_failed());
  CHECK(r.dimmer.is_ready());
  CHECK(!r.gpio("NRST=0"));
  r.run(200);
  // The restored level is applied once, then state and measurement are polled.
  CHECK(std::count(r.cop.commands.begin(), r.cop.commands.end(), 0x61) == 1);
  CHECK(std::count(r.cop.commands.begin(), r.cop.commands.end(), 0x60) >= 1);
  CHECK(std::count(r.cop.commands.begin(), r.cop.commands.end(), 0x65) >= 1);
  // Never sent automatically: protection reset, config write, calibration.
  for (uint8_t forbidden : {0x62, 0x63, 0x64, 0x66})
    CHECK(std::count(r.cop.commands.begin(), r.cop.commands.end(), forbidden) == 0);
  // reset_protection() only on request.
  r.dimmer.reset_protection();
  r.run(200);
  CHECK(std::count(r.cop.commands.begin(), r.cop.commands.end(), 0x62) == 1);
}

static Coproc version(uint8_t v0, uint8_t v1) {
  Coproc c;
  c.version_reply = {0x00, v0, v1};
  return c;
}

int main() {
  struct M {
    proto::Model model;
    uint8_t v0;      // supported version byte 0 for this model
    uint8_t other;   // version byte 0 of the other region
  };
  const M models[] = {{proto::Model::GEN3, 0, 60}, {proto::Model::GEN4, 0, 60}, {proto::Model::GEN4_US, 60, 0}};
  for (const M &m : models) {
    expect_accepted(m.model, "supported firmware", version(m.v0, 20));
    expect_rejected(m.model, "newer version", version(m.v0, 21), "Unsupported coprocessor firmware");
    expect_rejected(m.model, "older version", version(m.v0, 19), "Unsupported coprocessor firmware");
    expect_rejected(m.model, "other region's firmware", version(m.other, 20), "Unsupported coprocessor firmware");
    expect_rejected(m.model, "unknown region byte", version(1, 20), "Unsupported coprocessor firmware");
    Coproc c = version(m.v0, 20);
    c.version_reply = {0x10};  // unknown-command status
    expect_rejected(m.model, "error status", c, "Malformed coprocessor version reply");
    c.version_reply = {0x00, m.v0};  // one version byte
    expect_rejected(m.model, "short version", c, "Malformed coprocessor version reply");
    c.version_reply = {0x00, m.v0, 20, 0x01};  // extra byte: ambiguous
    expect_rejected(m.model, "long version", c, "Malformed coprocessor version reply");
    c = version(m.v0, 20);
    c.answer_version = false;
    expect_rejected(m.model, "no reply", c, "could not be identified");
    c = version(m.v0, 20);
    c.raw_version_reply = frame(0xB0, {0x00, m.v0, 20});
    c.raw_version_reply.back() ^= 0x01;  // bad checksum
    expect_rejected(m.model, "corrupt reply", c, "could not be identified");
    c.raw_version_reply = frame(0xE0, {0x00, m.v0, 20});  // reply to a different command
    expect_rejected(m.model, "reply to another command", c, "could not be identified");
    c.raw_version_reply = {'S', 'T', 'E', 'S', '\r', '\n'};  // text only
    expect_rejected(m.model, "garbage", c, "could not be identified");
  }
  if (failures == 0)
    std::printf("all ESP32 backend tests passed\n");
  return failures == 0 ? 0 : 1;
}
