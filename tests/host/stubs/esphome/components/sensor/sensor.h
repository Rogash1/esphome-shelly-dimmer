#pragma once
#include <vector>
namespace esphome::sensor {
class Sensor {
 public:
  void publish_state(float v) { this->states.push_back(v); }
  std::vector<float> states;
};
}  // namespace esphome::sensor
#define SUB_SENSOR(name) \
 protected: \
  sensor::Sensor *name##_sensor_{nullptr}; \
 public: \
  void set_##name##_sensor(sensor::Sensor *s) { this->name##_sensor_ = s; }
#define PUBLISH_STATE(entity, ...) \
  do { \
    if ((entity) != nullptr) \
      (entity)->publish_state(__VA_ARGS__); \
  } while (0)
