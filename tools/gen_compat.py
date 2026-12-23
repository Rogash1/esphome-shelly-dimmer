#!/usr/bin/env python3
"""Generate components/shelly_dimmer/compat_generated.h from firmware_manifest.json.

The manifest is the single source of the coprocessor firmware compatibility allowlist.  The
runtime table is generated from it, and tests/test_compat.py fails if the checked-in header is
stale.

    python3 tools/gen_compat.py           # rewrite the header
    python3 tools/gen_compat.py --check   # exit 1 if the header is out of date
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys

COMPONENT = Path(__file__).resolve().parent.parent / "components" / "shelly_dimmer"
MANIFEST = COMPONENT / "firmware_manifest.json"
HEADER = COMPONENT / "compat_generated.h"

# Must equal proto::Model in shelly_protocol.h (checked there with static_assert).
MODELS = {
    "dimmer2": ("MODEL_DIMMER_2", 0),
    "dimmer1": ("MODEL_DIMMER_1", 1),
    "dimmer_gen3": ("MODEL_GEN3", 2),
    "dimmer_gen4": ("MODEL_GEN4", 3),
    "dimmer_gen4_us": ("MODEL_GEN4_US", 4),
}
PROTOCOLS = {
    "shelly-stock": "SHELLY_STOCK",
    "shelly-replacement": "SHELLY_REPLACEMENT",
    "stes": "STES",
}


def load(path: Path = MANIFEST) -> dict:
    manifest = json.loads(path.read_text())
    validate(manifest)
    return manifest


LAYOUTS = ("gen1-spiffs", "gen2-littlefs")
IMAGE_TYPES = ("stock", "reconstructed", "replacement")


def parse_version(text: str) -> tuple[int, int]:
    m = re.fullmatch(r"(\d+)\.(\d+)", text)
    if not m or not (0 <= int(m[1]) <= 255 and 0 <= int(m[2]) <= 255):
        raise ValueError(f"version {text!r} is not two bytes 'major.minor'")
    return int(m[1]), int(m[2])


def validate(manifest: dict) -> None:
    if manifest.get("schema") != 3:
        raise ValueError("manifest schema 3 expected")
    models = manifest["models"]
    for name, model in models.items():
        fw = model.get("shelly_firmware")
        if fw is not None:
            if fw.get("layout") not in LAYOUTS:
                raise ValueError(f"model {name}: unknown package layout {fw.get('layout')!r}")
            if not fw.get("apps") or not fw.get("file"):
                raise ValueError(f"model {name}: shelly_firmware needs 'apps' and 'file'")
    seen: dict[tuple, str] = {}
    ids = set()
    for e in manifest["coprocessor_firmware"]:
        if e["id"] in ids:
            raise ValueError(f"duplicate id {e['id']}")
        ids.add(e["id"])
        if e["protocol"] not in PROTOCOLS:
            raise ValueError(f"{e['id']}: unknown protocol {e['protocol']}")
        major, minor = parse_version(e["version"])
        if (major, minor) == (0, 0):
            raise ValueError(f"{e['id']}: 0.0 means 'no version reply' and cannot be supported")
        if not e["sha256"] or any(not re.fullmatch(r"[0-9a-f]{64}", h) for h in e["sha256"]):
            raise ValueError(f"{e['id']}: sha256 list must hold lowercase SHA-256 values")
        for img in e.get("images", []):
            if img["sha256"] not in e["sha256"]:
                raise ValueError(f"{e['id']}: image hash not listed in sha256")
            if img.get("type") not in IMAGE_TYPES:
                raise ValueError(f"{e['id']}: unknown image type {img.get('type')!r}")
            if not isinstance(img.get("size"), int) or img["size"] <= 0:
                raise ValueError(f"{e['id']}: every image needs its exact size in bytes")
            gh = img.get("github")
            if gh is not None and not all(gh.get(k) for k in ("repository", "release", "asset")):
                raise ValueError(f"{e['id']}: github needs repository, release and asset")
        if not isinstance(e["hardware_validation"].get("validated"), bool):
            raise ValueError(f"{e['id']}: hardware_validation.validated must be a boolean")
        for model in e["models"]:
            if model not in MODELS or model not in models:
                raise ValueError(f"{e['id']}: unknown model {model}")
            if models[model]["coprocessor_family"] != e["family"]:
                raise ValueError(f"{e['id']}: family {e['family']} does not belong to {model}")
            key = (model, e["protocol"], major, minor)
            if key in seen:
                raise ValueError(f"{e['id']}: ambiguous with {seen[key]} for {key}")
            seen[key] = e["id"]
    # One compatibility definition per coprocessor image: the same hash never appears twice.
    hashes: dict[str, str] = {}
    for e in manifest["coprocessor_firmware"]:
        for h in e["sha256"]:
            if h in hashes:
                raise ValueError(f"{e['id']}: image {h[:8]} already defined by {hashes[h]}")
            hashes[h] = e["id"]


def render(manifest: dict) -> str:
    rows = []
    for e in manifest["coprocessor_firmware"]:
        major, minor = parse_version(e["version"])
        for model in e["models"]:
            rows.append(
                f'    {{"{e["id"]}", {MODELS[model][0]}, Protocol::{PROTOCOLS[e["protocol"]]}, '
                f'{major}, {minor}, {"true" if e["hardware_validation"]["validated"] else "false"}}},'
            )
    model_consts = "\n".join(f"constexpr uint8_t {c} = {n};" for c, n in MODELS.values())
    return f"""// GENERATED by tools/gen_compat.py from firmware_manifest.json -- do not edit.
// Coprocessor firmware compatibility allowlist: model + protocol + exact coprocessor firmware
// version.  Shelly ESP package versions are provenance only and do not appear here.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>

namespace esphome::shelly_dimmer::compat {{

enum class Protocol : uint8_t {{ SHELLY_STOCK = 0, SHELLY_REPLACEMENT = 1, STES = 2 }};

{model_consts}

struct Entry {{
  const char *id;
  uint8_t model;
  Protocol protocol;
  uint8_t major;
  uint8_t minor;
  bool hardware_validated;
}};

constexpr Entry ENTRIES[] = {{
{chr(10).join(rows)}
}};
constexpr size_t ENTRY_COUNT = sizeof(ENTRIES) / sizeof(ENTRIES[0]);

inline const char *protocol_to_string(Protocol p) {{
  switch (p) {{
    case Protocol::SHELLY_STOCK:
      return "shelly-stock";
    case Protocol::SHELLY_REPLACEMENT:
      return "shelly-replacement";
    case Protocol::STES:
      return "stes";
  }}
  return "unknown";
}}

/// The allowlist entry for exactly this model, protocol and coprocessor firmware version, or
/// nullptr.  There is never more than one (the generator refuses ambiguous manifests).
inline const Entry *find(uint8_t model, Protocol protocol, uint8_t major, uint8_t minor) {{
  for (const Entry &e : ENTRIES) {{
    if (e.model == model && e.protocol == protocol && e.major == major && e.minor == minor)
      return &e;
  }}
  return nullptr;
}}

/// Writes the supported coprocessor firmware versions of a model, e.g. "3.111 (shelly-stock), ...".
inline void format_supported(uint8_t model, char *buf, size_t len) {{
  size_t pos = 0;
  buf[0] = 0;
  for (const Entry &e : ENTRIES) {{
    if (e.model != model || pos + 1 >= len)
      continue;
    const int n = std::snprintf(buf + pos, len - pos, "%s%u.%u (%s)", pos ? ", " : "", e.major, e.minor,
                                protocol_to_string(e.protocol));
    if (n < 0)
      break;
    pos += static_cast<size_t>(n) < len - pos ? static_cast<size_t>(n) : len - pos - 1;
  }}
}}

}}  // namespace esphome::shelly_dimmer::compat
"""


def main() -> int:
    text = render(load())
    if "--check" in sys.argv[1:]:
        if not HEADER.exists() or HEADER.read_text() != text:
            print(f"{HEADER} is out of date; run tools/gen_compat.py", file=sys.stderr)
            return 1
        return 0
    HEADER.write_text(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
