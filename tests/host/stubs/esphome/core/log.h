#pragma once
#include <cinttypes>
#include "../../../sim.h"
#define ESPHOME_LOG_TAG(name, str) [[maybe_unused]] static const char *const name = str
#define ESP_LOGE(tag, ...) sim_log('E', __VA_ARGS__)
#define ESP_LOGW(tag, ...) sim_log('W', __VA_ARGS__)
#define ESP_LOGI(tag, ...) sim_log('I', __VA_ARGS__)
#define ESP_LOGCONFIG(tag, ...) sim_log('C', __VA_ARGS__)
#define ESP_LOGD(tag, ...) sim_log('D', __VA_ARGS__)
#define ESP_LOGV(tag, ...) sim_log('V', __VA_ARGS__)
#define ESP_LOGVV(tag, ...) sim_log('V', __VA_ARGS__)
#define LOG_PIN(prefix, pin) ((void) (pin))
#define LOG_UPDATE_INTERVAL(c) ((void) (c))
#define YESNO(b) ((b) ? "YES" : "NO")
#define LOG_STR(s) (s)
#define LOG_STR_ARG(s) (s)
