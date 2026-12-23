# Host tests of the real backends

`tests/test_host_backends.py` compiles the component's own backend sources on the host:
- `shelly_dimmer.cpp` (Dimmer 1 / Dimmer 2)
- `shelly_stes_dimmer.cpp` (Gen3 / Gen4 / Gen4 US)

They are built against the minimal ESPHome stubs in `stubs/`. ESPHome's real
`frame_reader.h` comes from the installed `esphome` package.

`sim.h` provides:
- a fake clock
- a UART that records every transmitted byte
- GPIO events
- the log

Each test attaches a simulated coprocessor. The simulators follow the documented interfaces
(`docs/*_PROTOCOL.md`), not the coprocessor firmware's code.

The tests check, for every model:
- Supported coprocessor firmware is accepted and driven (positive controls).
- Each of these is a permanent setup failure (`mark_failed()`):
  - unknown newer or older versions
  - a matching protocol with an unsupported version
  - another model's or region's firmware
  - missing, malformed or ambiguous replies
- Only identification commands are sent before the failure.
- Nothing is sent after it, even if `update()`, `loop()`, `write_state()`,
  `reset_protection()` or `dump_config()` are still called.
- `update: true` / `replace_stock_firmware: true` never enter the bootloader for unknown
  firmware. A positive control shows that the harness detects the flash path:
  `stm32flash_double.cpp` replaces the bootloader client and always fails.
