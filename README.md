# ESPHome `shelly_dimmer` with stock coprocessor firmware support

External-component version of ESPHome's
[`shelly_dimmer`](https://esphome.io/components/light/shelly_dimmer/) light
platform, based on ESPHome **2026.12.2**.  Originally for the Shelly Dimmer 2;
since 1.1.0 also for the Dimmer 1, Dimmer Gen3, Dimmer Gen4 and Dimmer Gen4 US,
always with the coprocessor's **stock firmware left unchanged**.

## Supported devices

| `model` | Device | ESP | Coprocessor firmware | Status |
|---|---|---|---|---|
| `dimmer2` (default) | Shelly Dimmer 2 (SHDM-2) | ESP8266 | stock 3.111, replacement 51.x, reconstructed 3.111 | **hardware-validated** (stock 3.111, one device) |
| `dimmer1` | Shelly Dimmer 1 (SHDM-1) | ESP8266 | stock 2.58 only, never flashed | software-tested only |
| `dimmer_gen3` | Shelly Dimmer Gen3 | ESP32-C3 | stock STES `[0, 20]` only, never flashed | software-tested only |
| `dimmer_gen4` | Shelly Dimmer Gen4 (also the Zigbee build's hardware) | ESP32-C6 | stock STES `[0, 20]` only, never flashed | software-tested only |
| `dimmer_gen4_us` | Shelly Dimmer Gen4 US | ESP32-C6 | stock STES `[60, 20]` only, never flashed | software-tested only |
| `pro_dimmer_1pm` / `pro_dimmer_2pm` | Shelly Pro Dimmer 1PM / 2PM | ESP32 | – (no dimmer coprocessor) | **not supported**: refused with an error; separate future work |

*Software-tested* means:
- The protocol was derived offline from the stock coprocessor image and
  Shelly's own ESP firmware.
- It is covered by unit tests: the STES tests run against a transliteration of
  the coprocessor's own frame handler.
- It passes config/codegen tests, and the examples compile.

It has **not** been run on a real device. Protocol details and the confidence of
each finding: [docs/STES_PROTOCOL.md](docs/STES_PROTOCOL.md),
[docs/DIMMER1_PROTOCOL.md](docs/DIMMER1_PROTOCOL.md),
[docs/STOCK_PROTOCOL.md](docs/STOCK_PROTOCOL.md) (Dimmer 2).

## Coprocessor firmware compatibility (strict, all models)

Compatibility is decided only by **model + coprocessor protocol + exact
coprocessor firmware version**, as listed in
[components/shelly_dimmer/firmware_manifest.json](components/shelly_dimmer/firmware_manifest.json).
The C++ allowlist `compat_generated.h` is generated from that file by
`tools/gen_compat.py`, and a test fails if the two disagree.  Shelly ESP firmware
package versions are recorded as provenance only.  One manifest entry covers every
package that carries the same coprocessor image.

| Model | Coprocessor protocol | Supported coprocessor firmware | Status |
|---|---|---|---|
| `dimmer2` | shelly-stock | 3.111 (stock; reconstructed image is byte-identical) | **hardware-validated** |
| `dimmer2` | shelly-replacement | 51.5, 51.6, 51.7 | software-tested (upstream ESPHome firmware, not re-validated here) |
| `dimmer1` | shelly-stock | 2.58 | software-tested only |
| `dimmer_gen3`, `dimmer_gen4` | stes | 0.20 (version reply `[0, 20]`) | software-tested only |
| `dimmer_gen4_us` | stes | 60.20 (version reply `[60, 20]`) | software-tested only |

**Setup.**
- Only the minimum, non-state-changing traffic is sent to identify the
  coprocessor: polls and version queries, bounded in time.
- If the coprocessor firmware is unknown, unsupported, ambiguous, malformed or
  not determinable, the component logs an error with the reported coprocessor
  version, protocol, model and supported versions, then calls `mark_failed()`.
- After that it sends nothing: no configuration, no brightness, no restored
  state, no calibration, no firmware update, no polling.
- The ESP itself keeps running (logs, API, OTA).
- There is no option to bypass this.

**Firmware updates (Dimmer 2 only).** Neither `update: true` nor
`replace_stock_firmware: true` bypasses the check.
- Unknown running firmware is never flashed.
- Only images listed in the manifest, with the manifest's SHA-256, can be
  configured.
- After an update the firmware is identified again before normal operation.

A supported firmware that differs from the configured one (e.g. 51.7 running,
51.6 configured, `update: false`) is kept and driven, with a warning.

**Protection** (over-temperature, protection latches, …) stays in the
coprocessor; the component only reports it and never clears a latch by itself.

## Dimmer 2

* **Keeps the STM32 coprocessor as it is.**  Works with the stock STM32 firmware
  of Shelly firmware 1.14.0 (version 3.111) and with the open-source replacement
  firmware (v51.x).  Nothing is flashed unless you ask for it, and a stock
  firmware is never replaced unless you allow it explicitly.
* **Safe protocol detection.**  The firmware is identified with a poll, the only
  command that neither firmware acts on, so detection cannot switch the light
  or change its brightness.
* **Stock vs. reconstructed.**  `firmware: stock` and `firmware: reconstructed`
  are separate types.  The logs show which one you configured and whether this
  node flashed the running image.
* **No unverified watts.**  With the stock firmware, power in W needs the
  device's calibration factor.  The raw estimate is available as a unitless
  diagnostic sensor.
* **Fault reporting.**  Protection faults and mains-frequency faults latched by the
  STM32 are logged and available as binary sensors.  Protection itself stays in
  the STM32.
* **`brightness_transform`.**  Optional user curve applied before the
  min/max mapping.
* Everything from the upstream component, unchanged: existing YAML keeps working.

Release **1.0.0**.  Stock-firmware operation was validated in Home Assistant on
one Shelly Dimmer 2 running the factory STM32 firmware (detection, switching,
dimming, fault sensors, power).  Flashing an STM32 image with `update: true` has
not been tested on hardware by this release; see
[docs/STOCK_PROTOCOL.md](docs/STOCK_PROTOCOL.md).

## Installation

```yaml
external_components:
  - source: github://Rogash1/esphome-shelly-dimmer@v1.2.0-rc.1   # all models, firmware sources (pre-release)
  # - source: github://Rogash1/esphome-shelly-dimmer@v1.1.0-rc.1 # all models, without build-time acquisition
  # - source: github://Rogash1/esphome-shelly-dimmer@v1.0.0      # stable (Dimmer 2 only, without the strict checks)
    components: [shelly_dimmer]
```

Complete device configurations: [examples/](examples/) (`stock.yaml`,
`replacement.yaml`, `reconstructed.yaml` for the Dimmer 2; `dimmer1-stock.yaml`,
`dimmer-gen3.yaml`, `dimmer-gen4.yaml`, `dimmer-gen4-us.yaml`).

## Dimmer 2 configurations

### Stock STM32 firmware (recommended for devices that still have it)

```yaml
light:
  - platform: shelly_dimmer
    name: Light
    firmware: stock              # version 3.111, never flashed
    min_brightness: 50
    max_brightness: 950
    brightness_transform: !lambda return x * x;
    power_raw:                   # unitless estimate, see docs/STOCK_POWER.md
      name: Power raw
    protection_fault:            # formerly 'overcurrent' (still accepted)
      name: Protection fault
    mains_fault:
      name: Mains fault
    # Power in W only with the device's calibration factor:
    # stock_power_calibration:
    #   k_apparent: 1000000
    # power:
    #   name: Power
```

### Reconstructed firmware

```yaml
light:
  - platform: shelly_dimmer
    name: Light
    firmware:
      type: reconstructed
      version: "3.111"
      # To install it on a device that runs the replacement firmware:
      # path: firmware/shelly-dimmer2-stm32-v1.14.0-reconstructed.bin
      # update: true
```

The reconstructed image is a local build of the source reconstruction of the
stock firmware ([Rogash1/shelly-dimmer-stm32](https://github.com/Rogash1/shelly-dimmer-stm32),
tag `v1.14.0-reconstruction.1`); no binary is distributed.  The component flashes it only if its
SHA-256 equals the stock image (`2857249f…a128d5`); any other build is refused
as not validated.  A device that already reports 3.111 is not reflashed.

To restore the stock firmware, the build can fetch it from Shelly's official servers itself
(verified TLS; the extracted image must match the manifest):

```yaml
    firmware:
      type: stock          # source: shelly is the default for stock
      update: true
    # replace_stock_firmware is not needed: this installs the stock firmware
```

### Replacement firmware (upstream behaviour)

```yaml
light:
  - platform: shelly_dimmer
    name: Light
    firmware:
      version: "51.6"
      update: true
    # replace_stock_firmware: true   # needed to overwrite a stock firmware
```

## Firmware sources (build time)

Available from 1.2.0-rc.1.
With `update: true` the build obtains the coprocessor image from one of four sources and
embeds it only if its SHA-256 and size are listed in the compatibility manifest for the
model and firmware type, wherever it came from:

| `source` | For | Example |
|---|---|---|
| `shelly` | stock firmware from Shelly's official servers (stable/beta channel) | [examples/firmware/shelly-stock.yaml](examples/firmware/shelly-stock.yaml) |
| `local` | a file you have (extracted stock image, reconstruction build, replacement image) | [examples/firmware/local-file.yaml](examples/firmware/local-file.yaml) |
| `github` | replacement firmware from GitHub releases | [examples/firmware/github-release.yaml](examples/firmware/github-release.yaml) |
| `url` | any `https://` URL (as in earlier releases) | [examples/firmware/direct-url.yaml](examples/firmware/direct-url.yaml) |

`version: latest` picks the newest supported image of the source and channel; an unknown image
is never used, even if it reports a known version.  `firmware: stock` keeps the installed
firmware without downloading anything ([examples/firmware/keep-stock.yaml](examples/firmware/keep-stock.yaml)).
Verified images are cached by SHA-256, so explicitly selected versions also build offline
(`refresh: never`).  Architecture, trust model and manifest maintenance:
[docs/FIRMWARE_ACQUISITION.md](docs/FIRMWARE_ACQUISITION.md).

Flashing stays limited to the Dimmer 2; the Dimmer 1 and Gen3/Gen4 coprocessors are never
flashed.

## Dimmer 1

```yaml
light:
  - platform: shelly_dimmer
    model: dimmer1
    name: Light
    # firmware: stock is the only option (2.58, never flashed)
    stock_power_calibration:
      k_pulse: 1925000       # Shelly's factory default; power_W = k_pulse / pulse period
    power:
      name: Power
    power_raw:
      name: Power pulse period
    load_error:
      name: Load error
```

Options: `leading_edge`, `warmup_brightness`, `min_brightness`,
`max_brightness`, `brightness_transform`, `protocol` (`auto`/`stock`),
`nrst_pin`, `boot0_pin`, as for the Dimmer 2.  The Dimmer 1 reports no voltage or current.
Firmware versions other than 2.58 are not driven.

## Dimmer Gen3 / Gen4 / Gen4 US

UART at **57600** baud (TX GPIO10, RX GPIO1 on Shelly's board).  The ESP32
variant must match the model (Gen3: ESP32-C3, Gen4/Gen4 US: ESP32-C6).

```yaml
uart:
  tx_pin: GPIO10
  rx_pin: GPIO1
  baud_rate: 57600

light:
  - platform: shelly_dimmer
    model: dimmer_gen3          # or dimmer_gen4 / dimmer_gen4_us
    id: dimmer
    output_id: dimmer_output
    name: Light
    brightness_transform: !lambda return x * x;
    coprocessor_transition: 100ms
    power:
      name: Power
    voltage:
      name: Voltage
    current:
      name: Current
    overtemperature:
      name: Overtemperature
    protection_latch:
      name: Protection latch
```

| option | default | meaning |
|---|---|---|
| `nrst_pin` / `boot0_pin` | `GPIO4` / `GPIO5` | Coprocessor reset and boot pins (BOOT0 is held low). |
| `min_brightness` / `max_brightness` | `0` / `1000` | Level range 0..1000. |
| `brightness_transform` | – | As for the Dimmer 2. |
| `coprocessor_transition` | `100ms` | Ramp the coprocessor applies to each change, 0.1 s steps, 0.1 s..200 s (the Gen4 US firmware uses at least 1.2 s). |
| `coprocessor_gamma` | `1.0` | Coprocessor gamma, 0.4..4.0. |
| `power`, `voltage`, `current` | – | Sensors (0.1 W, 1 V, 1 mA resolution). |
| `overtemperature`, `protection_latch`, `undervoltage`, `uncalibrated`, `calibrating`, `no_sync`, `no_load` | – | Binary sensors from the coprocessor's condition bits. |
| `update_interval` | `5s` | State and measurement polling. |

A latched hardware protection is cleared only on request:
`id(dimmer_output)->reset_protection();` (switches the light off first; see
[examples/dimmer-gen3.yaml](examples/dimmer-gen3.yaml)).  The component never
writes the coprocessor's configuration, never starts its calibration and never
updates its firmware.

## Options added to the upstream component (Dimmer 2)

| option | default | meaning |
|---|---|---|
| `firmware: stock` / `firmware: reconstructed` | – | Short forms for `type: stock` / `type: reconstructed`, version `3.111`. |
| `firmware: type` | from the version | `replacement`, `stock` or `reconstructed`.  A 3.x version without a type means `stock`. |
| `firmware: path` | – | Local image file (alternative to `url`). |
| `protocol` | `auto` | `auto`, `replacement` or `stock`.  A forced protocol that the STM32 does not speak blocks all commands. |
| `replace_stock_firmware` | `false` | Allow `update: true` with a replacement firmware to overwrite a detected stock firmware. |
| `stock_power_calibration` | – | `k_apparent` (required; `0` = not calibrated yet, no power value), `corr60hz`, `bypass`: Shelly's per-device power calibration, see [docs/STOCK_POWER.md](docs/STOCK_POWER.md). |
| `power_raw` | – | Sensor: raw stock power estimate, no unit. |
| `protection_fault`, `mains_fault` | – | Binary sensors: protection latched by the stock STM32 firmware.  `protection_fault` is poll bit 4 (ADC peak limit; its electrical cause, possibly over-current, is not hardware-verified).  `overcurrent` is the deprecated 1.0.0 name of the same sensor. |
| `brightness_transform` | – | Lambda `float x -> optional<float>`; an empty or non-finite result keeps `x`; clamped to 0..1, then mapped to `min_brightness`..`max_brightness`. |

### Behaviour changes compared with upstream
* An STM32 that runs the stock firmware is **not** overwritten by `update: true`
  unless `replace_stock_firmware: true` is set.  Upstream would flash it.
* Commands that change the light are sent only after the firmware has been
  identified and found in the compatibility manifest.  Otherwise setup fails
  (`mark_failed()`) and nothing is sent; upstream sent commands blindly and flashed
  unknown firmware.  Since 1.1.0 this also applies to unknown versions of the
  replacement firmware and to an STM32 that does not answer.
* Only firmware versions listed in the manifest can be configured (since 1.1.0).

## Firmware compatibility manifest
[components/shelly_dimmer/firmware_manifest.json](components/shelly_dimmer/firmware_manifest.json)
(schema 2) lists the supported models and every supported coprocessor firmware:
- family, protocol and exact version
- SHA-256 hashes, images and their redistribution status
- features and measurements
- hardware validation status
- provenance: the Shelly packages it ships in, informational only

## Tests
```bash
pip install esphome==2026.12.2 pytest
pytest tests                       # config/codegen tests, unit tests, host tests of the real backends
bash tests/compile_examples.sh     # full ESP8266 / ESP32 builds of examples/
```
Optional: `SHELLY_STOCK_IMAGE=<stm.bin>` and `SHELLY_SHDM2_PACKAGE=<SHDM-2.zip>`
enable the tests that need the real stock image (never part of this repository).

## Safety
All these dimmers switch mains voltage and have no galvanic isolation.
Flash the ESP8266 or the STM32 only on a disconnected device with a suitable
setup.  An identical firmware image says nothing about the electrical safety
of an installation.

## License
Derived from ESPHome (`esphome/components/shelly_dimmer`, tag 2026.12.2;
copyright © 2019 ESPHome).  As in ESPHome, the C++ files are licensed under
GPLv3 and the Python files and everything else under MIT; see
[LICENSE](LICENSE).  The stock Shelly firmware is **not** included or
redistributed.  `tools/extract_stock_firmware.py` extracts it from the
official package that you download from Shelly.
