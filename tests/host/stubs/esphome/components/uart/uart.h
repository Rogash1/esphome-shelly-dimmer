#pragma once
#include <cstddef>
#include <cstdint>
#include "esphome/core/component.h"
#include "esphome/core/hal.h"
#include "../../../../sim.h"
namespace esphome::uart {
enum UARTParityOptions { UART_CONFIG_PARITY_NONE, UART_CONFIG_PARITY_EVEN, UART_CONFIG_PARITY_ODD };
enum class UARTFlushResult { UART_FLUSH_RESULT_SUCCESS };
class UARTComponent {
 public:
  void set_parity(UARTParityOptions) {}
  void load_settings(bool) {}
  UARTFlushResult flush() { return UARTFlushResult::UART_FLUSH_RESULT_SUCCESS; }
};
class UARTDevice {
 public:
  int available() { return static_cast<int>(sim.rx.size()); }
  bool read_byte(uint8_t *d) {
    if (sim.rx.empty())
      return false;
    *d = sim.rx.front();
    sim.rx.pop_front();
    return true;
  }
  bool peek_byte(uint8_t *d) {
    if (sim.rx.empty())
      return false;
    *d = sim.rx.front();
    return true;
  }
  bool read_array(uint8_t *d, size_t n) {
    if (sim.rx.size() < n)
      return false;
    for (size_t i = 0; i < n; i++) this->read_byte(d + i);
    return true;
  }
  void write_byte(uint8_t b) { this->write_array(&b, 1); }
  void write_array(const uint8_t *d, size_t n) {
    sim.tx.insert(sim.tx.end(), d, d + n);
    if (sim.on_write)
      sim.on_write(d, n);
  }
  UARTFlushResult flush() { return UARTFlushResult::UART_FLUSH_RESULT_SUCCESS; }
  void discard_available() { sim.rx.clear(); }
  template<size_t N = 64, typename F> bool read_available(F &&f, size_t count) {
    uint8_t b;
    while (count-- && this->read_byte(&b)) f(b);
    return true;
  }
  template<size_t N = 64, typename R, typename F>
  bool read_frames(R &reader, F &&handle, uint32_t now, uint32_t &last_rx, uint32_t gap_ms = 250) {
    if (const size_t count = this->available()) {
      last_rx = now;
      return this->read_available<N>([&reader, &handle](uint8_t c) { reader.feed(c, handle); }, count);
    }
    if (reader.length() != 0 && now - last_rx >= gap_ms)
      reader.flush(handle);
    return true;
  }
 protected:
  UARTComponent uart_component_;
  UARTComponent *parent_{&uart_component_};
};
}  // namespace esphome::uart
