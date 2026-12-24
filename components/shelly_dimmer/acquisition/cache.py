"""Build-time cache: verified coprocessor images by SHA-256, metadata with
timestamps, and an index of which package carried which image (so a known
package is never downloaded twice).  Only coprocessor images are stored;
complete Shelly packages are never kept."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import time


def _key(text: str) -> str:
    return (
        re.sub(r"[^A-Za-z0-9._-]+", "_", text)[:120]
        + "-"
        + hashlib.sha256(text.encode()).hexdigest()[:10]
    )


class Cache:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    # -- images ---------------------------------------------------------
    def image_path(self, sha256: str) -> Path:
        return self.root / "images" / f"{sha256}.bin"

    def get_image(self, sha256: str) -> bytes | None:
        path = self.image_path(sha256)
        if not path.is_file():
            return None
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            path.unlink()  # corrupted or foreign entry: never trusted
            return None
        return data

    def put_image(self, data: bytes) -> str:
        sha = hashlib.sha256(data).hexdigest()
        path = self.image_path(sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        return sha

    # -- metadata -------------------------------------------------------
    def _json_path(self, kind: str, name: str) -> Path:
        return self.root / kind / f"{_key(name)}.json"

    def get_json(self, kind: str, name: str) -> tuple[object, float] | None:
        """(data, age in seconds) or None."""
        path = self._json_path(kind, name)
        try:
            blob = json.loads(path.read_text())
            return blob["data"], time.time() - float(blob["time"])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put_json(self, kind: str, name: str, data: object) -> None:
        path = self._json_path(kind, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"time": time.time(), "data": data}, sort_keys=True))
        tmp.replace(path)
