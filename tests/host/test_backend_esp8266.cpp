// Host tests of the real Dimmer 1 / Dimmer 2 backend (components/shelly_dimmer/shelly_dimmer.cpp)
// against a simulated STM32 on a recording UART.  Built three times by tests/test_host_backends.py
// with different configured firmware (the configured firmware is a compile-time define, as in a
// real build):
//   CFG_D2_STOCK        model dimmer2, firmware stock 3.111, update: false
//   CFG_D2_REPL_UPDATE  model dimmer2, firmware replacement 51.7, update: true, replace_stock: true
//   CFG_D1              model dimmer1, firmware stock 2.58
//
// The simulated coprocessor is written from the documented interface (docs/STOCK_PROTOCOL.md,
// docs/DIMMER1_PROTOCOL.md): frame 01 seq cmd len payload sum16_be 04, reply echoes seq and cmd.
#include "shelly_dimmer.h"

#include <algorithm>
#include <cstdio>
#include <set>
#include <string>

using namespace esphome;
using namespace esphome::shelly_dimmer;
using namespace esphome::shelly_dimmer::proto;

static int failures = 0;
static const char *current = "";
#define CHECK(cond)                                                               \
  do {                                                                            \
    if (!(cond)) {                                                                \
      std::printf("FAIL [%s] %s:%d: %s\n", current, __FILE__, __LINE__, #cond); \
      failures++;                                                                 \
    }                                                                             \
  } while (0)

/// Simulated Dimmer 1 / Dimmer 2 coprocessor.
struct Stm {
  int poll_len = STOCK_POLL_SIZE;  // payload length of the poll reply; -1 = no reply
  bool answer_version = true;
  std::vector<uint8_t> version = {111, 3};  // version reply payload: minor, major
  std::vector<uint8_t> commands;            // command bytes received in frames

  void operator()(const uint8_t *d, size_t n) {
    if (n < 7 || d[0] != 0x01 || d[n - 1] != 0x04 || d[3] + 7u != n)
      return;  // not a frame (e.g. bootloader traffic): no answer
    const uint8_t seq = d[1], cmd = d[2];
    this->commands.push_back(cmd);
    std::vector<uint8_t> payload;
    if (cmd == CMD_POLL) {
      if (this->poll_len < 0)
        return;
      payload.assign(this->poll_len, 0);
      if (this->poll_len == STOCK_POLL_SIZE)
        payload[11] = 0x80;  // stock: start-up calibration finished (ready flag)
    } else if (cmd == STOCK_CMD_VERSION || cmd == REPLACEMENT_CMD_VERSION) {
      if (!this->answer_version)
        return;
      payload = this->version;
    } else {
      payload = {0x01};
    }
    std::vector<uint8_t> f = {0x01, seq, cmd, static_cast<uint8_t>(payload.size())};
    f.insert(f.end(), payload.begin(), payload.end());
    uint16_t sum = 0;
    for (size_t i = 1; i < f.size(); i++)
      sum += f[i];
    f.push_back(sum >> 8);
    f.push_back(sum & 0xff);
    f.push_back(0x04);
    sim.rx.insert(sim.rx.end(), f.begin(), f.end());
  }
};

struct Rig {
  GPIOPin nrst{"NRST"}, boot0{"BOOT0"};
  ShellyDimmer dimmer;
  light::LightState state;
  binary_sensor::BinarySensor protection;
  Stm stm;

  explicit Rig(const Stm &s) : stm(s) {
    sim.reset();
    sim.on_write = [this](const uint8_t *d, size_t n) { this->stm(d, n); };
    dimmer.set_nrst_pin(&nrst);
    dimmer.set_boot0_pin(&boot0);
#if defined(CFG_D1)
    dimmer.set_model(Model::DIMMER_1);
    dimmer.set_firmware_type(FirmwareType::STOCK);
#elif defined(CFG_D2_STOCK)
    dimmer.set_firmware_type(FirmwareType::STOCK);
#else
    dimmer.set_firmware_type(FirmwareType::REPLACEMENT);
    dimmer.set_update(true);
    dimmer.set_replace_stock_firmware(true);
#endif
    dimmer.set_protection_fault_binary_sensor(&protection);
    // The light restored "on" before the output's setup ran.
    state.on = true;
    state.brightness = 0.6f;
    dimmer.setup_state(&state);
  }
  bool boot0_raised() const { return std::count(sim.gpio.begin(), sim.gpio.end(), std::string("BOOT0=1")) > 0; }
  bool logged(const char *text) const {
    return std::any_of(sim.log.begin(), sim.log.end(), [text](const std::string &l) { return l.find(text) != std::string::npos; });
  }
};

/// Setup must fail permanently, with only identification traffic, and nothing afterwards.
static void expect_rejected(const char *name, const Stm &s, const char *log_text) {
  current = name;
  Rig r(s);
  r.dimmer.setup();
  CHECK(r.dimmer.is_failed());
  CHECK(r.dimmer.poller_stopped());
  CHECK(!r.boot0_raised());  // never the bootloader, whatever update / replace_stock_firmware say
  CHECK(r.logged(log_text));
  CHECK(r.logged("Coprocessor (STM32) firmware version"));
  // Only polls and version queries were sent during identification.
  for (uint8_t c : r.stm.commands)
    CHECK(c == CMD_POLL || c == STOCK_CMD_VERSION || c == REPLACEMENT_CMD_VERSION);
  // Nothing at all after the failure: periodic update, brightness changes, restored state, config dump.
  const size_t tx = sim.tx.size();
  for (int i = 0; i < 5; i++) {
    sim.now += 10000;
    r.dimmer.update();
  }
  r.state.on = true;
  r.state.brightness = 0.9f;
  r.dimmer.write_state(&r.state);
  r.state.on = false;
  r.dimmer.write_state(&r.state);
  r.dimmer.dump_config();
  CHECK(sim.tx.size() == tx);
  CHECK(!r.boot0_raised());
}

/// Setup must succeed and the light must then be driven (positive control).
static void expect_accepted(const char *name, const Stm &s, uint8_t switch_cmd) {
  current = name;
  Rig r(s);
  r.dimmer.setup();
  CHECK(!r.dimmer.is_failed());
  CHECK(!r.boot0_raised());
  CHECK(std::count(r.stm.commands.begin(), r.stm.commands.end(), STOCK_CMD_SETTINGS) == 1);
  r.stm.commands.clear();
  r.state.brightness = 0.3f;
  r.dimmer.write_state(&r.state);
  CHECK(std::count(r.stm.commands.begin(), r.stm.commands.end(), switch_cmd) == 1);
  r.dimmer.update();
  CHECK(std::count(r.stm.commands.begin(), r.stm.commands.end(), CMD_POLL) >= 1);
}

static Stm stock(uint8_t major, uint8_t minor) {
  Stm s;
  s.version = {minor, major};
  return s;
}
[[maybe_unused]] static Stm replacement(uint8_t major, uint8_t minor) {
  Stm s;
  s.poll_len = REPLACEMENT_POLL_SIZE;
  s.version = {minor, major};
  return s;
}

int main() {
#if defined(CFG_D2_STOCK)
  // Supported (hardware-validated stock, and a supported replacement release that differs from
  // the configured firmware: kept and driven, with a warning).
  expect_accepted("d2 stock 3.111", stock(3, 111), STOCK_CMD_SWITCH);
  expect_accepted("d2 replacement 51.5 (configured stock)", replacement(51, 5), REPLACEMENT_CMD_SWITCH);
  // Unknown newer / older versions of the same protocol.
  expect_rejected("d2 stock newer 3.112", stock(3, 112), "Unsupported coprocessor firmware");
  expect_rejected("d2 stock older 3.100", stock(3, 100), "Unsupported coprocessor firmware");
  expect_rejected("d2 replacement newer 52.0", replacement(52, 0), "Unsupported coprocessor firmware");
  expect_rejected("d2 replacement older 51.4", replacement(51, 4), "Unsupported coprocessor firmware");
  // Ambiguous: a known version number under the other protocol.
  expect_rejected("d2 stock protocol reports 51.6", stock(51, 6), "Unsupported coprocessor firmware");
  expect_rejected("d2 replacement protocol reports 3.111", replacement(3, 111), "Unsupported coprocessor firmware");
  // The Dimmer 1 firmware on a board configured as Dimmer 2.
  {
    Stm s = stock(2, 58);
    s.poll_len = D1_POLL_SIZE;
    expect_rejected("d2 board answers like dimmer 1", s, "could not be identified");
  }
  // Missing, malformed and unrecognised identification replies.
  {
    Stm s = stock(3, 111);
    s.answer_version = false;
    expect_rejected("d2 version reply missing", s, "could not be determined");
    s = stock(3, 111);
    s.version = {111};
    expect_rejected("d2 version reply malformed (1 byte)", s, "could not be determined");
    s = stock(0, 0);
    expect_rejected("d2 version 0.0", s, "could not be determined");
    s = stock(3, 111);
    s.poll_len = -1;
    expect_rejected("d2 no poll reply", s, "could not be identified");
    s.poll_len = 5;
    expect_rejected("d2 unrecognised poll reply", s, "could not be identified");
  }
#elif defined(CFG_D2_REPL_UPDATE)
  // update: true and replace_stock_firmware: true never bypass the allowlist.
  expect_rejected("d2 update: unknown replacement 51.3", replacement(51, 3), "Unsupported coprocessor firmware");
  expect_rejected("d2 update: unknown replacement 99.0", replacement(99, 0), "Unsupported coprocessor firmware");
  expect_rejected("d2 update: unknown stock 3.112", stock(3, 112), "Unsupported coprocessor firmware");
  {
    Stm s = replacement(51, 7);
    s.answer_version = false;
    expect_rejected("d2 update: version unknown", s, "could not be determined");
    s.poll_len = -1;
    expect_rejected("d2 update: no reply at all", s, "could not be identified");
  }
  // Positive controls: the configured firmware already runs -> no update; a supported older
  // release -> the update is attempted (BOOT0 raised).  The simulated STM32 has no bootloader,
  // so the update fails, and the component fails instead of running unvalidated firmware.
  expect_accepted("d2 update: 51.7 already running", replacement(51, 7), REPLACEMENT_CMD_SWITCH);
  {
    current = "d2 update: supported 51.5 is updated";
    Rig r(replacement(51, 5));
    r.dimmer.setup();
    CHECK(r.boot0_raised());
    CHECK(r.dimmer.is_failed());
    CHECK(r.logged("update failed"));
  }
#elif defined(CFG_D1)
  {
    Stm s = stock(2, 58);
    s.poll_len = D1_POLL_SIZE;
    expect_accepted("d1 stock 2.58", s, STOCK_CMD_SWITCH);
    s.version = {59, 2};
    expect_rejected("d1 newer 2.59", s, "Unsupported coprocessor firmware");
    s.version = {57, 2};
    expect_rejected("d1 older 2.57", s, "Unsupported coprocessor firmware");
    s.version = {111, 3};
    expect_rejected("d1 reports dimmer 2 version 3.111", s, "Unsupported coprocessor firmware");
    s.version = {58};
    expect_rejected("d1 version reply malformed", s, "could not be determined");
    s.version = {58, 2};
    s.answer_version = false;
    expect_rejected("d1 version reply missing", s, "could not be determined");
    Stm d2 = stock(3, 111);  // a Dimmer 2 STM32 (16-byte poll) on a board configured as Dimmer 1
    expect_rejected("d1 board answers like dimmer 2", d2, "could not be identified");
    s.answer_version = true;
    s.poll_len = -1;
    expect_rejected("d1 no poll reply", s, "could not be identified");
  }
#endif
  if (failures == 0)
    std::printf("all ESP8266 backend tests passed\n");
  return failures == 0 ? 0 : 1;
}
