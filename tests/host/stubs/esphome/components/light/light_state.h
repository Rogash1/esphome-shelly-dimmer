#pragma once
#include <cstdint>
#include "light_output.h"
namespace esphome::light {
class LightState;
class LightCall {
 public:
  explicit LightCall(LightState *s) : s_(s) {}
  LightCall &set_state(bool on) { this->on_ = on; return *this; }
  LightCall &set_transition_length(uint32_t) { return *this; }
  void perform();
 private:
  LightState *s_;
  bool on_{false};
};
class LightState {
 public:
  bool on{false};
  float brightness{1.0f};
  void current_values_as_brightness(float *b) { *b = this->on ? this->brightness : 0.0f; }
  LightCall make_call() { return LightCall(this); }
};
inline void LightCall::perform() { this->s_->on = this->on_; }
}  // namespace esphome::light
