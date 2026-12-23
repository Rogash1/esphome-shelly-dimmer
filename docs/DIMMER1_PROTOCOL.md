# Dimmer 1 (SHDM-1): stock coprocessor protocol

Sources, both static analysis (no device, no capture):

* **STM** = `stm.bin` from SHDM-1 v1.14.0 (`b0cb3aae…9c42`, 24,308 bytes,
  STM32F0 class, 4 KiB RAM), decompiled with Ghidra (Cortex-M).
* **ESP** = Shelly's ESP8266 application `dimmer.bin` from the same package
  (Mongoose OS), converted to ELF and decompiled
  with Ghidra (Xtensa). Sources: `devices/dimmer/src/dimmer_proto.c` and
  `shelly-common/stmuart/stmuart.c`.

Markers: [both] / [STM] / [ESP] / [inferred], as in STES_PROTOCOL.md.

## Relation to the Dimmer 2 stock protocol

Same frame and same command numbers as the Dimmer 2 stock firmware (3.111). The
Dimmer 1 differs in three places:

| | Dimmer 1 (2.58) | Dimmer 2 (3.111) |
|---|---|---|
| poll (0x10) reply | **12 bytes** | 16 bytes |
| settings (0x20) | **10 bytes** (5 fields, no zero-cross threshold) | 12 bytes |
| power value | **pulse period** of a metering pulse output, W = K / period | raw value, W = raw × k / 10⁶ |

Sending the Dimmer 2 settings frame to a Dimmer 1 would shift the warmup
fields. The ESPHome backend therefore builds a separate frame.

## Frame [both]

```
0x01 id cmd len payload[len] sum16_be(id..payload) 0x04
```

Each reply echoes `id` and `cmd`. The ESP checks the checksum ("Incorrect
checksum %04x != %04x").

## Commands

| cmd | Request payload | Reply payload | |
|---|---|---|---|
| 0x01 | – | `3a 02`: minor 58, major 2 → **2.58** | [STM]; [ESP] compares with the version of its bundled `stm.bin` and reflashes on mismatch |
| 0x02 | `int16 level` (0…1000, LE) | `01` | [STM] switch; acked before it is applied; applied only when no warmup is running |
| 0x03 | `int16 level, uint32 time` | `01` | [STM] fade; time ≤ 100 means immediate |
| 0x04 | `int16 dir, uint16 limit, uint16 step` | `int16 dir, int16 level` | [STM] relative dimming (dir 1 up / 2 down) |
| 0x05 | `int16 level` | `01` | [STM] switch without the calibration curve |
| 0x10 | – | 12-byte poll (below) | [both] |
| 0x20 | `int16 level, uint16 mode, uint16 ramp, uint16 warmup_level, uint16 warmup_ms` | `01` only if the level was applied | [STM] settings; mode 1 = leading edge, 2 = trailing edge *(by analogy with Dimmer 2)*; ramp is accepted only in 1…100 |
| 0x21 | `uint16 warmup_level, uint16 warmup_ms` | `01` | [STM] warmup only |
| 0x30 / 0x31 | 200-byte calibration table | `01` | [STM] calibration upload (0x31 = store) |

All multi-byte payload fields are little-endian. [STM]

### Poll reply (12 bytes)

| Offset | Type | ESP name | Meaning | |
|---|---|---|---|---|
| 0 | uint16 | `error` | 1 after an imbalance between the two half-wave periods was seen in 5 consecutive checks (each check runs 4 s after a level change); else 0 | name [ESP], logic [STM], "wrong load / mains asymmetry" [inferred] |
| 2 | int16 | – | current level 0…1000 | [both] |
| 4 | uint32 | `pulses` | period between two pulses of the metering IC (timer capture). Reset to 0 when no pulse arrives for 3 s | [both] |
| 8 | uint32 | `debug` | never written by the firmware (0) | [both] |

### Power and overpower (ESP firmware behaviour)

- `power_W = K / pulses` for pulses > 1, otherwise 0. [ESP]
  - Default K = **1,925,000** (`0x1d5f88`).
  - A configuration value replaces K when one is set (`k_apparent` per device).
- Overpower: Shelly's ESP flags it when power > **230.0 W** or `error ≠ 0`,
  and then switches off. [ESP]
- Brightness in % = round(level / 10). [ESP]

The ESPHome backend uses the same formula. K is configurable (default 1,925,000,
marked as Shelly's default, not calibrated per device).

## Not implemented / open
- Calibration upload (0x30/0x31) is not used by the backend. The stored table
  stays untouched.
- Which IC produces the metering pulses is not known from the firmware. The
  formula above does not depend on it.
- Hardware validation: none.

## How the ESPHome backend uses it (`model: dimmer1`)

Component behaviour; software-tested, not hardware-validated.

- **Identification.** Bounded: up to 3 STM32 resets, each followed by one poll (0x10) and one
  version query (0x01), with 3 retries of 200 ms per command.
  1. The poll must have 12 bytes.
  2. The version must be in the compatibility allowlist (`2.58`).
- **Failure.** Anything else is a permanent setup failure (`mark_failed()`, error log with the
  reported coprocessor version, protocol, model and supported versions): an unknown version,
  a Dimmer 2 firmware, a missing or malformed reply. After that nothing is sent.
- **No flashing.** The STM32 is never flashed. Only `firmware: stock` (2.58) is accepted.
- **Start-up.** After acceptance, the 10-byte settings frame (0x20) is sent once, followed by
  the brightness (0x02).
- **Sensors.**
  - `power` = `k_pulse` / pulse period.
  - `power_raw` = the pulse period.
  - `load_error` = poll field `error ≠ 0`.
- **No automatic switch-off.** Unlike Shelly's ESP firmware, the component does not switch
  off at 230 W or on `load_error`.
