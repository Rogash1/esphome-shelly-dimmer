#pragma once
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <functional>
#include <numeric>
#include "hal.h"
namespace esphome {
inline uint32_t fnv1_hash(const char *s) {
  uint32_t h = 2166136261u;
  for (; *s; s++) h = (h * 16777619u) ^ static_cast<uint8_t>(*s);
  return h;
}
inline char *format_hex_to(char *buf, size_t len, const uint8_t *d, size_t n) {
  size_t pos = 0;
  buf[0] = 0;
  for (size_t i = 0; d != nullptr && i < n && pos + 3 <= len; i++, pos += 2) std::snprintf(buf + pos, 3, "%02x", d[i]);
  return buf;
}
inline uint8_t *put_be16(uint8_t *p, uint16_t v) { p[0] = v >> 8; p[1] = v & 0xff; return p + 2; }
inline uint8_t *put_le32(uint8_t *p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = (v >> (8 * i)) & 0xff; return p + 4; }
constexpr uint16_t sum16_bytes(const uint8_t *d, size_t n, uint16_t sum = 0) { return std::accumulate(d, d + n, sum); }
constexpr uint8_t xor_bytes(const uint8_t *d, size_t n, uint8_t init = 0) { return std::accumulate(d, d + n, init, std::bit_xor<>()); }
constexpr uint16_t encode_uint16(uint8_t msb, uint8_t lsb) { return (uint16_t(msb) << 8) | lsb; }
constexpr uint32_t encode_uint32(uint8_t b3, uint8_t b2, uint8_t b1, uint8_t b0) {
  return (uint32_t(b3) << 24) | (uint32_t(b2) << 16) | (uint32_t(b1) << 8) | b0;
}
template<typename T> T clamp(T v, T lo, T hi) { return v < lo ? lo : (hi < v ? hi : v); }
}  // namespace esphome
