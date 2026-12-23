#pragma once

// Brightness mapping shared by all backends, kept free of ESPHome dependencies so it can be
// unit-tested on the host (see tests/cpp).

#include <cmath>
#include <cstdint>
#include <functional>
#include <optional>

namespace esphome::shelly_dimmer {

using BrightnessTransform = std::function<std::optional<float>(float)>;

/// Maps a relative brightness (0..1) to a device level between @p min_level and @p max_level.
/// Only 0 means off.  The optional user transform runs first; a transform that returns nothing
/// or a non-finite value leaves the brightness unchanged.  Same rounding as ESPHome's remap().
inline uint16_t map_brightness(float brightness, const BrightnessTransform &transform, uint16_t min_level,
                               uint16_t max_level) {
  if (brightness == 0.0f)
    return 0;
  if (transform) {
    const std::optional<float> t = transform(brightness);
    if (t.has_value() && std::isfinite(*t))
      brightness = *t;
  }
  if (!(brightness >= 0.0f))
    brightness = 0.0f;  // also catches NaN
  if (brightness > 1.0f)
    brightness = 1.0f;
  // Literally ESPHome's remap<uint16_t, float>(brightness, 0, 1, min, max), so existing
  // configurations get bit-identical levels.
  return static_cast<uint16_t>((brightness - 0.0f) * (max_level - min_level) / (1.0f - 0.0f) + min_level);
}

}  // namespace esphome::shelly_dimmer
