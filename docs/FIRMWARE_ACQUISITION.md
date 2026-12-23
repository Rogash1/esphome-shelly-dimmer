# Coprocessor firmware acquisition

How the component obtains, verifies and embeds a coprocessor (STM32) image at
build time. Everything happens in the component's Python code while ESPHome
validates the configuration. The running device never needs internet access
for this.

## Principles

1. **The image hash decides.** The coprocessor image extracted from a
   package is identified only by its SHA-256 and size. It is accepted only if
   the compatibility manifest
   ([components/shelly_dimmer/firmware_manifest.json](../components/shelly_dimmer/firmware_manifest.json))
   lists that hash for the configured model and firmware type.
2. **No automatic trust.** An unknown image is always refused, even if it
   reports a supported version number. Hashes seen during a build are never
   added to the manifest. Only a reviewed component change adds an image.
3. **ESP packages are not part of compatibility.** Shelly ships the same
   coprocessor image in many ESP firmware packages. Examples:
   - SHDM-2 1.14.0, 1.14.1-rc1 and 1.14.1 carry one image;
   - DimmerG3 and DimmerG4, stable and beta, carry another.

   A new ESP package that carries a known image is accepted without a
   component release. Package versions in the manifest are informational
   provenance only.
4. **Acquisition is not deployment.**
   - Acquisition (this document) only produces a verified image.
   - Flashing is a separate, model-specific decision. Only the Dimmer 2
     flasher is validated; the Dimmer 1 and Gen3/Gen4 never flash their
     coprocessor.
   - The runtime checks from 1.1.0 (`mark_failed()` on unknown coprocessor
     firmware) apply unchanged. After a flash, the firmware is identified
     again.
5. **Nothing happens without `update: true`.** Without it nothing is
   downloaded, cached or embedded.

## Configuration (`firmware:` of `model: dimmer2`)

| Key | Values | Default |
|---|---|---|
| `type` | `stock`, `reconstructed`, `replacement` | from `version`: 3.x → `stock`, otherwise `replacement`; `source: shelly` → `stock` |
| `source` | `shelly`, `local`, `github`, `url` | `path` → `local`, `url` → `url`, `repository`/`release`/`asset` → `github`; otherwise `stock` → `shelly` and `replacement` → `github` |
| `version` | `major.minor` or `latest` | `latest` (with the dict form) |
| `channel` | `stable`, `beta` | `stable` (only for `shelly` and `github`) |
| `path` | local image file | – |
| `url` | `https://` URL of an image | – |
| `repository` | `owner/name` on GitHub | manifest default for the type (`jamesturton/shelly-dimmer-stm32`) |
| `release` | release tag, or `latest` | the release the manifest lists for `version` |
| `asset` | asset file name | the manifest's asset name (`{release}` is replaced) |
| `sha256` | optional pin | it must equal the manifest hash |
| `refresh` | time period, `always`, `never` | `1d`. `never` = offline: only cached metadata and images |
| `update` | `true`/`false` | `false` |

Short forms are unchanged from earlier releases:
- `firmware: stock` keeps the installed stock firmware; nothing is fetched.
- `firmware: reconstructed` works the same way.
- `firmware: "51.6"` and `firmware: latest` name a replacement version.

Combinations that make no sense are refused:
- `path` with `source: github`, or `channel` with `source: local`;
- `type: reconstructed` from Shelly, or `type: stock` from GitHub (the
  proprietary firmware is not distributed there);
- `http://` URLs.

### `version: latest`
- **shelly:** the coprocessor image of the current package in the selected
  channel. If that image is unknown, the build stops.
- **github:** the newest release in the channel whose image is in the manifest.
  - `beta` also considers pre-releases.
  - Newer releases with unknown images are skipped with a warning.
- **url / local:** the given file, whatever known version it is.

Shelly's update service offers only the current packages, not a historical
archive. A version that the selected channel no longer carries is reported
as unavailable; keep a local copy (`source: local`) if you need it.

## Sources

| Source | Metadata | Download | Independent integrity information |
|---|---|---|---|
| `shelly`, Gen1 (Dimmer 1/2) | `https://api.shelly.cloud/files/firmware` (public CA) | `https://firmware.shelly.cloud/gen1/...`. The API lists `http://` URLs; they are fetched over https from the same host | the `cs_sha256` of the file system in the package manifest; known package hashes (provenance) |
| `shelly`, Gen2+ (Gen3/Gen4) | `https://updates.shelly.cloud/update/<app>` | `https://fwcdn.shelly.cloud/...`, URL ends in the package SHA-256 | the package SHA-256 from the URL; `cs_sha256` of `fs.img` |
| `github` | `https://api.github.com/repos/<repo>/releases` | release asset URL | the asset `digest` when GitHub provides one |
| `url` | – | the given `https://` URL | – |
| `local` | – | – | – |

For every source, the final check is the image SHA-256 and size against
the manifest.

### TLS
TLS verification is never disabled.
- `firmware.shelly.cloud`, `updates.shelly.cloud` and `fwcdn.shelly.cloud`
  present certificates from Shelly's own root CA (`O = Allterco`). For these
  hosts, only that root is trusted:
  [acquisition/shelly_root_ca.pem](../components/shelly_dimmer/acquisition/shelly_root_ca.pem).
  - It is a public certificate. It was taken from `shelly_cloud.pem` inside an
    official Shelly package.
  - Its SHA-256 fingerprint is in the manifest, and a test checks it.
  - Its validity ends on 2030-08-02.
- Their certificates carry the host name only in the subject CN, without a
  subjectAltName. So for exactly these hosts the CN is accepted as the host
  name. The chain and the name are still verified.
- All other hosts use the normal trust store.
- Redirects must stay on https.

### Package formats
- **Gen1** (Mongoose OS): zip containing `<dir>/manifest.json` and
  `<dir>/fs.bin`. `fs.bin` is a SPIFFS image with 256-byte pages and 4 KiB
  blocks, and holds `stm.bin`.
- **Gen2+**: zip containing `manifest.json` and `fs.img`. `fs.img` is a
  LittleFS v2 image and holds `lpsu.bin`.

Both readers are pure Python, read-only, and bounded in size:
[acquisition/spiffs.py](../components/shelly_dimmer/acquisition/spiffs.py)
and [acquisition/littlefs.py](../components/shelly_dimmer/acquisition/littlefs.py).
The LittleFS reader follows the on-disk specification, including the
forward-CRC tags of littlefs ≥ 2.6. It is tested against `littlefs-python`
and gives identical results for all files of all available official packages.

## Cache

The cache lives in `<config dir>/.esphome/shelly_dimmer/firmware/`:
- `images/<sha256>.bin`: verified coprocessor images only. Complete Shelly
  packages are never stored. Each image is stored once, however many
  packages carry it. An entry whose content no longer matches its name is
  deleted.
- `metadata/`: update-service and GitHub responses with a timestamp, reused
  for `refresh`. When the network fails, a stale copy is used with a warning.
- `packages/`, `downloads/`: which package or URL produced which image, so a
  known package is not downloaded again.

**Offline builds.** If the cache holds an explicitly selected version
(`version: "3.111"`), no network access is needed. With `refresh: never`
the build uses only the cache and stops if something is missing.

## Embedding and deployment
- Only the selected, verified image is embedded (`USE_SHD_FIRMWARE_DATA`),
  never a package.
- The Dimmer 2 flasher keeps all its rules from 1.1.0:
  - unknown running firmware is never flashed;
  - stock firmware is replaced only with `replace_stock_firmware: true`;
  - the firmware is identified again after flashing.

## Maintaining the manifest (no reverse engineering needed)

To add a new official coprocessor image:
1. Extract it: `python3 tools/extract_stock_firmware.py --model <model> <package.zip> -o img.bin`.
   This refuses unknown images. Use the image only to read its hash and size.
2. Find its version: let a device with that image run the component.
   `dump_config` shows the coprocessor version it reports.
3. Add an entry to `coprocessor_firmware`:
   - `models`, `family`, `protocol`, `version`, `sha256`, `images` (with
     `size`), `features`, `hardware_validation` and `provenance`;
   - or, if the version and protocol are unchanged, add the hash to an
     existing entry only after confirming it behaves identically.
4. Run `python3 tools/gen_compat.py` and `pytest tests`.
   - The generator refuses ambiguous versions, duplicate hashes and
     inconsistent fields.
5. Mark the entry hardware-validated only after testing on real hardware.

## Redistribution

Proprietary stock images are never committed, released or uploaded as CI
artifacts. CI builds the examples with `update: false` and uses synthetic
images in its tests. The real downloads run only on demand
(`SHELLY_LIVE=1`), and their images stay in the local cache.
