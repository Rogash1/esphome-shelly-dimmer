#!/usr/bin/env python3
"""Extract the stock STM32 image from the official Shelly Dimmer 2 firmware.

The stock STM32 firmware is not redistributed with this component.  This tool
takes Shelly's official SHDM-2 firmware package (downloaded by you, or fetched
from Shelly's server with --download), checks its SHA-256, extracts the STM32
image (`stm.bin` in the package's SPIFFS file system) and checks the image's
SHA-256 against components/shelly_dimmer/firmware_manifest.json.

    python3 tools/extract_stock_firmware.py --download -o stm32_stock_3.111.bin
    python3 tools/extract_stock_firmware.py SHDM-2.zip -o stm32_stock_3.111.bin

The result can be used with `firmware: {type: stock, path: ..., update: true}`
to restore the stock firmware on a device that runs the replacement firmware.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
from pathlib import Path
import struct
import sys
import urllib.request
import zipfile

MANIFEST = Path(__file__).resolve().parent.parent / "components" / "shelly_dimmer" / "firmware_manifest.json"
SPIFFS_PAGE = 256
SPIFFS_BLOCK = 4096
SPIFFS_LOOKUP_PAGES = 1  # 16 pages per block x 2-byte ids fit in one page


def stock_entry() -> dict:
    """The Dimmer 2 stock coprocessor firmware entry and its stock image."""
    manifest = json.loads(MANIFEST.read_text())
    entry = next(f for f in manifest["coprocessor_firmware"] if f["id"] == "d2-stock-3.111")
    image = next(i for i in entry["images"] if i["type"] == "stock")
    return {"version": entry["version"], "sha256": image["sha256"], "source": image["source"]}


def spiffs_read(fs: bytes, name: str) -> bytes:
    """Minimal read-only SPIFFS reader (Mongoose OS layout: 256-byte pages, 4 KiB blocks)."""
    pages = range(0, len(fs), SPIFFS_PAGE)

    def data_page(off: int) -> bool:
        return (off % SPIFFS_BLOCK) // SPIFFS_PAGE >= SPIFFS_LOOKUP_PAGES

    header = None
    for off in filter(data_page, pages):
        obj_id, span, flags = struct.unpack_from("<HHB", fs, off)
        # Index header: index flag in obj_id, span 0, used/final/index flags set (active low),
        # not deleted (bit 7 still set).
        if (
            obj_id & 0x8000
            and span == 0
            and flags & 0x07 == 0
            and flags & 0x80
            and fs[off + 13 : off + 14 + len(name)] == name.encode() + b"\0"
        ):
            header = (obj_id & 0x7FFF, struct.unpack_from("<I", fs, off + 8)[0])
    if header is None:
        raise SystemExit(f"{name} not found in the file system image")
    data_id, size = header
    chunks: dict[int, bytes] = {}
    for off in filter(data_page, pages):
        obj_id, span, flags = struct.unpack_from("<HHB", fs, off)
        if obj_id == data_id and flags & 0x80 and flags & 0x03 == 0:
            chunks[span] = fs[off + 5 : off + SPIFFS_PAGE]
    data = b"".join(chunks[i] for i in range(len(chunks)))
    if len(data) < size:
        raise SystemExit(f"{name}: incomplete ({len(data)} of {size} bytes)")
    return data[:size]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package", nargs="?", help="official SHDM-2 firmware zip")
    parser.add_argument("--download", action="store_true", help="fetch the package from Shelly's firmware server")
    parser.add_argument("-o", "--output", required=True, help="where to write the STM32 image")
    args = parser.parse_args()

    entry = stock_entry()
    source = entry["source"]
    if args.download:
        with urllib.request.urlopen(source["url"], timeout=60) as r:  # noqa: S310 (fixed https/http URL)
            package = r.read()
    elif args.package:
        package = Path(args.package).read_bytes()
    else:
        parser.error("give a package file or --download")

    package_sha = hashlib.sha256(package).hexdigest()
    if package_sha != source["package_sha256"]:
        print(
            f"warning: package SHA-256 {package_sha} differs from the known {source['package_sha256']}\n"
            "         (Shelly may have published another release); the image hash is still checked.",
            file=sys.stderr,
        )
    with zipfile.ZipFile(io.BytesIO(package)) as z:
        fs_name = next(n for n in z.namelist() if n.endswith("/fs.bin"))
        image = spiffs_read(z.read(fs_name), "stm.bin")

    image_sha = hashlib.sha256(image).hexdigest()
    if image_sha != entry["sha256"]:
        raise SystemExit(f"stm.bin SHA-256 {image_sha} is not the known stock image {entry['sha256']}")
    Path(args.output).write_bytes(image)
    print(f"{args.output}: stock STM32 firmware {entry['version']}, {len(image)} bytes, SHA-256 {image_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
