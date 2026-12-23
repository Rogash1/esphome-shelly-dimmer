# Power measurement with the stock STM32 firmware

## Summary
* The stock STM32 firmware reports an **uncalibrated** power estimate (poll
  reply, u32 at offset 6).  It has no unit of its own.
* Shelly's ESP8266 firmware 1.14.0 converts it with per-device settings:

  ```
  W = raw × k_apparent / 1 000 000                                  (50 Hz)
  W = raw × corr60hz / 1000 × 1.4 × k_apparent / 1 000 000          (60 Hz, bypass off)
  W = raw × corr60hz / 1000 × k_apparent / 1 000 000                (60 Hz, bypass on)
  ```

  `k_apparent`, `corr60hz` and `bypass` are settings of the device configuration
  (`dimmer.k_apparent`, `dimmer.corr60hz`, `dimmer.bypass`).
* **The factory values are not in the firmware package.**  Neither the update
  image nor its file system holds them; they belong to the device's own
  configuration.  So the component cannot know the factor.
* The component therefore publishes the `power` sensor (W) **only** when
  `stock_power_calibration` is configured.  The `power_raw` sensor reports the
  raw value without a unit, for calibration.

## How the STM32 computes the raw value
From the source reconstruction (`adc_measurement.c`): each capture covers one
mains period, split into 60 groups of 16 ADC samples (50 groups at 60 Hz).  For
every group:

```
term = mains_voltage × |mean(group) − quiescent| × 3.3 / 4096 × |sin(phase(group))|
```

The terms are summed, and 16 captures are averaged into the reported value.
`mains_voltage` is the RMS voltage measured at start-up (220 V default) and
`quiescent` is the current-sensor offset.  The current-sensor gain (volts per
ampere) is not part of the STM32 firmware, so the raw value is proportional to
power but has no fixed scale.

## How the conversion was found
The official package `http://firmware.shelly.cloud/gen1/SHDM-2.zip` (SHA-256
`6d2974aa…7485e`, v1.14.0) was examined.  Its ESP8266 image (`dimmer-l51.bin`) was
loaded at 0x40208000 and decompiled.  The handler of the STM32 poll reply passes
the u32 at offset 6 to a conversion routine.  That routine:

1. converts it to double (ROM `__floatunsidf`);
2. if the mains frequency in the dimmer status equals 60: multiplies by
   `corr60hz / 1000.0` and, unless `bypass` is set (and one further status
   field is 0), by 1.4;
3. multiplies by `k_apparent / 1 000 000.0`.

The configuration schema table in the same image names the struct offsets of
the three fields `dimmer.k_apparent` (int), `dimmer.corr60hz` (int) and
`dimmer.bypass` (bool).  No default value for `k_apparent` is set in code or data;
the package's `conf0.json` is empty.

Open points:
* The meaning of the further status field that suppresses the 1.4 factor at
  60 Hz is unknown.  The component applies the 1.4 factor whenever
  `bypass: false`.
* Typical factory values of `k_apparent` are unknown.

## Calibrating `k_apparent`
1. Add the `power_raw` sensor.
2. Connect a purely resistive load of known power (e.g. an incandescent lamp
   whose power you measured with a reference meter) and set the light to 100 %.
3. Read the stable `power_raw` value and compute
   `k_apparent = P_reference × 1 000 000 / power_raw`.
4. Configure:

   ```yaml
   stock_power_calibration:
     k_apparent: 123456      # your value (0 = not calibrated: no power value)
     # 60 Hz mains only:
     # corr60hz: 1000
     # bypass: false
   ```

If you still run the Shelly firmware and can read its device configuration,
copy `dimmer.k_apparent` (and `corr60hz`, `bypass`) from there instead.

Work on the mains-powered device only with a safe setup; the dimmer has no
galvanic isolation.
