# Stock firmware support: protocol, limitations, safety

## Firmware types

| `firmware` | version | protocol | flashed by the component |
|---|---|---|---|
| `"51.5"`, `"51.6"` (default), `"51.7"` | 51.x | replacement | with `update: true`; a detected stock firmware only with `replace_stock_firmware: true` |
| `stock` | 3.111 | stock | never by default; `update: true` needs `path`/`url` to an image with the stock SHA-256 |
| `reconstructed` | 3.111 | stock | as `stock`; the image must be byte-identical to the stock image, other builds are refused |

**Stock vs. reconstructed.**  The reconstructed image is byte-identical to the
stock image, so the device cannot tell them apart: both answer 3.111 and
behave the same.  The difference is the configuration (which image you expect
or install) and its provenance.  To keep that visible, the component:
* logs the configured type (`configured: stock 3.111` / `configured: reconstructed 3.111`);
* stores a record in the ESP8266 preferences when it flashes an image itself, and
  logs the origin of a running 3.111 image:
  * `reconstructed image, flashed by this node`
  * `stock image, flashed by this node`
  * `not flashed by this node (factory stock firmware, or an identical image)`

## Protocol detection
Both firmwares share the frame format, but command numbers mean different things.
For example, 0x01 is "version" to the stock firmware and "switch" to the
replacement firmware.  The component therefore:

1. resets the STM32 and sends only a **poll (0x10)**.  Neither firmware changes any
   state on a poll.  The reply length identifies the firmware (stock 16 bytes,
   replacement 17 bytes);
2. asks for the version with the command of the identified protocol;
3. with the stock firmware: keeps polling (up to 4 s) until the STM32 reports
   that its start-up calibration is done (poll flag bit 15).  The stock firmware
   calibrates the current-sensor offset, mains voltage and zero-cross input for
   up to ~3 s after reset.  Shelly's own firmware also waits for this flag.  If
   the flag does not come within 4 s, the component retries on every update
   interval;
4. sends settings and brightness only after that.

If nothing answers, or the reply is not recognised, **no command that changes
the light is sent**.  The component retries with polls on every update interval.
`protocol: stock` / `protocol: replacement` makes a mismatch an error: the light is
then not controlled at all.  The forced protocol is never used against a
firmware that answered differently.  For the flash decision, the component uses
the protocol the STM32 actually answered with, so a stock firmware is never
mistaken for an empty STM32.

## Commands used in stock mode
| purpose | cmd | payload |
|---|---|---|
| identify | 0x10 poll | none |
| version | 0x01 | none → `{0x6f, 0x03}` = 3.111 |
| settings | 0x20 | level 0, mode (1 leading / 2 trailing), ramp step, zero-cross threshold ×10 = 100, warmup level, warmup ms |
| brightness | 0x02 | int16 level 0..1000 |
| state | 0x10 poll | 16 bytes: protection, level, (mV), raw power, flags, reserved |

The settings frame carries level 0 because the stock firmware acknowledges it
only when it applies the level directly.  The brightness follows with 0x02.

Not used: fade (0x03), relative dimming (0x04), raw switch without the calibration
curve (0x05), warmup-only (0x21), calibration table upload (0x30/0x31/0x35) and
measurement input selection (0x40).  The calibration table stored by the
STM32 (if any) stays untouched.

## Limitations
* **Voltage, current:** not reported by the stock firmware; the sensors stay
  unavailable.
* **Power:** published only with `stock_power_calibration` (see
  [STOCK_POWER.md](STOCK_POWER.md)).  `power_raw` has no unit.
* **Level ceiling:** the stock firmware caps the level at 980/1000 internally.
* **Fade:** ESPHome transitions are sent as brightness steps, as with the
  replacement firmware; the STM32's own fade command is not used.
* **Warmup:** applied by the STM32 when switching on from off to a level ≤ 10 %;
  while it runs, further brightness commands are ignored by the STM32.
* **Calibration:** Shelly's dimmer calibration (curve upload) is not implemented.
* **Validation:** on 2026-12-23 the stock protocol support was validated in
  Home Assistant on one device with the factory STM32 firmware: detection by
  poll, configuration after the ready flag, switching and dimming, protection
  sensors, `power_raw` and `power` (with `k_apparent`).  Not covered: flashing
  an image with `update: true`, 60 Hz mains.

## Flash size and OTA (ESP8266, 1 MB)
With `update: true` the build embeds the 38.5 KB STM32 image.  On a 1 MB
module an OTA needs the new firmware to fit into the space next to the running
one, so a second equally large OTA may be refused (the device keeps its old
firmware; nothing breaks).  Once a device reports 3.111, set `update: false`:
the image is then no longer embedded.

## Electrical protection
Protection stays in the STM32 firmware, unchanged:
* **Protection fault** (poll protection bit 4): the STM32 latches it and switches
  the output off.  The firmware sets it when the ADC peak stays near full scale
  for more than 9 captures.  This is commonly read as over-current, but the
  electrical meaning has not been verified on hardware, so the component reports
  it as a generic protection fault.
* **Mains frequency fault** (bit 0): the STM32 supervises the zero-cross signal
  and latches the fault.

The component only reports them: warnings in the log and the optional
`protection_fault` (formerly `overcurrent`, still accepted) / `mains_fault`
binary sensors.  It never clears a latch by itself: after a fault it sends only
polls until the user changes the light.  (At ESP start-up the STM32 is reset, as
by Shelly's own firmware and by upstream ESPHome; this RAM-held latch does not
survive a reset.)
As in the stock firmware, the next brightness command from the user (Home
Assistant, automation) clears the latch.  Turn the light off **without transition**
in fault handlers (`transition_length: 0s`): every intermediate step of a
transition is a brightness command that clears the latch and powers the load
again at a lower level.  The component sends brightness
commands only at start-up (after a reset, when the latch is clear) and on
user request.

A brightness or settings command never overrides the STM32's limits (level cap,
minimum conduction window, zero-cross supervision).
