#pragma once
#include <cstdint>
#include <initializer_list>
namespace esphome::light {
enum class ColorMode : uint8_t { BRIGHTNESS = 1 };
class LightTraits {
 public:
  void set_supported_color_modes(std::initializer_list<ColorMode>) {}
};
class LightState;
class LightOutput {
 public:
  virtual ~LightOutput() = default;
  virtual LightTraits get_traits() = 0;
  virtual void setup_state(LightState *) {}
  virtual void write_state(LightState *state) = 0;
};
}  // namespace esphome::light
#include "light_state.h"
