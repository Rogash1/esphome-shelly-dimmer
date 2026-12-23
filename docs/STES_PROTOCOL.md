# Dimmer Gen3 / Gen4 / Gen4 US: STES coprocessor protocol

Sources, both static analysis (no device, no capture):

* **STM** = coprocessor image `lpsu.bin`, decompiled with Ghidra 12.1.4
  (Cortex-M language) and checked against the Thumb disassembly.
  * STES-EU `2ed20aab…6dff`: Gen3 2.2.2 + 2.3.0-beta1, Gen4 / Gen4ZB.
  * STES-US `7ec12520…a9`: Gen4US / Gen4USZB.
* **ESP** = Shelly's ESP32-C3 application DimmerG3 2.3.0-beta1 (driver files
  `shelly_stes.cpp`, `shelly_stes_dimmer.cpp`, `shelly_stes_pm.cpp`,
  `shelly_stm32bl*.cpp`), decompiled with Ghidra (RISC-V) and llvm-objdump.
  Stable 2.2.2 has identical driver strings and the identical `lpsu.bin`.

Confidence markers:
- **[both]** confirmed independently by the STM side and the ESP side
- **[STM]** / **[ESP]** confirmed by one side's code
- **[inferred]** an interpretation that is not proven by code

## Physical link

| Item | Value | |
|---|---|---|
| ESP ↔ STM | UART, **57,600 baud, 8N1** | [both]: STM USART2 `0xe100`; ESP `uart(1, rx 1, tx 10, 0xe100)` |
| Gen3 ESP pins | UART1 RX = GPIO1, TX = GPIO10, STM BOOT0 = GPIO5, STM NRST = GPIO4 | [ESP], log line "STM pin configuration: Uart 1, rx 1, tx 10, boot 5, reset 4" |
| Gen3 other pins | SW1 = GPIO6, SW2 = GPIO3, NTC (ADC) = GPIO0, GPIO7 = button *(?)* | [ESP] board init. SKU `S4DM-0A201WW` switches inputs to GPIO12/11 |
| STM debug port | USART1 115,200 8N1: log output only, RX ignored | [STM] |
| Firmware update | STM32 ROM bootloader (BOOT0/NRST) from LittleFS `lpsu.bin` | [ESP] `shelly_stm32bl*` |
| Reply timeout | ESP waits 400 ms, retries up to 5 times | [ESP] |

## Frame

```
AA 55 LEN CMD DATA[LEN-1] CS            request
AA 55 LEN CMD|0x80 STATUS DATA… CS      reply (LEN counts CMD + STATUS + DATA)
CS = (-(LEN + CMD + ΣDATA)) & 0xFF      i.e. LEN + CMD + DATA + CS ≡ 0 (mod 256)
```

- [both] Checksum rule, reply marker 0x80, header `AA 55`.
- [STM] `LEN` valid range 1…14; command bytes > 0x7F are ignored. A bad checksum
  gets no reply (the STM logs `CRC:%02X`). The STM's RX buffer is 36 bytes.
- [ESP] Requests carry at most 13 data bytes; replies are accepted up to
  LEN 0xA9.

### STATUS

| Value | Meaning | |
|---|---|---|
| 0x00 | OK | [both] |
| 0x10 | unknown command | [STM] |
| 0x11 | parameter not supported on this device (channel ≠ 0, port, relay) | [STM] |
| 0x12 | set level refused: overtemperature or hardware latch active (0x61), or calibration running | [STM]. The ESP still accepts the status block that follows |

## Commands

Only channel 0 exists on Gen3/Gen4 (single channel).

| CMD | Request DATA | Reply DATA (after STATUS) | |
|---|---|---|---|
| 0x30 | `hw_rev` (the ESP sends 0) | `v0 v1`: EU `00 14`, US `3c 14` | [both]. The Gen3 ESP requires exactly `[0, 20]` |
| 0x40 / 0x41 | port… | always STATUS 0x11 | [STM] |
| 0x50 / 0x51 / 0x52 | relay | always STATUS 0x11 | [STM] |
| 0x60 | `ch` | status block | [both] read state |
| 0x61 | `ch lvl_hi lvl_lo td_hi td_lo gamma` | status block | [both] set level |
| 0x62 | same as 0x61 | status block | [both] like 0x61, but first resets the hardware latch (PC15 pulse, 25 ms blanking) and the sync-lost/undervoltage flags; the ESP sends it instead of 0x61 when a reset is requested |
| 0x63 | – | `cfg_hi cfg_lo` | [both] read the config halfword |
| 0x64 | `cfg_hi cfg_lo` | `cfg_hi cfg_lo` | [both] write the config halfword (persisted in STM flash) |
| 0x65 | `ch` | `P_hi P_lo U_hi U_lo I_hi I_lo` | [both] measurements |
| 0x66 | `ch mode` | `ch` | [both] calibration: `mode` 0 = clear, 1/2 = start (> 2 treated as 1) |

### 0x61 / 0x62 set level
- `lvl`: 0…1000, big-endian. Values above 1000 are clamped to 1000. 0 = off. [STM]
- `td`: transition time in **0.1 s** units, big-endian.
  - The ESP sends `transition_duration × 10`. [ESP]
  - The STM clamps it to 1…2000 (EU) or 12…2000 (US). [STM]
- `gamma`: gamma × 50, one byte.
  - The ESP sends `gamma × 50.0`. [ESP]
  - The STM divides by 50 and clamps to 0.4…4.0. [STM]
- Refused (STATUS 0x12, level unchanged) while calibration is running. [STM]
- Refused (STATUS 0x12) while overtemperature or the hardware latch is active. [STM]

### Status block (8 bytes)

| Byte | Content | |
|---|---|---|
| 0 | STATUS | [both] |
| 1 | ch | [both] |
| 2 | **DimmerStatus**: bit0 = output on (level > 0); bit1 = 0 (reserved) | [both] name [ESP], meaning [STM] |
| 3 | **DimmerCondition** (bits below) | [both] |
| 4–5 | requested level, big-endian | [both] |
| 6–7 | actual level (ramp position, rounded), big-endian | [both] |

DimmerCondition bits:

| Bit | Meaning | STM source | ESP reaction | |
|---|---|---|---|---|
| 0 | overtemperature: output off above 103 °C, released below 97 °C | NTC temperature, hysteresis | – | [STM] |
| 1 | hardware protection latch: input PC14 low; output off until reset by 0x62 | hardware comparator latch; cause not verified (over-current is one possible reading) | raises error code 13 | latch [STM], reaction [ESP]; the cause is **unverified** |
| 2 | undervoltage | flag `0x20000d3c` of the level/phase module. It is cleared by 0x61/0x62; the code that sets it was not traced | logs "STES undervoltage detected" | name [ESP], flag [STM] |
| 3 | **uncalibrated** | set by "clear calibration" | logs "STES set/clear uncalibrated flag" | [both] |
| 4 | calibration running | 0x66 start | – | [STM] |
| 5 | no sync: zero-cross lost, or calibration ended "no sync" | sync supervisor / calibration | reason "calib no_sync" | [both] |
| 6 | no load: calibration found "not enough level" | calibration | reason "calib no_load" | [both] |

If bit 3 is set, the ESP reports the calibration reason: bit 6 → no load,
otherwise bit 5 → no sync, otherwise "no calibration". [ESP]

### 0x65 measurements

| Field | Unit | |
|---|---|---|
| P | **deciwatts** (0.1 W) | [ESP] log "Parse PM: %ddW, %dV %dmA". [STM] P = mean(current-type samples) × U / 235 (US: / 160) |
| U | **volts** | [ESP]. [STM] ADC × 3.0 × 223 / 4095 × √2; the STM reports a "220 V grid" when U > 170 |
| I | **milliamps** | [ESP]. [STM] mean × 235 / 100 (US: × 279 / 100) |

- All three fields are big-endian. [both]
- P and I are 0 until the zero-offset calibration of the current input is
  valid (STM flag `0x20000778`). [STM]
- For `ch ≠ 0` the STM returns STATUS 0x11 and all values 0xFFFF. [STM]
- The ESP republishes U only when it changes by more than 2 V or after 1 s. [ESP]

## EU vs US firmware

The protocol handler is identical (normalised decompile diff). Only these differ:

| Item | EU (`2ed20aab`) | US (`7ec12520`) |
|---|---|---|
| 0x30 version reply | `00 14` | `3c 14` (60, 20) |
| minimum `td` | 1 (0.1 s) | 12 (1.2 s) |
| power scaling divisor | 235 | 160 |
| current scaling factor | 235 | 279 |
| threshold constant | 0x1ea | 0x31c |
| default config word | `0x00030007` | `0x00030001` |
| calibration flow | default flags | different start-up state |

Consequence for clients:
- The version reply tells EU and US firmware apart.
- A Gen4 US device must not be driven by a client that expects `[0, 20]`, and
  the other way round. The ESPHome backend checks this.

## Start-up sequence used by Shelly's ESP (Gen3)

1. Reset the STM (NRST), wait.
2. Send 0x30 (hw_rev 0) and check `[0, 20]`. A mismatch is reported as
   "version different", and the ESP then tries the firmware update path.
3. On success: "STES protocol OK! Dimmer init". The ESP then polls 0x60 and 0x65
   per channel and pushes the config halfword with 0x64 when it changes.
4. Brightness changes: 0x61 (0x62 when a reset is requested).

## Still open
- Exact meaning of DimmerCondition bit 1. The latch is certain; an over-current cause is
  an inference. The ESP's error code 13 name has not been resolved.
- Field layout of the config halfword (0x63/0x64). The ESPHome backend never
  writes it.
- The second set of optional version fields (bytes 3…10). The ESP parses them
  when present, but this STM firmware sends only 2 bytes.
- Gen3 GPIO7/GPIO19 roles (button / LED): not needed by the backend.
- Hardware validation: none. Everything above is static analysis.

## How the ESPHome backend uses it (`ShellyStesDimmer`)

What the component does (component behaviour; software-tested, not hardware-validated):

- **Setup and identification.** Identification is bounded and happens inside `setup()`.
  1. BOOT0 is driven low. NRST is only released, never pulsed: a reset is not needed, and it
     is unknown whether it would clear the hardware protection latch.
  2. After 300 ms the component sends 0x30 (`hw_rev` 0), at most 4 times with 400 ms
     timeouts.
- **Strict validation.** The reply must be well-formed: status OK and exactly two version
  bytes. The version must be in the compatibility allowlist for the configured model, which
  is generated from `firmware_manifest.json`:
  - Gen3/Gen4: `0.20`
  - Gen4 US: `60.20`
- **Failure.** Any other outcome is a permanent setup failure (`mark_failed()`): an unknown,
  newer or older version, the other region's firmware, a malformed or ambiguous reply, or no
  reply. The log shows the reported coprocessor version, the protocol, the model and the
  supported versions. After that nothing is sent: no state, measurement or level commands, no
  restored light state and no protection reset. There is no bypass option.
- **Commands.** After acceptance only 0x60, 0x61, 0x62 and 0x65 are sent
  (`stes::is_allowed_command`).
  - 0x64 (flash config write) and 0x66 (calibration) are never sent.
  - The coprocessor firmware is never updated.
- **Operation.** One request at a time, 400 ms timeout, 3 retries. Every update interval:
  0x60 (condition bits → binary sensors) and 0x65 (power, voltage, current).
- **Brightness.** `brightness_transform`, then `min_brightness`..`max_brightness`, then 0x61
  with `coprocessor_transition` and `coprocessor_gamma`.
- **Protection.** 0x62 is sent only by `reset_protection()`, never automatically. Protection
  stays in the coprocessor.
