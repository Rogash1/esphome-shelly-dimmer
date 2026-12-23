#pragma once
#include <string>
#include "../../../sim.h"
inline uint32_t millis() { return sim.now; }
inline void delay(uint32_t ms) { sim.now += ms; }
inline void yield() { sim.now += 1; }
#define PROGMEM
namespace esphome {
class GPIOPin {
 public:
  explicit GPIOPin(const char *name) : name_(name) {}
  void setup() { sim.gpio.push_back(std::string(name_) + ":setup"); }
  void digital_write(bool v) { sim.gpio.push_back(std::string(name_) + "=" + (v ? "1" : "0")); }
 protected:
  const char *name_;
};
}  // namespace esphome
