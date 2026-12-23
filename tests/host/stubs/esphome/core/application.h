#pragma once
#include "hal.h"
namespace esphome {
struct Application {
  void feed_wdt() {}
};
inline Application App;
}  // namespace esphome
