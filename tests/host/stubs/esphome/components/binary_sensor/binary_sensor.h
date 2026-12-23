#pragma once
#include <vector>
namespace esphome::binary_sensor {
class BinarySensor {
 public:
  void publish_state(bool v) { this->states.push_back(v); }
  std::vector<bool> states;
};
}  // namespace esphome::binary_sensor
#define SUB_BINARY_SENSOR(name) \
 protected: \
  binary_sensor::BinarySensor *name##_binary_sensor_{nullptr}; \
 public: \
  void set_##name##_binary_sensor(binary_sensor::BinarySensor *s) { this->name##_binary_sensor_ = s; }
