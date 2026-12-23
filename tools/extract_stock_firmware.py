#!/usr/bin/env python3
"""Extract and verify a stock coprocessor image from an official Shelly firmware package.

Thin command-line wrapper around the component's own build-time acquisition code
(components/shelly_dimmer/acquisition): the ESPHome build does the same
automatically with `firmware: {type: stock, source: shelly, update: true}`, so this
tool is only needed to keep a local copy (e.g. for `source: local` offline builds).

    python3 tools/extract_stock_firmware.py SHDM-2.zip -o stm32_stock_3.111.bin
    python3 tools/extract_stock_firmware.py --download [--channel beta] -o stm32_stock_3.111.bin
    python3 tools/extract_stock_firmware.py --model dimmer_gen3 DimmerG3.zip -o lpsu.bin

The image's SHA-256 and size are checked against the compatibility manifest; an
unknown image is refused.  The stock firmware is proprietary: keep it local, do not
redistribute it.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import tempfile

COMPONENT = Path(__file__).resolve().parent.parent / "components" / "shelly_dimmer"
sys.path.insert(0, str(COMPONENT))

import acquisition  # noqa: E402

MANIFEST = json.loads((COMPONENT / "firmware_manifest.json").read_text())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("package", nargs="?", help="official Shelly firmware package (zip)")
    parser.add_argument("--model", default="dimmer2", help="component model (default dimmer2)")
    parser.add_argument("--download", action="store_true", help="fetch the current package from Shelly's servers")
    parser.add_argument("--channel", default="stable", choices=acquisition.CHANNELS)
    parser.add_argument("-o", "--output", required=True, help="where to write the coprocessor image")
    args = parser.parse_args()
    if bool(args.package) == args.download:
        parser.error("give a package file or --download")

    with tempfile.TemporaryDirectory() as tmp:
        resolver = acquisition.Resolver(MANIFEST, acquisition.Cache(Path(tmp)), acquisition.RequestsTransport())
        req = acquisition.Request(model=args.model, type="stock", source="shelly", channel=args.channel)
        try:
            if args.download:
                res = resolver.resolve(req)
            else:
                fw = acquisition.Manifest(MANIFEST).model(args.model).get("shelly_firmware")
                if fw is None:
                    raise acquisition.AcquisitionError(f"no Shelly package layout known for {args.model}")
                image, info = acquisition.extract_coprocessor(Path(args.package).read_bytes(), fw["layout"], fw["file"])
                res = resolver.verify(req, image, f"package {info.describe()}")
        except (acquisition.AcquisitionError, acquisition.PackageError, OSError) as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
    Path(args.output).write_bytes(res.data)
    print(f"{args.output}: {res.entry_id} (coprocessor firmware {res.version}), {res.size} bytes, SHA-256 {res.sha256}")
    print(f"from {res.origin}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
