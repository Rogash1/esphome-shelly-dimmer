# Changelog

## 1.0.0 (2026-12-23)
Hardware validation: stock-firmware operation confirmed in Home Assistant on one
Shelly Dimmer 2 (factory STM32 firmware 3.111).  Flashing with `update: true`
remains untested on hardware.  Changes since rc.2 are documentation only.

## 1.0.0-rc.2
Based on ESPHome 2026.12.2 `esphome/components/shelly_dimmer`.

Added
* Stock STM32 firmware support (Shelly firmware 1.14.0, version 3.111): command
  map, 12-byte settings, 16-byte poll.
* Protocol detection with a poll only (no state-changing command before the
  firmware is identified); `protocol: auto|replacement|stock`.
* Firmware types `replacement`, `stock`, `reconstructed`; short forms
  `firmware: stock` / `firmware: reconstructed`; local images via `path`.
* docs/STOCK_POWER.md: estimated `k_apparent` ≈ 47 700 (50 Hz) for devices
  without calibration, derived from the open-source firmware's current scale.
* Hash gate: stock/reconstructed images must match the stock SHA-256.
* `replace_stock_firmware` (default false): the stock firmware is kept.
* Flash record in the ESP8266 preferences; logs show the origin of a running
  3.111 image.
* `stock_power_calibration` (k_apparent, corr60hz, bypass) for watts; `power_raw`
  sensor; `overcurrent` and `mains_fault` binary sensors.
* `brightness_transform` (forward-ported from an earlier local modification).
* `firmware_manifest.json`, `tools/extract_stock_firmware.py`, tests, CI.
* Stock firmware: settings and brightness are sent only after the STM32 reports
  that its start-up calibration is done (ready flag), as Shelly's firmware does.
* The flash decision uses the protocol the STM32 answered with, also when a
  forced `protocol` does not match.
* `k_apparent: 0` means "not calibrated" (no power value), for shared configs.

Changed (compared with upstream)
* A detected stock firmware is not overwritten by `update: true` without
  `replace_stock_firmware: true`.
* Commands that change the light are sent only after the firmware has been
  identified.
* A firmware version without URL is accepted when `update: false`.
