# ESPHome `shelly_dimmer` with stock STM32 firmware support

External-component version of ESPHome's
[`shelly_dimmer`](https://esphome.io/components/light/shelly_dimmer/) light
platform for the Shelly Dimmer 2, based on ESPHome **2026.12.2**.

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
* **Fault reporting.**  Over-current and mains-frequency faults latched by the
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
  - source: github://Rogash1/esphome-shelly-dimmer@v1.0.0
    components: [shelly_dimmer]
```

Complete device configurations: [examples/](examples/).

## Configurations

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
    overcurrent:
      name: Over-current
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
stock firmware ([Rogash1/shelly-dimmer-stm32](https://github.com/Rogash1/shelly-dimmer-stm32)).
Neither the image nor the reconstructed sources are published: no
redistribution licence from Shelly / Allterco Robotics is known.  The component flashes it only if its
SHA-256 equals the stock image (`2857249f…a128d5`); any other build is refused
as not validated.  A device that already reports 3.111 is not reflashed.

To restore the stock firmware without the reconstruction, extract the image
from Shelly's official firmware package:

```bash
python3 tools/extract_stock_firmware.py --download -o firmware/stm32_stock_3.111.bin
```

```yaml
    firmware:
      type: stock
      version: "3.111"
      path: firmware/stm32_stock_3.111.bin
      update: true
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

## Options added to the upstream component

| option | default | meaning |
|---|---|---|
| `firmware: stock` / `firmware: reconstructed` | – | Short forms for `type: stock` / `type: reconstructed`, version `3.111`. |
| `firmware: type` | from the version | `replacement`, `stock` or `reconstructed`.  A 3.x version without a type means `stock`. |
| `firmware: path` | – | Local image file (alternative to `url`). |
| `protocol` | `auto` | `auto`, `replacement` or `stock`.  A forced protocol that the STM32 does not speak blocks all commands. |
| `replace_stock_firmware` | `false` | Allow `update: true` with a replacement firmware to overwrite a detected stock firmware. |
| `stock_power_calibration` | – | `k_apparent` (required; `0` = not calibrated yet, no power value), `corr60hz`, `bypass`: Shelly's per-device power calibration, see [docs/STOCK_POWER.md](docs/STOCK_POWER.md). |
| `power_raw` | – | Sensor: raw stock power estimate, no unit. |
| `overcurrent`, `mains_fault` | – | Binary sensors: protection latched by the stock STM32 firmware. |
| `brightness_transform` | – | Lambda `float x -> optional<float>`; an empty or non-finite result keeps `x`; clamped to 0..1, then mapped to `min_brightness`..`max_brightness`. |

### Behaviour changes compared with upstream
* An STM32 that runs the stock firmware is **not** overwritten by `update: true`
  unless `replace_stock_firmware: true` is set.  Upstream would flash it.
* Commands that change the light are sent only after the firmware has been
  identified.  If the STM32 never answers, the light is not controlled.
  Upstream sent commands blindly.
* `firmware` versions without a URL are accepted when `update: false`.

## Firmware compatibility manifest
[firmware_manifest.json](firmware_manifest.json) lists every firmware the
component knows: type, version, protocol, SHA-256, source, whether it may be
redistributed, and which sensors work.

## Tests
```bash
pip install esphome==2026.12.2 pytest
pytest tests                       # config validation, code generation, protocol unit tests
bash tests/compile_examples.sh     # full ESP8266 builds of examples/
```
Optional: `SHELLY_STOCK_IMAGE=<stm.bin>` and `SHELLY_SHDM2_PACKAGE=<SHDM-2.zip>`
enable the tests that need the real stock image (never part of this repository).

## Safety
The Shelly Dimmer 2 switches mains voltage and has no galvanic isolation.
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
