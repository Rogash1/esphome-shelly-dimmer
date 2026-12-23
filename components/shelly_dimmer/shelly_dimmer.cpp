#include "esphome/core/defines.h"
#include "esphome/core/application.h"
#include "esphome/core/helpers.h"

#ifdef USE_ESP8266

#include "shelly_dimmer.h"
#ifdef USE_SHD_FIRMWARE_DATA
#include "stm32flash.h"
#endif

#include <algorithm>
#include <cinttypes>
#include <cmath>
#include <cstring>
#include <memory>

namespace {

ESPHOME_LOG_TAG(TAG, "shelly_dimmer");

constexpr uint8_t SHELLY_DIMMER_ACK_TIMEOUT = 200;  // ms
// After this long without a byte, a partial frame is searched, so a stray header cannot hide the reply
constexpr uint8_t SHELLY_DIMMER_RX_GAP = 20;  // ms
constexpr uint8_t SHELLY_DIMMER_MAX_RETRIES = 3;
constexpr uint16_t SHELLY_DIMMER_MAX_BRIGHTNESS = 1000;  // 100%
// The stock firmware calibrates its ADC inputs for up to ~3 s after reset and answers polls
// meanwhile; commands are held back until it reports ready (as Shelly's own firmware does).
constexpr uint32_t SHELLY_DIMMER_STOCK_READY_TIMEOUT = 4000;  // ms
constexpr uint32_t SHELLY_DIMMER_STOCK_READY_POLL = 100;      // ms
// Identification is bounded: this many resets, each with one poll and one version query (each
// command with SHELLY_DIMMER_MAX_RETRIES retries of SHELLY_DIMMER_ACK_TIMEOUT), then setup fails.
constexpr uint8_t SHELLY_DIMMER_IDENTIFY_ATTEMPTS = 3;

// Command payload sizes.
constexpr uint8_t SHELLY_DIMMER_PROTO_CMD_SWITCH_SIZE = 2;
constexpr uint8_t SHELLY_DIMMER_PROTO_MAX_FRAME_SIZE = 4 + 72 + 3;

// STM Firmware
#ifdef USE_SHD_FIRMWARE_DATA
constexpr uint8_t STM_FIRMWARE[] PROGMEM = USE_SHD_FIRMWARE_DATA;
constexpr uint32_t STM_FIRMWARE_SIZE_IN_BYTES = sizeof(STM_FIRMWARE);
#endif

// Scaling constants of the replacement firmware poll.
constexpr float POWER_SCALING_FACTOR = 880373;
constexpr float VOLTAGE_SCALING_FACTOR = 347800;
constexpr float CURRENT_SCALING_FACTOR = 1448;

// Essentially std::size() for pre c++17
template<typename T, size_t N> constexpr size_t size(const T (& /*unused*/)[N]) noexcept { return N; }

}  // Anonymous namespace

namespace esphome::shelly_dimmer {

using namespace proto;

bool ShellyDimmer::is_running_configured_version() const {
  return this->version_major_ == USE_SHD_FIRMWARE_MAJOR_VERSION &&
         this->version_minor_ == USE_SHD_FIRMWARE_MINOR_VERSION;
}

const char *ShellyDimmer::image_origin_() const {
  if (this->version_major_ != STOCK_VERSION_MAJOR || this->version_minor_ != STOCK_VERSION_MINOR) {
    return "n/a";
  }
  if (this->flash_record_.magic == FLASH_RECORD_MAGIC && this->flash_record_.major == STOCK_VERSION_MAJOR &&
      this->flash_record_.minor == STOCK_VERSION_MINOR) {
    return this->flash_record_.type == static_cast<uint8_t>(FirmwareType::RECONSTRUCTED)
               ? "reconstructed image, flashed by this node"
               : "stock image, flashed by this node";
  }
  return "not flashed by this node (factory stock firmware, or an identical image)";
}

void ShellyDimmer::detect_firmware_() {
  this->protocol_ = Protocol::UNKNOWN;
  this->stock_ready_ = false;
  this->forced_mismatch_ = false;
  this->version_major_ = 0;
  this->version_minor_ = 0;

  // A poll changes nothing on either firmware, and the reply length tells them apart
  // (stock: 16 bytes, replacement: 17).  No other command is sent before the protocol is known:
  // the same command numbers mean different things (0x01 is "version" to the stock firmware and
  // "switch" to the replacement firmware).
  this->detecting_ = true;
  this->detect_poll_len_ = -1;
  const bool replied = this->send_command_(CMD_POLL, nullptr, 0);
  this->detecting_ = false;

  const Detection d = detect_model(this->model_, replied && this->detect_poll_len_ >= 0,
                                   static_cast<uint8_t>(this->detect_poll_len_), this->configured_protocol_);
  this->forced_mismatch_ = d.forced_mismatch;
  this->answered_protocol_ = d.answered;
  if (d.forced_mismatch) {
    ESP_LOGE(TAG, "Configured protocol '%s', but the STM32 answered with the other protocol; no commands are sent",
             protocol_to_string(this->configured_protocol_));
    return;
  }
  this->protocol_ = d.protocol;
  if (this->protocol_ == Protocol::UNKNOWN) {
    if (this->detect_poll_len_ >= 0) {
      ESP_LOGW(TAG, "Unrecognised poll reply (%d bytes); no commands are sent", this->detect_poll_len_);
    } else {
      ESP_LOGW(TAG, "STM32 did not answer a poll");
    }
    return;
  }
  // Harmless on the firmware that speaks this protocol; a missing or malformed reply leaves 0.0,
  // which is never in the allowlist.
  this->send_command_(version_command(this->protocol_), nullptr, 0);
}

bool ShellyDimmer::identify_() {
  // Bounded: a few resets, each with one poll and one version query (every command has its own
  // retries and timeout).  Only these two commands are sent before the firmware is accepted.
  for (uint8_t attempt = 0; attempt < SHELLY_DIMMER_IDENTIFY_ATTEMPTS; attempt++) {
    if (attempt > 0) {
      this->reset_(false);
    }
    this->detect_firmware_();
    if (this->forced_mismatch_) {
      return false;
    }
    if (this->protocol_ != Protocol::UNKNOWN && (this->version_major_ != 0 || this->version_minor_ != 0)) {
      return true;
    }
  }
  return false;
}

const compat::Entry *ShellyDimmer::running_entry_() const {
  return find_compatible(this->model_, this->protocol_, this->version_major_, this->version_minor_);
}

void ShellyDimmer::fail_setup_(const char *reason) {
  char supported[160];
  compat::format_supported(static_cast<uint8_t>(this->model_), supported, sizeof(supported));
  ESP_LOGE(TAG,
           "%s.\n"
           "  Model: %s\n"
           "  Coprocessor (STM32) firmware version: %d.%d (reported by the STM32 coprocessor, not the ESP)\n"
           "  Coprocessor protocol: %s (poll reply %d bytes)\n"
           "  Supported coprocessor firmware for this model: %s\n"
           "  The light is not controlled, nothing is configured or flashed, and no further commands are sent.",
           reason, model_to_string(this->model_), this->version_major_, this->version_minor_,
           protocol_to_string(this->protocol_), this->detect_poll_len_, supported);
  this->protocol_ = Protocol::UNKNOWN;  // send_brightness_() and send_settings_() refuse to guess
  this->configured_ = false;
  this->ready_ = false;
  this->stop_poller();
  this->mark_failed();
}

void ShellyDimmer::handle_firmware() {
  // Reset the STM32 and identify its firmware.
  this->reset_(false);
  const bool identified = this->identify_();
  ESP_LOGI(TAG, "Coprocessor (STM32) firmware: %d.%d (%s protocol), model %s, configured: %s %d.%d",
           this->version_major_, this->version_minor_, protocol_to_string(this->protocol_),
           model_to_string(this->model_), firmware_type_to_string(this->firmware_type_),
           USE_SHD_FIRMWARE_MAJOR_VERSION, USE_SHD_FIRMWARE_MINOR_VERSION);
  if (this->forced_mismatch_) {
    this->fail_setup_("The STM32 answered with a protocol other than the configured 'protocol'");
    return;
  }
  if (!identified) {
    this->fail_setup_(this->protocol_ == Protocol::UNKNOWN
                          ? "Coprocessor firmware could not be identified (no or unrecognised poll reply)"
                          : "Coprocessor firmware version could not be determined (missing or malformed reply)");
    return;
  }
  const compat::Entry *entry = this->running_entry_();
  if (entry == nullptr) {
    // Never treated as an ordinary version mismatch: no update, whatever 'update' says.
    this->fail_setup_("Unsupported coprocessor firmware (not in the compatibility manifest)");
    return;
  }
  ESP_LOGI(TAG, "Coprocessor firmware %s is supported (%s)", entry->id,
           entry->hardware_validated ? "hardware-validated" : "software-tested only, not hardware-validated");
  if (this->protocol_ == Protocol::STOCK && this->model_ == Model::DIMMER_2) {
    ESP_LOGI(TAG, "STM32 image origin: %s", this->image_origin_());
  }

  // Forget a flash record that no longer matches the running firmware.
  if (this->flash_record_.magic == FLASH_RECORD_MAGIC &&
      (this->flash_record_.major != this->version_major_ || this->flash_record_.minor != this->version_minor_)) {
    this->flash_record_ = {};
    this->flash_pref_.save(&this->flash_record_);
  }

  const FlashDecision decision =
      decide_flash(this->update_, this->firmware_type_, USE_SHD_FIRMWARE_MAJOR_VERSION,
                   USE_SHD_FIRMWARE_MINOR_VERSION, this->answered_protocol_, this->version_major_, this->version_minor_,
                   this->replace_stock_firmware_);
  switch (decision) {
    case FlashDecision::DISABLED:
      if (!this->is_running_configured_version()) {
        ESP_LOGW(TAG, "Coprocessor firmware %d.%d is supported but differs from the configured %d.%d; it is kept",
                 this->version_major_, this->version_minor_, USE_SHD_FIRMWARE_MAJOR_VERSION,
                 USE_SHD_FIRMWARE_MINOR_VERSION);
      }
      return;
    case FlashDecision::UP_TO_DATE:
      return;
    case FlashDecision::KEEP_STOCK:
      ESP_LOGW(TAG, "STM32 runs the stock firmware; it is kept. Set 'replace_stock_firmware: true' to replace it");
      return;
    case FlashDecision::FLASH:
      break;
  }

#ifdef USE_SHD_FIRMWARE_DATA
  // Only from one supported firmware to another supported firmware.
  if (find_compatible(this->model_, protocol_of(this->firmware_type_), USE_SHD_FIRMWARE_MAJOR_VERSION,
                      USE_SHD_FIRMWARE_MINOR_VERSION) == nullptr) {
    this->fail_setup_("The configured firmware image is not in the compatibility manifest; it is not flashed");
    return;
  }
  if (!this->upgrade_firmware_()) {
    this->fail_setup_("Coprocessor firmware update failed");
    return;
  }
  this->flash_record_ = {FLASH_RECORD_MAGIC, static_cast<uint8_t>(this->firmware_type_),
                         USE_SHD_FIRMWARE_MAJOR_VERSION, USE_SHD_FIRMWARE_MINOR_VERSION, 0};
  this->flash_pref_.save(&this->flash_record_);
  global_preferences->sync();

  // Revalidate before normal operation.
  this->reset_(false);
  if (!this->identify_() || this->running_entry_() == nullptr || !this->is_running_configured_version()) {
    this->fail_setup_("Coprocessor firmware after the update is not the configured, supported firmware");
    return;
  }
  ESP_LOGI(TAG, "Coprocessor firmware %d.%d revalidated after the update", this->version_major_,
           this->version_minor_);
#else
  ESP_LOGW(TAG, "Firmware version mismatch, put 'update: true' in the yaml to flash an update.");
#endif
}

void ShellyDimmer::configure_dimmer_() {
  if (this->is_failed() || this->protocol_ == Protocol::UNKNOWN) {
    return;
  }
  if (this->protocol_ == Protocol::STOCK && !this->stock_ready_) {
    const uint32_t start = millis();
    while (true) {
      this->send_command_(CMD_POLL, nullptr, 0);
      if (this->stock_ready_ || millis() - start >= SHELLY_DIMMER_STOCK_READY_TIMEOUT) {
        break;
      }
      App.feed_wdt();
      delay(SHELLY_DIMMER_STOCK_READY_POLL);  // NOLINT
    }
    if (!this->stock_ready_) {
      ESP_LOGW(TAG, "STM32 start-up calibration not finished; settings are sent once it reports ready");
      return;
    }
    ESP_LOGD(TAG, "STM32 ready after %" PRIu32 " ms", millis() - start);
  }
  this->send_settings_();
  // Do an immediate poll to refresh current state.
  this->send_command_(CMD_POLL, nullptr, 0);
  this->configured_ = true;
}

void ShellyDimmer::setup() {
  this->pin_nrst_->setup();
  this->pin_boot0_->setup();

  this->flash_pref_ = global_preferences->make_preference<FlashRecord>(fnv1_hash("shelly_dimmer_flash"), true);
  if (!this->flash_pref_.load(&this->flash_record_)) {
    this->flash_record_ = {};
  }

  this->handle_firmware();
  if (this->is_failed()) {
    return;  // nothing else: no configuration, no brightness, no restored state
  }

  this->configure_dimmer_();
  this->ready_ = true;
}

void ShellyDimmer::update() {
  if (this->is_failed()) {
    return;  // after a setup failure nothing is sent
  }
  if (!this->configured_) {
    // Identified and supported, but the stock firmware has not reported ready yet: polls only.
    this->configure_dimmer_();
    return;
  }
  this->send_command_(CMD_POLL, nullptr, 0);
}

void ShellyDimmer::dump_config() {
  ESP_LOGCONFIG(TAG,
                "ShellyDimmer (%s):\n"
                "  Configured firmware: %s %d.%d (update: %s, replace stock firmware: %s)\n"
                "  Configured protocol: %s\n"
                "  STM32 firmware: %d.%d, %s protocol\n"
                "  Leading Edge: %s\n"
                "  Warmup Brightness: %d\n"
                "  Minimum Brightness: %d\n"
                "  Maximum Brightness: %d",
                model_to_string(this->model_), firmware_type_to_string(this->firmware_type_),
                USE_SHD_FIRMWARE_MAJOR_VERSION,
                USE_SHD_FIRMWARE_MINOR_VERSION, YESNO(this->update_), YESNO(this->replace_stock_firmware_),
                this->configured_protocol_ == Protocol::UNKNOWN ? "auto" : protocol_to_string(this->configured_protocol_),
                this->version_major_, this->version_minor_, protocol_to_string(this->protocol_),
                YESNO(this->leading_edge_), this->warmup_brightness_, this->min_brightness_, this->max_brightness_);
  if (this->protocol_ == Protocol::STOCK) {
    ESP_LOGCONFIG(TAG, "  STM32 image origin: %s", this->image_origin_());
  }
  LOG_PIN("  NRST Pin: ", this->pin_nrst_);
  LOG_PIN("  BOOT0 Pin: ", this->pin_boot0_);
  LOG_UPDATE_INTERVAL(this);

  if (this->is_failed()) {
    ESP_LOGE(TAG, "  Setup failed: coprocessor firmware not identified or not supported; the light is not controlled.");
  } else if (!this->is_running_configured_version()) {
    ESP_LOGW(TAG, "  STM32 firmware differs from the configured firmware.");
  }
  if (this->protocol_ == Protocol::STOCK && this->model_ == Model::DIMMER_1) {
    if (this->voltage_sensor_ != nullptr || this->current_sensor_ != nullptr) {
      ESP_LOGW(TAG, "  The Dimmer 1 stock firmware reports no voltage or current; those sensors stay unavailable.");
    }
    ESP_LOGCONFIG(TAG, "  Dimmer 1 power: %" PRIu32 " / pulse period", this->d1_k_pulse_);
  } else if (this->protocol_ == Protocol::STOCK) {
    if (this->voltage_sensor_ != nullptr || this->current_sensor_ != nullptr) {
      ESP_LOGW(TAG, "  The stock firmware reports no voltage or current; those sensors stay unavailable.");
    }
    if (this->power_sensor_ != nullptr && this->stock_power_cal_.k_apparent <= 0) {
      ESP_LOGW(TAG, "  No stock_power_calibration (k_apparent); the power sensor stays unavailable.");
    }
  }
}

void ShellyDimmer::write_state(light::LightState *state) {
  if (this->is_failed() || !this->ready_ || !this->configured_) {
    return;
  }

  float brightness;
  state->current_values_as_brightness(&brightness);

  const uint16_t brightness_int = this->convert_brightness_(brightness);
  if (brightness_int == this->brightness_) {
    ESP_LOGV(TAG, "Not sending unchanged value");
    return;
  }
  ESP_LOGD(TAG, "Brightness update: %d (raw: %f)", brightness_int, brightness);

  this->send_brightness_(brightness_int);
}
#ifdef USE_SHD_FIRMWARE_DATA
bool ShellyDimmer::upgrade_firmware_() {
  ESP_LOGW(TAG, "Starting STM32 firmware upgrade");
  this->reset_(true);

  // Cleanup with RAII
  auto stm32 = stm32_init(this, STREAM_SERIAL, 1);

  if (!stm32) {
    ESP_LOGW(TAG, "Failed to initialize STM32");
    return false;
  }

  // Erase STM32 flash.
  if (stm32_erase_memory(stm32, 0, STM32_MASS_ERASE) != STM32_ERR_OK) {
    ESP_LOGW(TAG, "Failed to erase STM32 flash memory");
    return false;
  }

  static constexpr uint32_t BUFFER_SIZE = 256;

  // Copy the STM32 firmware over in 256-byte chunks. Note that the firmware is stored
  // in flash memory so all accesses need to be 4-byte aligned.
  uint8_t buffer[BUFFER_SIZE];
  const uint8_t *p = STM_FIRMWARE;
  uint32_t offset = 0;
  uint32_t addr = stm32->dev->fl_start;
  const uint32_t end = addr + STM_FIRMWARE_SIZE_IN_BYTES;

  while (addr < end && offset < STM_FIRMWARE_SIZE_IN_BYTES) {
    const uint32_t left_of_buffer = std::min(end - addr, BUFFER_SIZE);
    const uint32_t len = std::min(left_of_buffer, STM_FIRMWARE_SIZE_IN_BYTES - offset);

    if (len == 0) {
      break;
    }

    std::memcpy(buffer, p, len);
    p += len;

    if (stm32_write_memory(stm32, addr, buffer, len) != STM32_ERR_OK) {
      ESP_LOGW(TAG, "Failed to write to STM32 flash memory");
      return false;
    }

    addr += len;
    offset += len;
  }

  ESP_LOGI(TAG, "STM32 firmware upgrade successful");

  return true;
}
#endif

uint16_t ShellyDimmer::convert_brightness_(float brightness) {
  // Only zero means off; the optional user curve runs before the physical min/max mapping.
  return map_brightness(brightness, this->brightness_transform_, this->min_brightness_, this->max_brightness_);
}

void ShellyDimmer::send_brightness_(uint16_t brightness) {
  const uint8_t cmd = switch_command(this->protocol_);
  if (cmd == 0) {
    return;  // Protocol unknown: never guess a command.
  }
  const uint8_t payload[] = {
      // Brightness (%) * 10.
      static_cast<uint8_t>(brightness & 0xff),
      static_cast<uint8_t>(brightness >> 8),
  };
  static_assert(size(payload) == SHELLY_DIMMER_PROTO_CMD_SWITCH_SIZE, "Invalid payload size");

  this->send_command_(cmd, payload, SHELLY_DIMMER_PROTO_CMD_SWITCH_SIZE);

  this->brightness_ = brightness;
}

void ShellyDimmer::send_settings_() {
  const uint16_t fade_rate = std::min(uint16_t{100}, this->fade_rate_);

  float brightness = 0.0;
  if (this->state_ != nullptr) {
    this->state_->current_values_as_brightness(&brightness);
  }
  const uint16_t brightness_int = this->convert_brightness_(brightness);
  ESP_LOGD(TAG, "Brightness update: %d (raw: %f)", brightness_int, brightness);

  if (this->protocol_ == Protocol::STOCK && this->model_ == Model::DIMMER_1) {
    uint8_t payload[D1_SETTINGS_SIZE];
    const size_t len =
        build_d1_settings(payload, this->leading_edge_, fade_rate, this->warmup_brightness_, this->warmup_time_);
    this->send_command_(STOCK_CMD_SETTINGS, payload, len);
    this->send_brightness_(brightness_int);
    return;
  }
  if (this->protocol_ == Protocol::STOCK) {
    uint8_t payload[STOCK_SETTINGS_SIZE];
    const size_t len =
        build_stock_settings(payload, this->leading_edge_, fade_rate, this->warmup_brightness_, this->warmup_time_);
    this->send_command_(STOCK_CMD_SETTINGS, payload, len);
    this->send_brightness_(brightness_int);
    return;
  }
  if (this->protocol_ != Protocol::REPLACEMENT) {
    return;
  }

  const uint8_t payload[] = {
      // Brightness (%) * 10.
      static_cast<uint8_t>(brightness_int & 0xff),
      static_cast<uint8_t>(brightness_int >> 8),
      // Leading / trailing edge [0x01 = leading, 0x02 = trailing].
      this->leading_edge_ ? uint8_t{0x01} : uint8_t{0x02},
      0x00,
      // Fade rate.
      static_cast<uint8_t>(fade_rate & 0xff),
      static_cast<uint8_t>(fade_rate >> 8),
      // Warmup brightness.
      static_cast<uint8_t>(this->warmup_brightness_ & 0xff),
      static_cast<uint8_t>(this->warmup_brightness_ >> 8),
      // Warmup time.
      static_cast<uint8_t>(this->warmup_time_ & 0xff),
      static_cast<uint8_t>(this->warmup_time_ >> 8),
  };
  static_assert(size(payload) == REPLACEMENT_SETTINGS_SIZE, "Invalid payload size");

  this->send_command_(REPLACEMENT_CMD_SETTINGS, payload, REPLACEMENT_SETTINGS_SIZE);

  // Also send brightness separately as it is ignored above.
  this->send_brightness_(brightness_int);
}

bool ShellyDimmer::send_command_(uint8_t cmd, const uint8_t *const payload, uint8_t len) {
  // Buffer for hex formatting: max frame size * 2 + null (covers any payload)
  char hex_buf[SHELLY_DIMMER_PROTO_MAX_FRAME_SIZE * 2 + 1];
  ESP_LOGD(TAG, "Sending command: 0x%02x (%d bytes) payload 0x%s", cmd, len,
           format_hex_to(hex_buf, sizeof(hex_buf), payload, len));

  // Prepare a command frame.
  uint8_t frame[SHELLY_DIMMER_PROTO_MAX_FRAME_SIZE];
  const size_t frame_len = this->frame_command_(frame, cmd, payload, len);

  // Write the frame and wait for acknowledgement.
  int retries = SHELLY_DIMMER_MAX_RETRIES;
  while (retries--) {
    // Kept bytes of an earlier reply must not merge into this one
    this->reader_.drop_kept();
    this->write_array(frame, frame_len);
    this->flush();

    ESP_LOGD(TAG, "Command sent, waiting for reply");
    const uint32_t tx_time = millis();
    uint32_t last_rx = tx_time;
    for (uint32_t now = tx_time; now - tx_time < SHELLY_DIMMER_ACK_TIMEOUT; now = millis()) {
      if (this->read_frame_(now, last_rx)) {
        return true;
      }
      delay(1);
    }
    ESP_LOGW(TAG, "Timeout while waiting for reply");
  }
  ESP_LOGW(TAG, "Failed to send command");
  return false;
}

size_t ShellyDimmer::frame_command_(uint8_t *data, uint8_t cmd, const uint8_t *const payload, size_t len) {
  uint8_t *p = data;
  *p++ = SHELLY_DIMMER_PROTO_START_BYTE;
  *p++ = ++this->seq_;
  *p++ = cmd;
  *p++ = len;

  if (payload != nullptr) {
    std::memcpy(p, payload, len);
    p += len;
  }

  // Checksum over the sequence, command, length and payload bytes
  p = put_be16(p, sum16_bytes(data + 1, 3 + len));
  *p++ = SHELLY_DIMMER_PROTO_END_BYTE;
  return p - data;
}

bool ShellyDimmer::read_frame_(uint32_t now, uint32_t &last_rx) {
  bool received = false;
  auto handler = [this, &received](const uint8_t *frame, size_t len) {
    // The checksum covers seq, cmd, length and payload
    if (frame[len - 1] != SHELLY_DIMMER_PROTO_END_BYTE ||
        encode_uint16(frame[len - 3], frame[len - 2]) != sum16_bytes(frame + 1, len - 4)) {
      return false;
    }
    this->handle_frame_(frame);
    received = true;
    return true;
  };
  this->read_frames(this->reader_, handler, now, last_rx, SHELLY_DIMMER_RX_GAP);
  return received;
}

bool ShellyDimmer::handle_frame_(const uint8_t *frame) {
  const uint8_t seq = frame[1];
  const uint8_t cmd = frame[2];
  const uint8_t payload_len = frame[3];

  ESP_LOGD(TAG, "Got frame: 0x%02x", cmd);

  // Compare with expected identifier as the frame is always a response to
  // our previously sent command.
  if (seq != this->seq_) {
    return false;
  }

  const uint8_t *payload = frame + PayloadLength::PAYLOAD_AT;

  if (this->detecting_) {
    // Only the length of the poll reply is used to identify the firmware.
    if (cmd == CMD_POLL) {
      this->detect_poll_len_ = payload_len;
      return true;
    }
    return false;
  }

  if (this->protocol_ == Protocol::STOCK) {
    return this->handle_stock_frame_(cmd, payload, payload_len);
  }
  if (this->protocol_ != Protocol::REPLACEMENT) {
    return false;
  }

  // Handle response.
  switch (cmd) {
    case CMD_POLL: {
      if (payload_len < REPLACEMENT_POLL_SIZE) {
        return false;
      }

      const uint8_t hw_version = payload[0];
      // payload[1] is unused.
      const uint16_t brightness = encode_uint16(payload[3], payload[2]);

      const uint32_t power_raw = encode_uint32(payload[7], payload[6], payload[5], payload[4]);

      const uint32_t voltage_raw = encode_uint32(payload[11], payload[10], payload[9], payload[8]);

      const uint32_t current_raw = encode_uint32(payload[15], payload[14], payload[13], payload[12]);

      const uint16_t fade_rate = payload[16];

      float power = 0;
      if (power_raw > 0) {
        power = POWER_SCALING_FACTOR / static_cast<float>(power_raw);
      }

      float voltage = 0;
      if (voltage_raw > 0) {
        voltage = VOLTAGE_SCALING_FACTOR / static_cast<float>(voltage_raw);
      }

      float current = 0;
      if (current_raw > 0) {
        current = CURRENT_SCALING_FACTOR / static_cast<float>(current_raw);
      }

      ESP_LOGI(TAG,
               "Got dimmer data:\n"
               "  HW version: %d\n"
               "  Brightness: %d\n"
               "  Fade rate:  %d\n"
               "  Power:      %f W\n"
               "  Voltage:    %f V\n"
               "  Current:    %f A",
               hw_version, brightness, fade_rate, power, voltage, current);

      // Update sensors.
      PUBLISH_STATE(this->power_sensor_, power);
      PUBLISH_STATE(this->voltage_sensor_, voltage);
      PUBLISH_STATE(this->current_sensor_, current);

      return true;
    }
    case REPLACEMENT_CMD_VERSION: {
      if (payload_len < 2) {
        return false;
      }

      this->version_minor_ = payload[0];
      this->version_major_ = payload[1];
      return true;
    }
    case REPLACEMENT_CMD_SWITCH:
    case REPLACEMENT_CMD_SETTINGS: {
      return payload_len >= 1 && payload[0] == 0x01;
    }
    default: {
      return false;
    }
  }
}

bool ShellyDimmer::handle_stock_frame_(uint8_t cmd, const uint8_t *payload, uint8_t payload_len) {
  switch (cmd) {
    case STOCK_CMD_VERSION: {
      // {0x6f, 0x03}: minor 111, major 3.
      if (payload_len < 2) {
        return false;
      }
      this->version_minor_ = payload[0];
      this->version_major_ = payload[1];
      return true;
    }
    case CMD_POLL: {
      if (this->model_ == Model::DIMMER_1) {
        return this->handle_d1_poll_(payload, payload_len);
      }
      StockPoll poll;
      if (!parse_stock_poll(payload, payload_len, poll)) {
        return false;
      }
      const bool mains_60hz = (poll.flags & STOCK_FLAG_60HZ) != 0;
      this->stock_ready_ = (poll.flags & STOCK_FLAG_READY) != 0;
      const float power = stock_power_watts(poll.power_raw, mains_60hz, this->stock_power_cal_);

      ESP_LOGD(TAG,
               "Got stock dimmer data:\n"
               "  Level:       %d\n"
               "  Power raw:   %" PRIu32 "\n"
               "  Power:       %f W\n"
               "  Protection:  0x%04x\n"
               "  Flags:       0x%04x (leading edge %s, 60 Hz %s, ready %s)",
               poll.level, poll.power_raw, power, poll.protection, poll.flags,
               YESNO(poll.flags & STOCK_FLAG_LEADING_EDGE), YESNO(mains_60hz), YESNO(poll.flags & STOCK_FLAG_READY));

      // The STM32 switches the output off by itself on these faults and keeps the latch until the
      // next brightness command.  The component only reports them.
      if (poll.protection != this->last_protection_flags_) {
        if (poll.protection & STOCK_PROT_PEAK_LIMIT) {
          ESP_LOGW(TAG, "STM32 latched a protection fault (poll bit 4, ADC peak limit); the output is off");
        }
        if (poll.protection & STOCK_PROT_MAINS_FREQUENCY) {
          ESP_LOGW(TAG, "STM32 reports a mains frequency fault");
        }
        if (poll.protection == 0) {
          ESP_LOGI(TAG, "STM32 protection flags cleared");
        }
        this->last_protection_flags_ = poll.protection;
      }
      if (this->protection_fault_binary_sensor_ != nullptr) {
        this->protection_fault_binary_sensor_->publish_state((poll.protection & STOCK_PROT_PEAK_LIMIT) != 0);
      }
      if (this->mains_fault_binary_sensor_ != nullptr) {
        this->mains_fault_binary_sensor_->publish_state((poll.protection & STOCK_PROT_MAINS_FREQUENCY) != 0);
      }

      PUBLISH_STATE(this->power_raw_sensor_, static_cast<float>(poll.power_raw));
      if (!std::isnan(power)) {
        PUBLISH_STATE(this->power_sensor_, power);
      }
      return true;
    }
    case STOCK_CMD_SWITCH:
    case STOCK_CMD_SETTINGS: {
      return payload_len >= 1 && payload[0] == 0x01;
    }
    default: {
      return false;
    }
  }
}

bool ShellyDimmer::handle_d1_poll_(const uint8_t *payload, uint8_t payload_len) {
  D1Poll poll;
  if (!parse_d1_poll(payload, payload_len, poll)) {
    return false;
  }
  // The Dimmer 1 firmware has no start-up ready flag.
  this->stock_ready_ = true;
  const float power = d1_power_watts(poll.pulses, this->d1_k_pulse_);
  ESP_LOGD(TAG,
           "Got Dimmer 1 data:\n"
           "  Level:   %d\n"
           "  Pulses:  %" PRIu32 "\n"
           "  Power:   %f W\n"
           "  Error:   %u",
           poll.level, poll.pulses, power, poll.error);
  if (poll.error != this->last_d1_error_) {
    if (poll.error != 0) {
      ESP_LOGW(TAG, "STM32 reports a load error (half-wave imbalance); Shelly's firmware switches off on it");
    }
    this->last_d1_error_ = poll.error;
  }
  if (this->load_error_binary_sensor_ != nullptr) {
    this->load_error_binary_sensor_->publish_state(poll.error != 0);
  }
  PUBLISH_STATE(this->power_raw_sensor_, static_cast<float>(poll.pulses));
  PUBLISH_STATE(this->power_sensor_, power);
  return true;
}

void ShellyDimmer::reset_(bool boot0) {
  ESP_LOGD(TAG, "Reset STM32, boot0=%d", boot0);

  // The STM32 bootloader needs even parity, the regular firmware none
  this->parent_->set_parity(boot0 ? uart::UART_CONFIG_PARITY_EVEN : uart::UART_CONFIG_PARITY_NONE);
  this->parent_->load_settings(false);
  this->flush();

  this->pin_boot0_->digital_write(boot0);
  this->pin_nrst_->digital_write(false);

  // Wait 50ms for the STM32 to reset.
  delay(50);  // NOLINT

  this->discard_available();

  this->pin_nrst_->digital_write(true);
  // Wait 50ms for the STM32 to boot.
  delay(50);  // NOLINT

  ESP_LOGD(TAG, "Reset STM32 done");
}

}  // namespace esphome::shelly_dimmer

#endif  // USE_ESP8266
