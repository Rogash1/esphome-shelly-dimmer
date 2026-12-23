#pragma once

#ifdef USE_ESP32

#include "esphome/core/component.h"
#include "esphome/core/hal.h"
#include "esphome/components/binary_sensor/binary_sensor.h"
#include "esphome/components/light/light_output.h"
#include "esphome/components/light/light_state.h"
#include "esphome/components/sensor/sensor.h"
#include "esphome/components/uart/uart.h"

#include "brightness.h"
#include "shelly_protocol.h"
#include "stes_protocol.h"

namespace esphome::shelly_dimmer {

/// Backend for the Shelly Dimmer Gen3 / Gen4 / Gen4 US with their stock coprocessor firmware.
/// The coprocessor firmware is never flashed or reconfigured: only identification, state,
/// measurement and set-level commands are sent (see stes::is_allowed_command()).
class ShellyStesDimmer final : public PollingComponent, public light::LightOutput, public uart::UARTDevice {
  SUB_SENSOR(power)
  SUB_SENSOR(voltage)
  SUB_SENSOR(current)
  SUB_BINARY_SENSOR(overtemperature)
  SUB_BINARY_SENSOR(protection_latch)
  SUB_BINARY_SENSOR(undervoltage)
  SUB_BINARY_SENSOR(uncalibrated)
  SUB_BINARY_SENSOR(calibrating)
  SUB_BINARY_SENSOR(no_sync)
  SUB_BINARY_SENSOR(no_load)

 public:
  float get_setup_priority() const override { return setup_priority::LATE; }
  void setup() override;
  void loop() override;
  void update() override;
  void dump_config() override;

  light::LightTraits get_traits() override {
    auto traits = light::LightTraits();
    traits.set_supported_color_modes({light::ColorMode::BRIGHTNESS});
    return traits;
  }
  void setup_state(light::LightState *state) override { this->state_ = state; }
  void write_state(light::LightState *state) override;

  void set_model(proto::Model model) { this->model_ = model; }
  void set_nrst_pin(GPIOPin *pin) { this->pin_nrst_ = pin; }
  void set_boot0_pin(GPIOPin *pin) { this->pin_boot0_ = pin; }
  void set_min_brightness(uint16_t v) { this->min_brightness_ = v; }
  void set_max_brightness(uint16_t v) { this->max_brightness_ = v; }
  void set_brightness_transform(BrightnessTransform t) { this->brightness_transform_ = std::move(t); }
  /// Ramp time the coprocessor uses for each level change, in 0.1 s.
  void set_coprocessor_transition(uint16_t ds) { this->transition_ds_ = ds; }
  void set_coprocessor_gamma(float gamma) { this->gamma_ = gamma; }

  /// Clears a latched hardware protection: turns the light off and sends level 0 with the reset
  /// command.  Never called automatically; call it from an automation after fixing the cause.
  void reset_protection();

  /// Allowlist entry of the identified coprocessor firmware (nullptr until identified).
  const compat::Entry *get_firmware_entry() const { return this->entry_; }
  bool is_ready() const { return this->ready_; }

 protected:
  /// Bounded, blocking identification with the version query only.  False on any failure.
  bool identify_();
  /// Logs the rejection with all diagnostics and fails the component permanently.
  void fail_setup_(const char *reason);
  void start_request_(uint8_t cmd, const uint8_t *data, size_t len);
  void next_request_();
  void handle_reply_(const stes::Reply &reply);
  void handle_state_(const stes::State &state);
  void publish_conditions_(uint8_t condition);

  proto::Model model_{proto::Model::GEN3};
  GPIOPin *pin_nrst_{nullptr};
  GPIOPin *pin_boot0_{nullptr};
  uint16_t min_brightness_{0};
  uint16_t max_brightness_{stes::MAX_LEVEL};
  BrightnessTransform brightness_transform_{};
  uint16_t transition_ds_{1};
  float gamma_{1.0f};
  light::LightState *state_{nullptr};

  bool ready_{false};
  const compat::Entry *entry_{nullptr};
  uint8_t version_[2]{0, 0};
  // Status and length of the version reply (for diagnostics); -1: none.
  int16_t version_status_{-1};

  stes::Parser parser_;
  // In-flight request (one at a time, as Shelly's own driver does).
  bool busy_{false};
  uint8_t frame_[stes::MAX_REQUEST_LEN + 4]{};
  size_t frame_len_{0};
  uint8_t inflight_cmd_{0};
  uint32_t sent_at_{0};
  uint8_t retries_{0};

  // Work queued for the next free slot.
  bool want_state_{false};
  bool want_measure_{false};
  bool want_reset_{false};
  bool level_pending_{false};
  uint16_t pending_level_{0};
  uint16_t sent_level_{0xffff};

  uint8_t last_condition_{0xff};
};

}  // namespace esphome::shelly_dimmer

#endif  // USE_ESP32
