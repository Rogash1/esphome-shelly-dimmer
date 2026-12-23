# Changelog

## 1.0.0-rc.1 (unreleased)
Based on ESPHome 2026.12.2 `esphome/components/shelly_dimmer`.

Added
* Stock STM32 firmware support (Shelly firmware 1.14.0, version 3.111): command
  map, 12-byte settings, 16-byte poll.
* Protocol detection with a poll only (no state-changing command before the
  firmware is identified); `protocol: auto|replacement|stock`.
* Firmware types `replacement`, `stock`, `reconstructed`; short forms
  `firmware: stock` / `firmware: reconstructed`; local images via `path`.
* Hash gate: stock/reconstructed images must match the stock SHA-256.
* `replace_stock_firmware` (default false): the stock firmware is kept.
* Flash record in the ESP8266 preferences; logs show the origin of a running
  3.111 image.
* `stock_power_calibration` (k_apparent, corr60hz, bypass) for watts; `power_raw`
  sensor; `overcurrent` and `mains_fault` binary sensors.
* `brightness_transform` (forward-ported from an earlier local modification).
* `firmware_manifest.json`, `tools/extract_stock_firmware.py`, tests, CI.

Changed (compared with upstream)
* A detected stock firmware is not overwritten by `update: true` without
  `replace_stock_firmware: true`.
* Commands that change the light are sent only after the firmware has been
  identified.
* A firmware version without URL is accepted when `update: false`.
