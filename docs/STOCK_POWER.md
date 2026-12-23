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
* Typical factory values of `k_apparent` are unknown.  An estimate derived from
  the open-source firmware follows below.

## Estimate without calibration: `k_apparent ≈ 47 700` (50 Hz)
The open-source replacement firmware (jamesturton/shelly-dimmer-stm32 v51.7,
`src/main.c`) samples the **same current sensor** (ADC channel 8, PB0, 12 bit,
3.3 V) and carries a current scale: `get_current()` reports
`1448 × 556 / mean|sample − offset|`, which the ESPHome component turns into
`I = mean|sample − offset| / 556` A.  So the open-source firmware assumes
556 ADC counts of mean absolute deviation per ampere.

For a sinusoidal current with RMS value I, the mean absolute deviation is
`2/π × peak`, so the peak deviation is `556 × π/2 × I ≈ 873 counts/A`.  Using
that in the stock formula above (groups of 16 samples, sine weights, one mains
period), a purely resistive load at 100 % gives:

| Mains | groups | raw per watt | k_apparent = 10⁶ / (raw per watt) |
|------:|-------:|-------------:|----------------------------------:|
| 50 Hz | 60 | ≈ 20.95 | **≈ 47 700** |
| 60 Hz | 50 | ≈ 17.43 | ≈ 57 400 (factor 1.20 against 50 Hz) |

The numbers come from a simulation of the stock sampling (952 or 793 samples per
period, group means, sine weights).  The hand result, `30 × 873 × 3.3/4096 ≈ 21.1`
raw per watt at 50 Hz, agrees.  `mains_voltage` cancels out: the stock value is
already a voltage × current product.

Plausibility check: at 873 counts/A, the stock over-current latch (a peak
deviation of at least `3600 − offset` ≈ 1550 counts) trips at about 1.26 A RMS,
about 290 W at 230 V.  That is a reasonable margin above the dimmer's rated
load, while the ADC itself would clip only at about 380 W.

Limits of the estimate:
* The 556 counts/A of the open-source firmware is an uncommented constant
  ("Fix these magic numbers!"); how it was calibrated is not documented.
* Component tolerances (shunt or sensor gain, ADC reference) vary from device to
  device.  Expect an error of roughly ±15 %.
* With phase-cut (dimmed) or non-resistive loads, both the stock estimate and
  Shelly's displayed value are approximations.
* At 60 Hz, the component multiplies by `corr60hz / 1000` (and by 1.4 unless
  `bypass: true`).  For the plain geometric factor 1.20, use
  `k_apparent: 47700, corr60hz: 1200, bypass: true`.

Use the estimate only when no calibration is possible (no reference load, or
the Shelly configuration was lost when the device was reflashed).  The component
does **not** apply it on its own; `k_apparent: 0` still means "no power value".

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
