// Simulated environment for the host tests of the real backend sources (tests/host/README.md).
// A fake clock, a fake UART that records every transmitted byte, GPIO events and the log.
#pragma once

#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <functional>
#include <string>
#include <vector>

struct Sim {
  uint32_t now{0};
  std::vector<uint8_t> tx;  // every byte the component transmitted
  std::deque<uint8_t> rx;   // bytes waiting for the component
  // Called with each write_array(); a simulated coprocessor appends replies to rx.
  std::function<void(const uint8_t *, size_t)> on_write;
  std::vector<std::string> gpio;  // "NAME=0/1" events
  std::vector<std::string> log;   // formatted log lines, prefixed with the level letter
  void reset() { *this = Sim(); }
};
inline Sim sim;

inline void sim_log(char level, const char *fmt, ...) {
  char buf[1024];
  va_list ap;
  va_start(ap, fmt);
  std::vsnprintf(buf, sizeof(buf), fmt, ap);
  va_end(ap);
  sim.log.push_back(std::string(1, level) + " " + buf);
}
