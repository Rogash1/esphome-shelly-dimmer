#include "esphome/core/defines.h"

#ifdef USE_ESP32

#include "shelly_stes_dimmer.h"

#include "esphome/core/application.h"
#include "esphome/core/helpers.h"
#include "esphome/core/log.h"

namespace esphome::shelly_dimmer {

namespace {
ESPHOME_LOG_TAG(TAG, "shelly_dimmer.stes");

// Time the coprocessor may still need after the ESP started (it is not reset by the component).
constexpr uint32_t BOOT_WAIT_MS = 300;
// Shelly's driver: 400 ms reply timeout.
constexpr uint32_t REPLY_TIMEOUT_MS = 400;
constexpr uint8_t MAX_RETRIES = 3;
// Identification: this many version queries (each REPLY_TIMEOUT_MS), then setup fails.
constexpr uint8_t IDENTIFY_ATTEMPTS = 4;
}  // namespace

void ShellyStesDimmer::setup() {
  // BOOT0 low: the coprocessor must run its own firmware, never the ROM bootloader.  NRST is only
  // released, never pulsed: a reset is not needed for identification, and it is not known whether
  // it would clear the coprocessor's hardware protection latch.
  if (this->pin_boot0_ != nullptr) {
    this->pin_boot0_->setup();
    this->pin_boot0_->digital_write(false);
  }
  if (this->pin_nrst_ != nullptr) {
    this->pin_nrst_->digital_write(true);
    this->pin_nrst_->setup();
    this->pin_nrst_->digital_write(true);
  }

  if (!this->identify_()) {
    return;  // failed: nothing else is sent, pending or restored states are dropped
  }

  ESP_LOGI(TAG, "Coprocessor firmware %s (version %u.%u) is supported for %s (%s)", this->entry_->id,
           this->version_[0], this->version_[1], proto::model_to_string(this->model_),
           this->entry_->hardware_validated ? "hardware-validated" : "software-tested only, not hardware-validated");
  this->ready_ = true;
  this->want_state_ = true;
  this->want_measure_ = true;
  // Apply the state the light restored (or the user set) before identification finished.
  if (this->state_ != nullptr) {
    float brightness = 0.0f;
    this->state_->current_values_as_brightness(&brightness);
    this->pending_level_ =
        map_brightness(brightness, this->brightness_transform_, this->min_brightness_, this->max_brightness_);
    this->level_pending_ = true;
  }
}

bool ShellyStesDimmer::identify_() {
  const uint32_t boot_start = millis();
  while (millis() - boot_start < BOOT_WAIT_MS) {
    App.feed_wdt();
    delay(10);  // NOLINT
  }
  // Drop whatever the coprocessor printed during its start.
  uint8_t b;
  while (this->available() && this->read_byte(&b)) {
  }

  const uint8_t hw_rev = 0;  // as Shelly's ESP firmware sends it
  uint8_t frame[stes::MAX_REQUEST_LEN + 4];
  const size_t frame_len = stes::build_frame(frame, stes::CMD_VERSION, &hw_rev, 1);
  for (uint8_t attempt = 0; attempt < IDENTIFY_ATTEMPTS; attempt++) {
    this->parser_.reset();
    this->write_array(frame, frame_len);
    const uint32_t sent = millis();
    while (millis() - sent < REPLY_TIMEOUT_MS) {
      while (this->available() && this->read_byte(&b)) {
        if (!this->parser_.feed(b))
          continue;
        stes::Reply reply;
        if (!stes::decode_reply(this->parser_.frame(), this->parser_.frame_len(), reply) ||
            reply.cmd != stes::CMD_VERSION) {
          continue;
        }
        this->version_status_ = reply.status;
        if (!stes::parse_version(reply, this->version_[0], this->version_[1])) {
          this->fail_setup_("Malformed coprocessor version reply");
          return false;
        }
        this->entry_ = compat::find(static_cast<uint8_t>(this->model_), compat::Protocol::STES, this->version_[0],
                                    this->version_[1]);
        if (this->entry_ == nullptr) {
          this->fail_setup_("Unsupported coprocessor firmware (not in the compatibility manifest for this model)");
          return false;
        }
        return true;
      }
      App.feed_wdt();
      delay(1);  // NOLINT
    }
    ESP_LOGD(TAG, "No version reply (attempt %u of %u)", attempt + 1, IDENTIFY_ATTEMPTS);
  }
  this->fail_setup_("Coprocessor firmware could not be identified (no version reply)");
  return false;
}

void ShellyStesDimmer::fail_setup_(const char *reason) {
  char supported[160];
  compat::format_supported(static_cast<uint8_t>(this->model_), supported, sizeof(supported));
  ESP_LOGE(TAG,
           "%s.\n"
           "  Model: %s\n"
           "  Coprocessor firmware version: %u.%u (reported by the STM32 coprocessor, not the ESP; 0.0 = none)\n"
           "  Coprocessor protocol: stes (version reply status %d)\n"
           "  Supported coprocessor firmware for this model: %s\n"
           "  The light is not controlled, nothing is configured, calibrated or flashed, and no further commands "
           "are sent.",
           reason, proto::model_to_string(this->model_), this->version_[0], this->version_[1], this->version_status_,
           supported);
  this->ready_ = false;
  this->entry_ = nullptr;
  this->level_pending_ = false;
  this->want_state_ = false;
  this->want_measure_ = false;
  this->want_reset_ = false;
  this->stop_poller();
  this->mark_failed();
}

void ShellyStesDimmer::loop() {
  if (this->is_failed() || !this->ready_)
    return;
  const uint32_t now = millis();

  uint8_t b;
  while (this->available() && this->read_byte(&b)) {
    if (!this->parser_.feed(b))
      continue;
    stes::Reply reply;
    if (!stes::decode_reply(this->parser_.frame(), this->parser_.frame_len(), reply)) {
      continue;
    }
    if (!this->busy_ || reply.cmd != this->inflight_cmd_) {
      ESP_LOGV(TAG, "Unexpected reply 0x%02x", reply.cmd);
      continue;
    }
    this->busy_ = false;
    this->handle_reply_(reply);
  }

  if (this->busy_ && now - this->sent_at_ >= REPLY_TIMEOUT_MS) {
    if (this->retries_ < MAX_RETRIES) {
      this->retries_++;
      ESP_LOGD(TAG, "No reply to 0x%02x, retry %u", this->inflight_cmd_, this->retries_);
      this->parser_.reset();
      this->write_array(this->frame_, this->frame_len_);
      this->sent_at_ = now;
    } else {
      ESP_LOGW(TAG, "No reply to command 0x%02x", this->inflight_cmd_);
      this->busy_ = false;
      if (this->inflight_cmd_ == stes::CMD_SET_LEVEL || this->inflight_cmd_ == stes::CMD_SET_RESET) {
        // Not acknowledged: send it again with the next free slot.
        this->level_pending_ = true;
        this->sent_level_ = 0xffff;
      }
    }
  }

  if (!this->busy_) {
    this->next_request_();
  }
}

void ShellyStesDimmer::next_request_() {
  if (this->is_failed() || !this->ready_)
    return;

  uint8_t data[6];
  if (this->want_reset_) {
    this->want_reset_ = false;
    const size_t n = stes::build_set_level(data, 0, this->transition_ds_, this->gamma_);
    this->pending_level_ = 0;
    this->level_pending_ = false;
    this->sent_level_ = 0;
    this->start_request_(stes::CMD_SET_RESET, data, n);
    return;
  }
  if (this->level_pending_) {
    this->level_pending_ = false;
    const size_t n = stes::build_set_level(data, this->pending_level_, this->transition_ds_, this->gamma_);
    this->sent_level_ = this->pending_level_;
    this->start_request_(stes::CMD_SET_LEVEL, data, n);
    return;
  }
  const uint8_t channel = 0;
  if (this->want_state_) {
    this->want_state_ = false;
    this->start_request_(stes::CMD_GET_STATE, &channel, 1);
    return;
  }
  if (this->want_measure_) {
    this->want_measure_ = false;
    this->start_request_(stes::CMD_MEASURE, &channel, 1);
  }
}

void ShellyStesDimmer::start_request_(uint8_t cmd, const uint8_t *data, size_t len) {
  if (this->is_failed() || !this->ready_ || !stes::is_allowed_command(cmd))
    return;
  this->frame_len_ = stes::build_frame(this->frame_, cmd, data, len);
  if (this->frame_len_ == 0)
    return;
  this->inflight_cmd_ = cmd;
  this->retries_ = 0;
  this->busy_ = true;
  this->sent_at_ = millis();
  this->parser_.reset();
  this->write_array(this->frame_, this->frame_len_);
}

void ShellyStesDimmer::handle_reply_(const stes::Reply &reply) {
  switch (reply.cmd) {
    case stes::CMD_GET_STATE:
    case stes::CMD_SET_LEVEL:
    case stes::CMD_SET_RESET: {
      stes::State state;
      if (!stes::parse_state(reply, state)) {
        ESP_LOGW(TAG, "Malformed state reply (cmd 0x%02x, status 0x%02x, %u bytes)", reply.cmd, reply.status,
                 reply.data_len);
        return;
      }
      if (reply.cmd != stes::CMD_GET_STATE && state.status == stes::STATUS_REFUSED) {
        ESP_LOGW(TAG, "Coprocessor refused level %u (protection active or calibration running)", this->sent_level_);
      }
      this->handle_state_(state);
      return;
    }
    case stes::CMD_MEASURE: {
      stes::Measurement m;
      if (!stes::parse_measurement(reply, m)) {
        ESP_LOGW(TAG, "Malformed measurement reply (status 0x%02x)", reply.status);
        return;
      }
      ESP_LOGD(TAG, "Measurement: %.1f W, %.0f V, %.3f A", m.power_w, m.voltage_v, m.current_a);
      if (this->power_sensor_ != nullptr)
        this->power_sensor_->publish_state(m.power_w);
      if (this->voltage_sensor_ != nullptr)
        this->voltage_sensor_->publish_state(m.voltage_v);
      if (this->current_sensor_ != nullptr)
        this->current_sensor_->publish_state(m.current_a);
      return;
    }
    default:
      return;
  }
}

void ShellyStesDimmer::handle_state_(const stes::State &state) {
  ESP_LOGD(TAG, "State: requested %u, actual %u, status 0x%02x, condition 0x%02x", state.requested_level,
           state.actual_level, state.dimmer_status, state.condition);
  this->publish_conditions_(state.condition);
}

void ShellyStesDimmer::publish_conditions_(uint8_t condition) {
  if (condition != this->last_condition_) {
    if (condition & stes::COND_OVERTEMPERATURE)
      ESP_LOGW(TAG, "Coprocessor reports overtemperature; the output is off");
    if (condition & stes::COND_PROTECTION_LATCH)
      ESP_LOGW(TAG, "Coprocessor hardware protection fault latched (cause not verified); the output is off until "
                    "reset_protection() is called");
    if (condition & stes::COND_UNDERVOLTAGE)
      ESP_LOGW(TAG, "Coprocessor reports undervoltage");
    if (condition & stes::COND_NO_SYNC)
      ESP_LOGW(TAG, "Coprocessor reports no mains synchronisation");
    if (condition & stes::COND_UNCALIBRATED)
      ESP_LOGI(TAG, "Coprocessor reports: load not calibrated%s", (condition & stes::COND_NO_LOAD) ? " (no load)" : "");
    this->last_condition_ = condition;
  }
  struct Bit {
    binary_sensor::BinarySensor *sensor;
    uint8_t mask;
  };
  const Bit bits[] = {
      {this->overtemperature_binary_sensor_, stes::COND_OVERTEMPERATURE},
      {this->protection_latch_binary_sensor_, stes::COND_PROTECTION_LATCH},
      {this->undervoltage_binary_sensor_, stes::COND_UNDERVOLTAGE},
      {this->uncalibrated_binary_sensor_, stes::COND_UNCALIBRATED},
      {this->calibrating_binary_sensor_, stes::COND_CALIBRATING},
      {this->no_sync_binary_sensor_, stes::COND_NO_SYNC},
      {this->no_load_binary_sensor_, stes::COND_NO_LOAD},
  };
  for (const Bit &bit : bits) {
    if (bit.sensor != nullptr)
      bit.sensor->publish_state((condition & bit.mask) != 0);
  }
}

void ShellyStesDimmer::update() {
  if (this->is_failed() || !this->ready_)
    return;
  this->want_state_ = true;
  this->want_measure_ = true;
}

void ShellyStesDimmer::write_state(light::LightState *state) {
  if (this->is_failed())
    return;  // never queued after a setup failure
  float brightness = 0.0f;
  state->current_values_as_brightness(&brightness);
  const uint16_t level =
      map_brightness(brightness, this->brightness_transform_, this->min_brightness_, this->max_brightness_);
  if (level == this->sent_level_ && !this->level_pending_)
    return;
  this->pending_level_ = level;
  // Before identification the level is only kept; it is sent once the firmware is accepted.
  this->level_pending_ = true;
}

void ShellyStesDimmer::reset_protection() {
  if (this->is_failed() || !this->ready_) {
    ESP_LOGW(TAG, "reset_protection() ignored: coprocessor firmware not accepted");
    return;
  }
  ESP_LOGW(TAG, "Resetting the coprocessor protection latch on request (light off)");
  if (this->state_ != nullptr) {
    this->state_->make_call().set_state(false).set_transition_length(0).perform();
  }
  this->want_reset_ = true;
}

void ShellyStesDimmer::dump_config() {
  char supported[160];
  compat::format_supported(static_cast<uint8_t>(this->model_), supported, sizeof(supported));
  ESP_LOGCONFIG(TAG,
                "Shelly dimmer (STES backend):\n"
                "  Model: %s\n"
                "  Supported coprocessor firmware: %s\n"
                "  Coprocessor firmware: %s (version %u.%u)\n"
                "  Support status: %s\n"
                "  Coprocessor firmware update: never (stock firmware kept)\n"
                "  Minimum Brightness: %u\n"
                "  Maximum Brightness: %u\n"
                "  Coprocessor transition: %u.%u s, gamma %.2f",
                proto::model_to_string(this->model_), supported,
                this->entry_ != nullptr ? this->entry_->id : "not accepted", this->version_[0], this->version_[1],
                this->entry_ == nullptr              ? "-"
                : this->entry_->hardware_validated ? "hardware-validated"
                                                   : "software-tested only, not hardware-validated",
                this->min_brightness_, this->max_brightness_, this->transition_ds_ / 10, this->transition_ds_ % 10,
                this->gamma_);
  LOG_PIN("  NRST Pin: ", this->pin_nrst_);
  LOG_PIN("  BOOT0 Pin: ", this->pin_boot0_);
  LOG_UPDATE_INTERVAL(this);
  if (this->is_failed()) {
    ESP_LOGE(TAG, "  Setup failed: coprocessor firmware not identified or not supported; the light is not controlled.");
  }
}

}  // namespace esphome::shelly_dimmer

#endif  // USE_ESP32
