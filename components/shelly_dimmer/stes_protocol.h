#pragma once

// STES protocol of the Shelly Dimmer Gen3 / Gen4 / Gen4 US coprocessor (STM32G051, stock firmware
// "lpsu.bin"), kept free of ESPHome dependencies so it can be unit-tested on the host.
// Derived by static analysis of both sides of the link; see docs/STES_PROTOCOL.md.
//
//   request  AA 55 LEN CMD DATA[LEN-1] CS
//   reply    AA 55 LEN CMD|0x80 STATUS DATA[LEN-2] CS
//   CS = -(LEN + CMD + sum(DATA)) mod 256
//
// UART 57600 8N1.  Only channel 0 exists.

#include <cstddef>
#include <cstdint>

namespace esphome::shelly_dimmer::stes {

constexpr uint32_t BAUD_RATE = 57600;
constexpr uint8_t HEADER_0 = 0xAA;
constexpr uint8_t HEADER_1 = 0x55;
constexpr uint8_t REPLY_FLAG = 0x80;
/// LEN counts CMD + DATA; the coprocessor accepts 1..14.
constexpr uint8_t MAX_REQUEST_LEN = 14;
/// Shelly's ESP accepts replies up to LEN 0xA9; the coprocessor never sends more than 9.
constexpr uint8_t MAX_REPLY_LEN = 0xA9;
constexpr size_t MAX_FRAME = 3 + MAX_REPLY_LEN + 1;

// Commands.  Only the ones marked "used" are ever sent by the component.
constexpr uint8_t CMD_VERSION = 0x30;      // used
constexpr uint8_t CMD_GET_STATE = 0x60;    // used
constexpr uint8_t CMD_SET_LEVEL = 0x61;    // used
constexpr uint8_t CMD_SET_RESET = 0x62;    // used only by reset_protection()
constexpr uint8_t CMD_GET_CONFIG = 0x63;   // not used
constexpr uint8_t CMD_SET_CONFIG = 0x64;   // never sent: writes the coprocessor's flash
constexpr uint8_t CMD_MEASURE = 0x65;      // used
constexpr uint8_t CMD_CALIBRATE = 0x66;    // never sent: starts/clears the load calibration

// Reply status.
constexpr uint8_t STATUS_OK = 0x00;
constexpr uint8_t STATUS_UNKNOWN_CMD = 0x10;
constexpr uint8_t STATUS_BAD_PARAM = 0x11;
constexpr uint8_t STATUS_REFUSED = 0x12;

// DimmerStatus (status block byte 2).
constexpr uint8_t STATUS_BIT_OUTPUT_ON = 1u << 0;
// DimmerCondition (status block byte 3).
constexpr uint8_t COND_OVERTEMPERATURE = 1u << 0;
constexpr uint8_t COND_PROTECTION_LATCH = 1u << 1;
constexpr uint8_t COND_UNDERVOLTAGE = 1u << 2;
constexpr uint8_t COND_UNCALIBRATED = 1u << 3;
constexpr uint8_t COND_CALIBRATING = 1u << 4;
constexpr uint8_t COND_NO_SYNC = 1u << 5;
constexpr uint8_t COND_NO_LOAD = 1u << 6;

constexpr uint16_t MAX_LEVEL = 1000;
/// Transition time unit of CMD_SET_LEVEL: 0.1 s.  The coprocessor clamps to 1..2000 (EU) /
/// 12..2000 (US).
constexpr uint16_t TD_MAX = 2000;


inline uint8_t checksum(const uint8_t *len_cmd_data, size_t n) {
  uint8_t sum = 0;
  for (size_t i = 0; i < n; i++)
    sum = static_cast<uint8_t>(sum + len_cmd_data[i]);
  return static_cast<uint8_t>(-sum);
}

/// Builds a request frame into @p out (at least 5 + data_len bytes).  Returns the frame length,
/// or 0 when the data does not fit the coprocessor's limit.
inline size_t build_frame(uint8_t *out, uint8_t cmd, const uint8_t *data, size_t data_len) {
  if (data_len + 1 > MAX_REQUEST_LEN || cmd >= REPLY_FLAG)
    return 0;
  out[0] = HEADER_0;
  out[1] = HEADER_1;
  out[2] = static_cast<uint8_t>(data_len + 1);
  out[3] = cmd;
  for (size_t i = 0; i < data_len; i++)
    out[4 + i] = data[i];
  out[4 + data_len] = checksum(out + 2, data_len + 2);
  return data_len + 5;
}

/// Incremental reply parser.  feed() returns true when a complete frame with a valid checksum
/// has been received; frame()/frame_len() then describe it (header included).
class Parser {
 public:
  void reset() { this->pos_ = 0; }

  bool feed(uint8_t b) {
    if (this->pos_ == 0) {
      if (b == HEADER_0)
        this->buf_[this->pos_++] = b;
      return false;
    }
    if (this->pos_ == 1) {
      if (b == HEADER_1) {
        this->buf_[this->pos_++] = b;
      } else {
        this->pos_ = b == HEADER_0 ? 1 : 0;
      }
      return false;
    }
    if (this->pos_ == 2) {
      if (b == 0 || b > MAX_REPLY_LEN) {
        // Not a length: maybe the start of a new header.
        this->pos_ = b == HEADER_0 ? 1 : 0;
        return false;
      }
      this->buf_[this->pos_++] = b;
      return false;
    }
    this->buf_[this->pos_++] = b;
    const size_t total = 3 + static_cast<size_t>(this->buf_[2]) + 1;
    if (this->pos_ < total)
      return false;
    this->len_ = total;
    this->pos_ = 0;
    return checksum(this->buf_ + 2, total - 3) == this->buf_[total - 1];
  }

  const uint8_t *frame() const { return this->buf_; }
  size_t frame_len() const { return this->len_; }

 protected:
  uint8_t buf_[MAX_FRAME]{};
  size_t pos_{0};
  size_t len_{0};
};

/// A decoded reply.
struct Reply {
  uint8_t cmd;  // without REPLY_FLAG
  uint8_t status;
  const uint8_t *data;  // after STATUS
  uint8_t data_len;
};

/// Splits a complete frame into a reply.  False for requests (no reply flag) or empty replies.
inline bool decode_reply(const uint8_t *frame, size_t len, Reply &out) {
  if (len < 6 || frame[0] != HEADER_0 || frame[1] != HEADER_1 || frame[2] + 4u != len)
    return false;
  if (!(frame[3] & REPLY_FLAG))
    return false;
  out.cmd = frame[3] & static_cast<uint8_t>(~REPLY_FLAG);
  out.status = frame[4];
  out.data = frame + 5;
  out.data_len = static_cast<uint8_t>(frame[2] - 2);
  return true;
}

inline uint16_t be16(const uint8_t *p) { return static_cast<uint16_t>((p[0] << 8) | p[1]); }

/// Version reply -> coprocessor firmware version bytes.  Only a well-formed reply is accepted:
/// version command, status OK and exactly two version bytes (what every supported coprocessor
/// firmware sends).  Anything else is malformed or ambiguous; the allowlist decides afterwards.
inline bool parse_version(const Reply &r, uint8_t &v0, uint8_t &v1) {
  if (r.cmd != CMD_VERSION || r.status != STATUS_OK || r.data_len != 2)
    return false;
  v0 = r.data[0];
  v1 = r.data[1];
  return true;
}

/// Status block of CMD_GET_STATE / CMD_SET_LEVEL / CMD_SET_RESET.
struct State {
  uint8_t status;  // STATUS_OK, or STATUS_REFUSED for a refused set
  uint8_t channel;
  uint8_t dimmer_status;
  uint8_t condition;
  uint16_t requested_level;
  uint16_t actual_level;
};

inline bool parse_state(const Reply &r, State &out) {
  if (r.cmd != CMD_GET_STATE && r.cmd != CMD_SET_LEVEL && r.cmd != CMD_SET_RESET)
    return false;
  // Shelly's ESP accepts the block with status OK or REFUSED; 7 bytes follow the status.
  if ((r.status != STATUS_OK && r.status != STATUS_REFUSED) || r.data_len != 7)
    return false;
  out.status = r.status;
  out.channel = r.data[0];
  out.dimmer_status = r.data[1];
  out.condition = r.data[2];
  out.requested_level = be16(r.data + 3);
  out.actual_level = be16(r.data + 5);
  return true;
}

/// CMD_MEASURE reply.
struct Measurement {
  float power_w;
  float voltage_v;
  float current_a;
};

inline bool parse_measurement(const Reply &r, Measurement &out) {
  if (r.cmd != CMD_MEASURE || r.status != STATUS_OK || r.data_len != 7 || r.data[0] != 0)
    return false;
  out.power_w = static_cast<float>(be16(r.data + 1)) / 10.0f;   // deciwatts
  out.voltage_v = static_cast<float>(be16(r.data + 3));         // volts
  out.current_a = static_cast<float>(be16(r.data + 5)) / 1000.0f;  // milliamps
  return true;
}

/// Data of CMD_SET_LEVEL / CMD_SET_RESET for channel 0.  @p transition_ds: 0.1 s units (clamped
/// to 1..2000, the coprocessor clamps further); @p gamma: 0.4..4.0 (clamped).
inline size_t build_set_level(uint8_t *out, uint16_t level, uint16_t transition_ds, float gamma) {
  if (level > MAX_LEVEL)
    level = MAX_LEVEL;
  if (transition_ds < 1)
    transition_ds = 1;
  if (transition_ds > TD_MAX)
    transition_ds = TD_MAX;
  if (!(gamma >= 0.4f))
    gamma = 0.4f;
  if (gamma > 4.0f)
    gamma = 4.0f;
  out[0] = 0;  // channel
  out[1] = static_cast<uint8_t>(level >> 8);
  out[2] = static_cast<uint8_t>(level & 0xff);
  out[3] = static_cast<uint8_t>(transition_ds >> 8);
  out[4] = static_cast<uint8_t>(transition_ds & 0xff);
  out[5] = static_cast<uint8_t>(gamma * 50.0f + 0.5f);
  return 6;
}

/// The commands the component may send.  Anything that writes the coprocessor's flash or starts
/// a calibration is excluded on purpose.
inline bool is_allowed_command(uint8_t cmd) {
  return cmd == CMD_VERSION || cmd == CMD_GET_STATE || cmd == CMD_SET_LEVEL || cmd == CMD_SET_RESET ||
         cmd == CMD_MEASURE;
}


}  // namespace esphome::shelly_dimmer::stes
