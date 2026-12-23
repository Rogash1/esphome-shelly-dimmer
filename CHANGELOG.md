# Changelog

## 1.2.0-rc.1
Build-time firmware acquisition and verification (pre-release; 1.0.0 stays the stable
release until further hardware validation).
* `firmware:` gains `source` (`shelly`, `local`, `github`, `url`), `channel` (`stable`/`beta`),
  `version: latest`, `repository`/`release`/`asset` and `refresh` (`never` = offline).  Type
  (stock/reconstructed/replacement) and source are separate.  Existing configurations keep
  working; `url` and `path` are inferred as sources.
* `source: shelly` downloads the official package (Gen1 SPIFFS and Gen2+ LittleFS formats)
  over verified TLS (Shelly's root CA pinned for its update hosts) and extracts the
  coprocessor image during the build; `type: stock` + `update: true` no longer needs a path.
* The extracted image's SHA-256 and size are the authoritative compatibility identifier:
  every source is verified against the manifest; unknown images are refused even if they
  report a known version; new hashes are never trusted automatically.  New ESP packages with a
  known image need no component release.
* Verified images are cached by SHA-256 (deduplicated across packages); metadata is cached
  for `refresh`; explicitly selected versions build offline.
* Nothing is downloaded or embedded with `update: false`.  `http://` URLs are refused.
* Manifest schema 3: image sizes, Shelly package sources per model, deployment status,
  GitHub defaults, additional SHDM-2 package provenance (1.14.1-rc1, 1.14.1: same image).
* `tools/extract_stock_firmware.py` is a thin wrapper of the component's acquisition code and
  supports all models.
* Tests: acquisition suite with synthetic packages and a recording fake transport (sources,
  channels, identical images in several packages, unknown images, corruption, checksums,
  variants, offline cache, missing versions); example validation; optional live tests.

## 1.1.0-rc.1
Strict coprocessor firmware validation for all models, and multi-model support
with the coprocessors' stock firmware.

Strict validation (all models, Dimmer 2 included)
* Compatibility = model + coprocessor protocol + exact coprocessor firmware
  version, from `components/shelly_dimmer/firmware_manifest.json` (schema 2,
  moved from the repository root).  `compat_generated.h` is generated from it
  (`tools/gen_compat.py`); Shelly ESP package versions are provenance only.
* An unknown, unsupported, ambiguous, malformed or undeterminable coprocessor
  firmware is a permanent setup failure (`mark_failed()`).  The log shows the
  reported coprocessor version, protocol, model and supported versions.  After the
  failure nothing is sent: no configuration, brightness, restored state,
  calibration, firmware update or polling.  There is no bypass option.
* Identification is bounded: Dimmer 1/2 use 3 resets, each with one poll and
  one version query; Gen3/Gen4 use 4 version queries.  The previous endless
  retry is gone.
* `update: true` / `replace_stock_firmware: true` never flash unknown running
  firmware; flash targets must be manifest images (manifest SHA-256 enforced);
  the firmware is identified again after an update.
* Behaviour change for the Dimmer 2:
  - Replacement firmware versions other than 51.5, 51.6 and 51.7 are refused,
    in the configuration and at runtime.
  - An STM32 that does not answer now fails setup instead of being polled
    forever.
* Protection naming:
  - Dimmer 2 poll bit 4 is now reported as `protection_fault`: the ADC peak
    limit, whose electrical cause has not been verified.
  - `overcurrent` stays accepted as a deprecated alias.
  - Gen3/Gen4 condition bit 1 is a "protection latch" with an unverified cause.
* Gen3/Gen4 no longer pulse the coprocessor's NRST at start-up, so a hardware
  protection latch is never cleared automatically.
* Host tests compile the real backend sources against ESPHome stubs and
  simulated coprocessors.  They cover every model and check that nothing is sent
  after a failure.
* STES unit tests are now written from the documented interface only, with no
  code derived from the coprocessor image.

Multi-model support  Dimmer 2
configurations are unchanged (`model` defaults to `dimmer2`, generated code
identical apart from the shared brightness helper, which is bit-identical).

Added
* `model:` `dimmer2` (default), `dimmer1`, `dimmer_gen3`, `dimmer_gen4`,
  `dimmer_gen4_us`.  `pro_dimmer_1pm` / `pro_dimmer_2pm` are refused with an
  explanation (no dimmer coprocessor; separate work package).
* Dimmer 1 (ESP8266): stock STM32 firmware 2.58 protocol (12-byte poll,
  10-byte settings), power = `k_pulse` / pulse period, `load_error` binary
  sensor.  Never flashed; other firmware versions are not driven.
* Dimmer Gen3 / Gen4 / Gen4 US (ESP32-C3 / ESP32-C6): new `ShellyStesDimmer`
  backend for the STES protocol at 57600 baud.  Firmware variant check (EU
  `[0, 20]`, US `[60, 20]`), asynchronous single-request state machine,
  power / voltage / current sensors, seven condition binary sensors,
  `coprocessor_transition`, `coprocessor_gamma`, `reset_protection()`.
  Only identification, state, measurement and set-level commands are sent.
* Per-model final validation of the ESP platform/variant and UART baud rate.
* docs/STES_PROTOCOL.md, docs/DIMMER1_PROTOCOL.md (static analysis, with
  confidence markers).
* Examples for every model; host tests for STES (against a transliteration of
  the coprocessor's frame handler), Dimmer 1 and the brightness mapping;
  config/codegen tests per model.
* Manifest: model list with support status; stock coprocessor images of the
  new models (identified by SHA-256, never downloadable or flashable).

Support status: only the Dimmer 2 (stock 3.111) is hardware-validated.  All new
models are software-tested only.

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
