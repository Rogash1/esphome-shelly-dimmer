# ESPHome `shelly_dimmer` with stock STM32 firmware support

External-component version of ESPHome's
[`shelly_dimmer`](https://esphome.io/components/light/shelly_dimmer/) light
platform for the Shelly Dimmer 2, based on ESPHome **2026.12.2**.  Additions:

* **Stock STM32 firmware.**  Talks to the STM32 firmware that ships with Shelly
  firmware 1.14.0 (version `3.111`), so the coprocessor no longer has to be
  reflashed with the replacement firmware.
* **Protocol detection.**  `protocol: auto` (the default) finds out at start-up
  which firmware the STM32 runs.
* **`brightness_transform`.**  An optional user curve applied to the relative
  brightness before the min/max mapping.
* **Reconstructed stock firmware as a flash target.**  `firmware: {version: "3.111",
  update: true}` flashes the source reconstruction of the stock firmware from
  [shelly-dimmer-stm32](https://github.com/Rogash1/shelly-dimmer-stm32).  Devices
  that already run the stock firmware report the same version and are **not**
  reflashed.

## Use

```yaml
external_components:
  - source: github://Rogash1/esphome-shelly-dimmer@main
    components: [shelly_dimmer]
```

### Keep the stock STM32 firmware (no flashing)

```yaml
light:
  - platform: shelly_dimmer
    name: Dimmer
    firmware: stock          # = version 3.111, update: false
    leading_edge: false
    min_brightness: 50
    max_brightness: 950
    power:
      name: Power            # raw estimate x stock_power_scale, see below
```

### Replacement firmware (unchanged behaviour)

```yaml
light:
  - platform: shelly_dimmer
    name: Dimmer
    firmware:
      version: "51.6"
      update: true
```

### Flash the reconstructed stock firmware

```yaml
light:
  - platform: shelly_dimmer
    name: Dimmer
    firmware:
      version: "3.111"
      update: true           # flashes only if the STM32 does not report 3.111
```

## Options added to the upstream component

| option | default | meaning |
|---|---|---|
| `firmware: stock` | – | Alias for `version: "3.111"`.  With `update: false` (the default) no image is downloaded or flashed. |
| `protocol` | `auto` | `auto`, `replacement` or `stock`.  `auto` sends the replacement version request (0x11) first, which the stock firmware ignores, and the stock version request (0x01) only if 0x11 got no reply.  A forced protocol skips the other probe.  If nothing answers, the protocol of the configured firmware version is used. |
| `stock_power_scale` | `1.0` | Multiplier for the raw power estimate of the stock firmware.  **Its unit is not known yet:** calibrate it against a reference meter before you trust the value. |
| `brightness_transform` | – | Lambda `float x -> optional<float>`, `x` in 0..1 (0 itself is never passed).  An empty or non-finite result keeps `x`.  The result is clamped to 0..1, then mapped to `min_brightness`..`max_brightness`. |

Any upstream configuration stays valid.  A firmware version without a URL is
now accepted when `update: false`, because nothing is downloaded in that case.

## Stock protocol support

Command map of the stock firmware (see `docs/PROTOCOL.md` in shelly-dimmer-stm32):

| function | replacement | stock |
|---|---|---|
| version | 0x11 | 0x01 (`3.111`) |
| set brightness | 0x01 | 0x02 |
| poll | 0x10 (17 bytes) | 0x10 (16 bytes) |
| settings | 0x20 (10 bytes) | 0x20 (12 bytes) |

In stock mode the component:
* sends the settings (leading/trailing edge, warmup level and time,
  zero-cross threshold 10 samples) with level 0, then the brightness with 0x02.
  The stock firmware acknowledges a settings frame only when it applies the level
  directly.
* reads the level, the raw power estimate, the protection flags and the status
  flags from the poll.  Over-current and mains-frequency faults are logged as
  warnings.  The firmware itself switches the output off on these faults; the
  component does not override that.
* publishes no voltage or current, because the stock firmware does not report them.

The stock-protocol support is derived from the source reconstruction and has
**not yet been tested on a device**.

## Safety

The Shelly Dimmer 2 switches mains voltage.  Flash the STM32 only on a
disconnected device, on an isolated bench supply, or with a tested setup.  A
byte-identical firmware image says nothing about the electrical safety of
the installation.

## License

Derived from ESPHome (`esphome/components/shelly_dimmer`, tag 2026.12.2).  The
C++ files are licensed under GPLv3 and the Python files under MIT, as in
ESPHome; see [LICENSE](LICENSE).
