#pragma once

#ifdef USE_ESP8266

#include "esphome/core/component.h"
#include "esphome/core/log.h"
#include "esphome/core/preferences.h"
#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/light/light_output.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/uart/uart.h"

#include "esphome/core/frame_reader.h"

#include "brightness.h"
#include "shelly_protocol.h"

#include <functional>
#include <optional>

namespace esphome::shelly_dimmer {

using proto::FirmwareType;
using proto::Model;
using proto::Protocol;

class ShellyDimmer final : public PollingComponent, public light::LightOutput, public uart::UARTDevice {
  SUB_SENSOR(power)
  SUB_SENSOR(voltage)
  SUB_SENSOR(current)
  /// Stock firmware only: uncalibrated power estimate (no unit), for calibrating k_apparent.
  SUB_SENSOR(power_raw)
  /// Stock firmware only: protection fault latched by the STM32 (poll bit 4, ADC peak limit;
  /// YAML key protection_fault, formerly overcurrent).
  SUB_BINARY_SENSOR(protection_fault)
  /// Stock firmware only: mains frequency fault latched by the STM32.
  SUB_BINARY_SENSOR(mains_fault)
  /// Dimmer 1 only: the STM32's half-wave imbalance error (Shelly treats it as overpower).
  SUB_BINARY_SENSOR(load_error)

 private:
  // Holds the largest reply, a 24 byte poll (stock firmware: 23 bytes)
  static constexpr uint16_t SHELLY_DIMMER_BUFFER_SIZE = 32;
  static constexpr uint8_t SHELLY_DIMMER_PROTO_START_BYTE = 0x01;
  static constexpr uint8_t SHELLY_DIMMER_PROTO_END_BYTE = 0x04;

 public:
  float get_setup_priority() const override { return setup_priority::LATE; }

  bool is_running_configured_version() const;
  void handle_firmware();
  void setup() override;
  void update() override;
  void dump_config() override;

  light::LightTraits get_traits() override {
    auto traits = light::LightTraits();
    traits.set_supported_color_modes({light::ColorMode::BRIGHTNESS});
    return traits;
  }

  void setup_state(light::LightState *state) override { this->state_ = state; }
  void write_state(light::LightState *state) override;

  void set_nrst_pin(GPIOPin *nrst_pin) { this->pin_nrst_ = nrst_pin; }
  void set_boot0_pin(GPIOPin *boot0_pin) { this->pin_boot0_ = boot0_pin; }

  void set_leading_edge(bool leading_edge) { this->leading_edge_ = leading_edge; }
  void set_warmup_brightness(uint16_t warmup_brightness) { this->warmup_brightness_ = warmup_brightness; }
  void set_warmup_time(uint16_t warmup_time) { this->warmup_time_ = warmup_time; }
  void set_fade_rate(uint16_t fade_rate) { this->fade_rate_ = fade_rate; }
  void set_min_brightness(uint16_t min_brightness) { this->min_brightness_ = min_brightness; }
  void set_max_brightness(uint16_t max_brightness) { this->max_brightness_ = max_brightness; }
  /// Optional user curve applied to the relative brightness before the min/max mapping.
  void set_brightness_transform(std::function<std::optional<float>(float)> transform) {
    this->brightness_transform_ = std::move(transform);
  }
  /// Firmware the configuration expects, and whether it may be flashed.
  void set_firmware_type(FirmwareType type) { this->firmware_type_ = type; }
  void set_update(bool update) { this->update_ = update; }
  /// Allow replacing a detected stock firmware with the replacement firmware.
  void set_replace_stock_firmware(bool allow) { this->replace_stock_firmware_ = allow; }
  /// Protocol to use: UNKNOWN = detect (default), or require one.
  void set_protocol(Protocol protocol) { this->configured_protocol_ = protocol; }
  void set_stock_power_calibration(int32_t k_apparent, int32_t corr60hz, bool bypass) {
    this->stock_power_cal_ = {k_apparent, corr60hz, bypass};
  }

  /// Device model (default Dimmer 2).
  void set_model(Model model) { this->model_ = model; }
  /// Dimmer 1: power_W = k_pulse / pulse period.
  void set_d1_k_pulse(uint32_t k_pulse) { this->d1_k_pulse_ = k_pulse; }

  /// Protocol detected at start-up.
  Protocol get_protocol() const { return this->protocol_; }

 protected:
  GPIOPin *pin_nrst_;
  GPIOPin *pin_boot0_;

  uint8_t seq_{0};
  // Start byte, seq, cmd, payload length, payload, checksum (2), end byte
  using PayloadLength = PayloadLengthU8<LengthField{.offset = 3, .trailer = 3}>;
  using Frame = FrameFormat<FrameHeader<SHELLY_DIMMER_PROTO_START_BYTE>, PayloadLength>;
  LengthFrameReader<SHELLY_DIMMER_BUFFER_SIZE, Frame> reader_;

  // Firmware version and protocol detected at start-up.
  uint8_t version_major_{0};
  uint8_t version_minor_{0};
  Protocol protocol_{Protocol::UNKNOWN};
  bool forced_mismatch_{false};
  // Protocol the STM32 answered with (also on a forced mismatch), for the flash policy.
  Protocol answered_protocol_{Protocol::UNKNOWN};
  // True while the start-up poll is in flight: replies are only measured, not interpreted.
  bool detecting_{false};
  // Payload length of the detection poll reply (-1: none).
  int16_t detect_poll_len_{-1};

  // Configuration.
  Model model_{Model::DIMMER_2};
  uint32_t d1_k_pulse_{proto::D1_DEFAULT_K_PULSE};
  uint16_t last_d1_error_{0};
  FirmwareType firmware_type_{FirmwareType::REPLACEMENT};
  bool update_{false};
  bool replace_stock_firmware_{false};
  Protocol configured_protocol_{Protocol::UNKNOWN};
  bool leading_edge_{false};
  uint16_t warmup_brightness_{100};
  uint16_t warmup_time_{20};
  uint16_t fade_rate_{0};
  uint16_t min_brightness_{0};
  uint16_t max_brightness_{1000};
  proto::StockPowerCalibration stock_power_cal_{};
  uint16_t last_protection_flags_{0};
  // Stock firmware: start-up calibration finished (poll flag bit 15).
  bool stock_ready_{false};

  BrightnessTransform brightness_transform_{};
  light::LightState *state_{nullptr};

  // Record of an image this node flashed, kept in the ESP8266 preferences.  The stock and the
  // reconstructed firmware are byte-identical and both report 3.111, so this record is the only
  // way the logs can tell a reconstructed image flashed by this node from a factory firmware.
  struct FlashRecord {
    uint32_t magic;
    uint8_t type;
    uint8_t major;
    uint8_t minor;
    uint8_t reserved;
  };
  static constexpr uint32_t FLASH_RECORD_MAGIC = 0x53444d32;  // "SDM2"
  ESPPreferenceObject flash_pref_;
  FlashRecord flash_record_{};

  bool ready_{false};
  bool configured_{false};
  uint16_t brightness_{0};

  /// Convert relative brightness into a dimmer brightness value.
  uint16_t convert_brightness_(float brightness);

  /// Sends the given brightness value.
  void send_brightness_(uint16_t brightness);

  /// Sends dimmer configuration.
  void send_settings_();

  /// Detects the protocol with a poll (the only command both firmwares handle without side
  /// effects), then queries the version with the command of the detected protocol.
  void detect_firmware_();

  /// Sends settings and the current brightness once the protocol is known.  With the stock
  /// firmware this waits until the STM32 reports that its start-up calibration is done.
  void configure_dimmer_();

  /// Bounded identification (polls and version queries only).  True when protocol and version
  /// are known; the allowlist decides afterwards.
  bool identify_();
  /// Allowlist entry of the running coprocessor firmware, or nullptr.
  const compat::Entry *running_entry_() const;
  /// Logs the rejection with all diagnostics and fails the component permanently.
  void fail_setup_(const char *reason);

  /// Handles a reply of the stock firmware.
  bool handle_stock_frame_(uint8_t cmd, const uint8_t *payload, uint8_t payload_len);

  /// Handles a poll reply of the Dimmer 1 stock firmware.
  bool handle_d1_poll_(const uint8_t *payload, uint8_t payload_len);

  /// Describes where a running 3.111 image came from, as far as this node knows.
  const char *image_origin_() const;

  /// Performs a firmware upgrade.
  bool upgrade_firmware_();

  /// Sends a command and waits for an acknowledgement.
  bool send_command_(uint8_t cmd, const uint8_t *payload, uint8_t len);

  /// Frames a given command payload.
  size_t frame_command_(uint8_t *data, uint8_t cmd, const uint8_t *payload, size_t len);

  /// Reads a response frame.
  bool read_frame_(uint32_t now, uint32_t &last_rx);

  /// Handles a complete frame.
  bool handle_frame_(const uint8_t *frame);

  /// Reset STM32 into the bootloader (boot0) or the firmware, with the UART parity each needs.
  void reset_(bool boot0);
};

}  // namespace esphome::shelly_dimmer

#endif  // USE_ESP8266
