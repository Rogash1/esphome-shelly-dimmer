#pragma once
#include <cstdint>
#include "hal.h"
#include "log.h"
namespace esphome {
namespace setup_priority {
constexpr float LATE = -100.0f;
}
class Component {
 public:
  virtual ~Component() = default;
  virtual void setup() {}
  virtual void loop() {}
  virtual void dump_config() {}
  virtual float get_setup_priority() const { return 0.0f; }
  void mark_failed() {
    this->failed_ = true;
    sim_log('E', "component marked FAILED");
  }
  bool is_failed() const { return this->failed_; }
 protected:
  bool failed_{false};
};
class PollingComponent : public Component {
 public:
  virtual void update() = 0;
  void stop_poller() { this->poller_stopped_ = true; }
  bool poller_stopped() const { return this->poller_stopped_; }
  uint32_t get_update_interval() const { return 10000; }
 protected:
  bool poller_stopped_{false};
};
}  // namespace esphome
