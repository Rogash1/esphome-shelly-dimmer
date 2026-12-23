# Upstream integration plan (esphome/esphome)

The goal is to contribute this component to the official ESPHome repository.
Once that is done, this external repository is no longer needed. Nothing has
been submitted. Pull requests are opened, and maintainers contacted, only
after the project owner approves.

## Ground rules
- The upstream `shelly_dimmer` component and its CODEOWNERS
  (`@rnauber`, `@edge90`) are kept. Nobody is added as a codeowner without
  explicit approval.
- Upstream configurations stay valid, for example
  `firmware: {version: "51.6", update: true}`. Behaviour changes are listed
  with a migration note in every PR.
- No new Python or C++ dependencies:
  - the acquisition code needs only `requests`, which ESPHome already uses;
  - the SPIFFS and LittleFS readers are pure Python.
- Only the backend of the configured model is compiled:
  - ESP8266 (Dimmer 1/2) and ESP32 (Gen3/Gen4) backends are separated by
    platform guards;
  - the flasher (`stm32flash`) and the embedded image exist only with
    `update: true`.
  - Open item: compile the Dimmer 1 code paths of the ESP8266 backend only
    when `model: dimmer1` is used.
- Nothing in the component depends on personal repositories. The replacement
  firmware comes from the existing upstream default (jamesturton). The
  reconstruction project is referenced only as provenance and stays an
  independent project.
- Maintainers can update the manifest without reverse-engineering skills
  (docs/FIRMWARE_ACQUISITION.md, "Maintaining the manifest"). The generator
  and tests reject inconsistent entries.
- Tests are moved to ESPHome's own infrastructure:
  - `tests/components/shelly_dimmer/` with `common.yaml` and
    `test.esp8266-ard.yaml` / `test.esp32-c3-idf.yaml`;
  - pytest for the Python acquisition code;
  - host C++ tests where ESPHome supports them.

## Planned pull requests (small, independently reviewable)
| # | PR | Content | Depends on |
|---|---|---|---|
| 1 | Strict coprocessor identification for the Dimmer 2 | bounded identification at setup; `mark_failed()` on unknown firmware; no commands after a failure; generated allowlist | – |
| 2 | Stock-firmware support for the Dimmer 2 | stock protocol driver (`protocol`, `firmware: stock`), `protection_fault` / `mains_fault`, power estimate, keep stock unless `replace_stock_firmware` | 1 |
| 3 | Compatibility manifest + generator | `firmware_manifest.json`, `tools/gen_compat.py` (or script/), CI freshness check | 1 |
| 4 | Build-time firmware acquisition | `acquisition/` package, `source`/`channel`/`version: latest`/`refresh`, cache, pinned Shelly root CA | 3 |
| 5 | Dimmer 1 | `model: dimmer1`, stock firmware only | 1, 3 |
| 6 | Gen3/Gen4/Gen4 US | ESP32 STES backend, stock firmware only, `reset_protection` action | 3 |
| 7 | Documentation | esphome.io `shelly_dimmer` page: models, firmware sources, safety, migration | each PR has its docs part |

Each PR description will carry:
- motivation;
- behaviour changes and migration notes;
- test instructions (CI plus, for hardware PRs, the bench procedure and
  results);
- the support status per model.

## Decisions to review
- **Allowlist instead of permissive identification.** Unknown coprocessor
  firmware is never driven or flashed. Mains-powered hardware with an unknown
  protocol state is a safety risk.
- **The image hash is the build-time key; the reported version is the
  runtime key.**
  - The build accepts only known images.
  - The device accepts only known reported versions.
  - The ESP package version is never used.
- **Shelly root CA in the component.** Shelly's update hosts use a private
  CA. Pinning its public root certificate keeps TLS verification on without
  trusting it anywhere else. When it expires in 2030, the certificate must
  be renewed in the component.
- **Common-name host check for those hosts.** Their certificates have no
  subjectAltName. The fallback is limited to the pinned hosts.
- **No proprietary binaries** in the repository, CI or releases.
  Acquisition happens on the user's machine, from Shelly's own servers.

## Branch
After hardware validation, a branch `shelly-dimmer-multigen` will be cut from
the latest `esphome/esphome` `dev`, one commit series per PR above, with the
esphome.io changes in a matching branch.
