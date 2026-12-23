// Test double for the STM32 ROM bootloader client (stm32flash.cpp).  It records that the flash
// path was entered and always fails, so no test ever "flashes" anything.
#include "esphome/core/defines.h"
#include "stm32flash.h"
#include "sim.h"

namespace esphome::shelly_dimmer {
stm32_unique_ptr stm32_init(uart::UARTDevice *, uint8_t, char) {
  sim_log('T', "stm32_init called (bootloader flash path entered)");
  return stm32_unique_ptr(nullptr, [](stm32_t *) {});
}
stm32_err_t stm32_erase_memory(const stm32_unique_ptr &, uint32_t, uint32_t) { return STM32_ERR_UNKNOWN; }
stm32_err_t stm32_write_memory(const stm32_unique_ptr &, uint32_t, const uint8_t *, unsigned int) {
  return STM32_ERR_UNKNOWN;
}
}  // namespace esphome::shelly_dimmer
