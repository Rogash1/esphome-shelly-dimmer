#pragma once

// Protocol logic of the Shelly Dimmer 2 STM32 coprocessor, kept free of ESPHome
// dependencies so it can be unit-tested on the host (see tests/cpp).
//
// Two host protocols exist.  Both use the same frame
//   0x01, id, cmd, len, payload[len], sum16_be(id..payload), 0x04
// but different command maps:
//   replacement (jamesturton/shelly-dimmer-stm32 v51.x): switch 0x01, poll 0x10 (17 bytes),
//                version 0x11, settings 0x20 (10 bytes)
//   stock (Shelly firmware 1.14.0, STM32 version 3.111): version 0x01, switch 0x02,
//                poll 0x10 (16 bytes), settings 0x20 (12 bytes)
// Poll (0x10) is the only command that both firmwares read without changing any state, so it is
// the only command used before the protocol is known.

#include "compat_generated.h"
#include <cmath>
#include <cstddef>
#include <cstdint>

namespace esphome::shelly_dimmer::proto {

/// Host protocol spoken by the STM32 firmware.
enum class Protocol : uint8_t {
  UNKNOWN = 0,
  /// Open-source replacement firmware (jamesturton/shelly-dimmer-stm32, v51.x).
  REPLACEMENT = 1,
  /// Stock firmware of Shelly Dimmer 2 firmware 1.14.0 (STM32 version 3.111).
  STOCK = 2,
};

/// Firmware the configuration expects on the STM32.
enum class FirmwareType : uint8_t {
  /// Replacement firmware (v51.x).
  REPLACEMENT = 0,
  /// Stock firmware as shipped by Shelly (3.111).
  STOCK = 1,
  /// Image built from the source reconstruction; byte-identical to the stock firmware (3.111).
  RECONSTRUCTED = 2,
};

// Shared command.
constexpr uint8_t CMD_POLL = 0x10;

// Replacement firmware.
constexpr uint8_t REPLACEMENT_CMD_SWITCH = 0x01;
constexpr uint8_t REPLACEMENT_CMD_VERSION = 0x11;
constexpr uint8_t REPLACEMENT_CMD_SETTINGS = 0x20;
constexpr uint8_t REPLACEMENT_POLL_SIZE = 17;
constexpr uint8_t REPLACEMENT_SETTINGS_SIZE = 10;

// Stock firmware.
constexpr uint8_t STOCK_CMD_VERSION = 0x01;
constexpr uint8_t STOCK_CMD_SWITCH = 0x02;
constexpr uint8_t STOCK_CMD_SETTINGS = 0x20;
constexpr uint8_t STOCK_POLL_SIZE = 16;
constexpr uint8_t STOCK_SETTINGS_SIZE = 12;
constexpr uint8_t STOCK_VERSION_MAJOR = 3;
constexpr uint8_t STOCK_VERSION_MINOR = 111;
/// Zero-cross debounce threshold x10 (firmware default: 10 samples).
constexpr uint16_t STOCK_ZC_THRESHOLD_X10 = 100;

// Stock poll, protection flags.  The STM32 latches these and switches the output off by itself.
constexpr uint16_t STOCK_PROT_MAINS_FREQUENCY = 1u << 0;
// Bit 4: latched when the ADC peak stays near full scale for more than 9 captures.  Commonly read
// as over-current; the electrical meaning is not hardware-verified, so it is reported as a
// generic protection fault.
constexpr uint16_t STOCK_PROT_PEAK_LIMIT = 1u << 4;
// Stock poll, status flags.
constexpr uint16_t STOCK_FLAG_ZC_PB2 = 1u << 0;
constexpr uint16_t STOCK_FLAG_SHAPE = 1u << 1;
constexpr uint16_t STOCK_FLAG_LEADING_EDGE = 1u << 4;
constexpr uint16_t STOCK_FLAG_60HZ = 1u << 5;
constexpr uint16_t STOCK_FLAG_READY = 1u << 15;

/// SHA-256 of the stock STM32 image (stm.bin in Shelly SHDM-2 firmware 1.14.0).  The
/// reconstruction is accepted for flashing only when it is byte-identical to this image.
constexpr const char *STOCK_IMAGE_SHA256 = "2857249f84ac13ff46057a69ed1945a5750514203aa101e9b0e666f986a128d5";

inline uint16_t le16(const uint8_t *p) { return static_cast<uint16_t>(p[0] | (p[1] << 8)); }
inline uint32_t le32(const uint8_t *p) {
  return static_cast<uint32_t>(p[0]) | (static_cast<uint32_t>(p[1]) << 8) | (static_cast<uint32_t>(p[2]) << 16) |
         (static_cast<uint32_t>(p[3]) << 24);
}

/// Protocol of a firmware that answered a poll with @p payload_len bytes.
inline Protocol classify_poll_reply(uint8_t payload_len) {
  if (payload_len == STOCK_POLL_SIZE)
    return Protocol::STOCK;
  if (payload_len >= REPLACEMENT_POLL_SIZE)
    return Protocol::REPLACEMENT;
  return Protocol::UNKNOWN;
}

/// Protocol used by a firmware type.
inline Protocol protocol_of(FirmwareType type) {
  return type == FirmwareType::REPLACEMENT ? Protocol::REPLACEMENT : Protocol::STOCK;
}

/// Version command of a protocol (0 for UNKNOWN: nothing may be sent).
inline uint8_t version_command(Protocol protocol) {
  switch (protocol) {
    case Protocol::REPLACEMENT:
      return REPLACEMENT_CMD_VERSION;
    case Protocol::STOCK:
      return STOCK_CMD_VERSION;
    default:
      return 0;
  }
}

/// Switch (set brightness) command of a protocol (0 for UNKNOWN: nothing may be sent).
inline uint8_t switch_command(Protocol protocol) {
  switch (protocol) {
    case Protocol::REPLACEMENT:
      return REPLACEMENT_CMD_SWITCH;
    case Protocol::STOCK:
      return STOCK_CMD_SWITCH;
    default:
      return 0;
  }
}

/// Result of the start-up detection.
struct Detection {
  /// Protocol to use for commands (UNKNOWN: send nothing that changes the light).
  Protocol protocol{Protocol::UNKNOWN};
  /// Protocol the firmware answered with, even when it is not used (forced mismatch).
  /// The flash policy uses this, so a stock firmware is never mistaken for an empty STM32.
  Protocol answered{Protocol::UNKNOWN};
  /// A protocol was forced in the configuration and the firmware speaks the other one.
  bool forced_mismatch{false};
};

/// Decides the protocol from the poll reply length and the configured protocol
/// (UNKNOWN = auto).  A forced protocol never overrides what the firmware answered: on a
/// mismatch the protocol stays UNKNOWN, so no switch or settings command is sent.
inline Detection detect(bool got_poll_reply, uint8_t poll_payload_len, Protocol forced) {
  Detection d;
  if (!got_poll_reply)
    return d;
  const Protocol answered = classify_poll_reply(poll_payload_len);
  d.answered = answered;
  if (forced != Protocol::UNKNOWN && answered != Protocol::UNKNOWN && answered != forced) {
    d.forced_mismatch = true;
    return d;
  }
  d.protocol = answered;
  return d;
}

/// Decoded stock poll reply.
struct StockPoll {
  uint16_t protection;
  int16_t level;
  uint16_t measured_mv;
  uint32_t power_raw;
  uint16_t flags;
};

inline bool parse_stock_poll(const uint8_t *payload, uint8_t len, StockPoll &out) {
  if (len < STOCK_POLL_SIZE)
    return false;
  out.protection = le16(payload + 0);
  out.level = static_cast<int16_t>(le16(payload + 2));
  out.measured_mv = le16(payload + 4);
  out.power_raw = le32(payload + 6);
  out.flags = le16(payload + 10);
  return true;
}

/// Builds the stock settings payload.  The level is always 0: the stock firmware acks a
/// settings frame only when it applies the level directly, and a level that starts the
/// warmup would get no ack.  The brightness follows with a switch command.
/// A ramp step outside 1..100 (e.g. 0) keeps the firmware default (5).
inline size_t build_stock_settings(uint8_t *out, bool leading_edge, uint16_t ramp_step, uint16_t warmup_level,
                                   uint16_t warmup_ms) {
  const uint16_t fields[6] = {0, static_cast<uint16_t>(leading_edge ? 1 : 2), ramp_step, STOCK_ZC_THRESHOLD_X10,
                              warmup_level, warmup_ms};
  for (size_t i = 0; i < 6; i++) {
    out[2 * i] = static_cast<uint8_t>(fields[i] & 0xff);
    out[2 * i + 1] = static_cast<uint8_t>(fields[i] >> 8);
  }
  return STOCK_SETTINGS_SIZE;
}

/// Calibration of the stock power estimate, as applied by Shelly's ESP firmware 1.14.0
/// (config keys dimmer.k_apparent, dimmer.corr60hz, dimmer.bypass).
struct StockPowerCalibration {
  /// Watts per 1e6 raw units.  0 = not configured: no power value is published.
  int32_t k_apparent{0};
  /// 60 Hz correction in 1/1000.  0 = not configured: no power value at 60 Hz.
  int32_t corr60hz{0};
  /// Shelly's "bypass" setting; without it the 60 Hz value is multiplied by 1.4.
  bool bypass{false};
};

/// Converts the stock raw power estimate into watts.  Returns NAN when the calibration needed
/// for the mains frequency reported by the firmware is not configured.
inline float stock_power_watts(uint32_t raw, bool mains_60hz, const StockPowerCalibration &cal) {
  if (cal.k_apparent <= 0)
    return NAN;
  double w = static_cast<double>(raw);
  if (mains_60hz) {
    if (cal.corr60hz <= 0)
      return NAN;
    w *= static_cast<double>(cal.corr60hz) / 1000.0;
    if (!cal.bypass)
      w *= 1.4;
  }
  w *= static_cast<double>(cal.k_apparent) / 1000000.0;
  return static_cast<float>(w);
}

/// Why the firmware is or is not flashed.
enum class FlashDecision : uint8_t {
  /// update: false.
  DISABLED = 0,
  /// The STM32 already runs the configured version.
  UP_TO_DATE = 1,
  /// Flash the configured image.
  FLASH = 2,
  /// The STM32 runs the stock firmware and replacing it was not allowed (replace_stock_firmware).
  KEEP_STOCK = 3,
};

/// Flash policy.  The stock firmware is never replaced unless explicitly allowed.  An STM32
/// that does not answer at all (empty or broken flash) may be flashed, as upstream does.
inline FlashDecision decide_flash(bool update, FirmwareType target, uint8_t target_major, uint8_t target_minor,
                                  Protocol detected, uint8_t major, uint8_t minor, bool replace_stock) {
  if (!update)
    return FlashDecision::DISABLED;
  if (detected != Protocol::UNKNOWN && major == target_major && minor == target_minor)
    return FlashDecision::UP_TO_DATE;
  if (detected == Protocol::STOCK && protocol_of(target) != Protocol::STOCK && !replace_stock)
    return FlashDecision::KEEP_STOCK;
  return FlashDecision::FLASH;
}

// --------------------------------------------------------------------------
// Device models
// --------------------------------------------------------------------------

/// Device model selected in the configuration.  DIMMER_2 is the default and keeps the behaviour
/// of earlier component versions unchanged.
enum class Model : uint8_t {
  DIMMER_2 = 0,
  DIMMER_1 = 1,
  GEN3 = 2,
  GEN4 = 3,
  GEN4_US = 4,
};

// The generated allowlist uses the same model numbers.
static_assert(static_cast<uint8_t>(Model::DIMMER_2) == compat::MODEL_DIMMER_2, "model numbering");
static_assert(static_cast<uint8_t>(Model::DIMMER_1) == compat::MODEL_DIMMER_1, "model numbering");
static_assert(static_cast<uint8_t>(Model::GEN3) == compat::MODEL_GEN3, "model numbering");
static_assert(static_cast<uint8_t>(Model::GEN4) == compat::MODEL_GEN4, "model numbering");
static_assert(static_cast<uint8_t>(Model::GEN4_US) == compat::MODEL_GEN4_US, "model numbering");

/// Allowlist entry of the identified coprocessor firmware of the Dimmer 1 / Dimmer 2 backend.
/// UNKNOWN protocol, or a version that is not listed for this model and protocol, gives nullptr.
inline const compat::Entry *find_compatible(Model model, Protocol protocol, uint8_t major, uint8_t minor) {
  if (protocol == Protocol::UNKNOWN)
    return nullptr;
  return compat::find(static_cast<uint8_t>(model),
                      protocol == Protocol::STOCK ? compat::Protocol::SHELLY_STOCK
                                                  : compat::Protocol::SHELLY_REPLACEMENT,
                      major, minor);
}

inline const char *model_to_string(Model model) {
  switch (model) {
    case Model::DIMMER_1:
      return "Dimmer 1";
    case Model::GEN3:
      return "Dimmer Gen3";
    case Model::GEN4:
      return "Dimmer Gen4";
    case Model::GEN4_US:
      return "Dimmer Gen4 US";
    default:
      return "Dimmer 2";
  }
}

// --------------------------------------------------------------------------
// Dimmer 1 stock firmware (SHDM-1 1.14.0, STM32 version 2.58).  Same frame and command numbers
// as the Dimmer 2 stock firmware, but a 12-byte poll, a 10-byte settings frame and a pulse-period
// power value.  See docs/DIMMER1_PROTOCOL.md.
// --------------------------------------------------------------------------

constexpr uint8_t D1_POLL_SIZE = 12;
constexpr uint8_t D1_SETTINGS_SIZE = 10;
/// Shelly's default for power_W = K / pulse_period (ESP firmware 1.14.0, 0x1d5f88).
constexpr uint32_t D1_DEFAULT_K_PULSE = 1925000;

/// Protocol of a Dimmer 1 that answered a poll with @p payload_len bytes.  Only the stock
/// firmware is known for the Dimmer 1.
inline Protocol classify_poll_reply_d1(uint8_t payload_len) {
  return payload_len == D1_POLL_SIZE ? Protocol::STOCK : Protocol::UNKNOWN;
}

/// Model-aware detection.  For the Dimmer 2 this is exactly detect().
inline Detection detect_model(Model model, bool got_poll_reply, uint8_t poll_payload_len, Protocol forced) {
  if (model != Model::DIMMER_1)
    return detect(got_poll_reply, poll_payload_len, forced);
  Detection d;
  if (!got_poll_reply)
    return d;
  d.answered = classify_poll_reply_d1(poll_payload_len);
  if (forced != Protocol::UNKNOWN && d.answered != Protocol::UNKNOWN && d.answered != forced) {
    d.forced_mismatch = true;
    return d;
  }
  d.protocol = d.answered;
  return d;
}

/// Decoded Dimmer 1 poll reply.
struct D1Poll {
  /// 1 after the half-wave imbalance check failed 5 times in a row (Shelly's ESP treats it as
  /// overpower and switches off).
  uint16_t error;
  int16_t level;
  /// Period between two pulses of the metering IC; 0 when no pulse came for 3 s.
  uint32_t pulses;
  uint32_t debug;
};

inline bool parse_d1_poll(const uint8_t *payload, uint8_t len, D1Poll &out) {
  if (len < D1_POLL_SIZE)
    return false;
  out.error = le16(payload + 0);
  out.level = static_cast<int16_t>(le16(payload + 2));
  out.pulses = le32(payload + 4);
  out.debug = le32(payload + 8);
  return true;
}

/// Dimmer 1 settings: level 0 (applied directly, so it is acked), mode, ramp step, warmup level,
/// warmup ms.  There is no zero-cross threshold field (the Dimmer 2 frame has one).
inline size_t build_d1_settings(uint8_t *out, bool leading_edge, uint16_t ramp_step, uint16_t warmup_level,
                                uint16_t warmup_ms) {
  const uint16_t fields[5] = {0, static_cast<uint16_t>(leading_edge ? 1 : 2), ramp_step, warmup_level, warmup_ms};
  for (size_t i = 0; i < 5; i++) {
    out[2 * i] = static_cast<uint8_t>(fields[i] & 0xff);
    out[2 * i + 1] = static_cast<uint8_t>(fields[i] >> 8);
  }
  return D1_SETTINGS_SIZE;
}

/// Dimmer 1 power as computed by Shelly's ESP firmware: K / pulse period (0 for period <= 1).
inline float d1_power_watts(uint32_t pulses, uint32_t k_pulse) {
  if (pulses <= 1 || k_pulse == 0)
    return 0.0f;
  return static_cast<float>(static_cast<double>(k_pulse) / static_cast<double>(pulses));
}

inline const char *protocol_to_string(Protocol protocol) {
  switch (protocol) {
    case Protocol::REPLACEMENT:
      return "replacement";
    case Protocol::STOCK:
      return "stock";
    default:
      return "unknown";
  }
}

inline const char *firmware_type_to_string(FirmwareType type) {
  switch (type) {
    case FirmwareType::STOCK:
      return "stock";
    case FirmwareType::RECONSTRUCTED:
      return "reconstructed";
    default:
      return "replacement";
  }
}

}  // namespace esphome::shelly_dimmer::proto
