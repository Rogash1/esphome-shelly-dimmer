"""Coprocessor image extraction from official Shelly firmware packages.

Gen1 (Dimmer 1/2, Mongoose OS): zip with <dir>/manifest.json and <dir>/fs.bin
(SPIFFS) holding `stm.bin`.  Gen2+ (Gen3/Gen4): zip with manifest.json and
fs.img (LittleFS) holding `lpsu.bin`.  The package's own manifest lists a
SHA-256 for its file system part, which is checked before extraction.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import json
import zipfile

from .littlefs import LittleFS, LittleFSError
from .spiffs import SpiffsError, spiffs_read

MAX_PACKAGE_SIZE = 16 * 1024 * 1024
MAX_IMAGE_SIZE = 256 * 1024


class PackageError(ValueError):
    """The package is corrupted or has an unexpected layout."""


@dataclass(frozen=True)
class PackageInfo:
    name: str
    version: str
    build_id: str
    platform: str
    package_sha256: str

    def describe(self) -> str:
        return f"{self.name} {self.version} (build {self.build_id}, package SHA-256 {self.package_sha256[:12]}...)"


def _read(z: zipfile.ZipFile, name: str) -> bytes:
    try:
        return z.read(name)
    except (zipfile.BadZipFile, KeyError, EOFError, OSError, RuntimeError) as e:
        raise PackageError(f"corrupted package: cannot read {name}: {e}") from e


def extract_coprocessor(
    package: bytes, layout: str, filename: str
) -> tuple[bytes, PackageInfo]:
    """Return (coprocessor image, package info) of an official Shelly package."""
    if len(package) > MAX_PACKAGE_SIZE:
        raise PackageError(f"package too large ({len(package)} bytes)")
    package_sha = hashlib.sha256(package).hexdigest()
    try:
        z = zipfile.ZipFile(io.BytesIO(package))
        names = z.namelist()
    except zipfile.BadZipFile as e:
        raise PackageError(f"not a valid firmware package (zip): {e}") from e
    if layout == "gen1-spiffs":
        man_name = next(
            (n for n in names if n.count("/") == 1 and n.endswith("/manifest.json")),
            None,
        )
    elif layout == "gen2-littlefs":
        man_name = "manifest.json" if "manifest.json" in names else None
    else:
        raise PackageError(f"unknown package layout {layout}")
    if man_name is None:
        raise PackageError(f"package has no manifest.json for layout {layout}")
    try:
        manifest = json.loads(_read(z, man_name))
        fs_part = manifest["parts"]["fs"]
    except (ValueError, KeyError, TypeError) as e:
        raise PackageError(f"package manifest is invalid: {e}") from e
    prefix = man_name[: -len("manifest.json")]
    fs_name = prefix + fs_part.get("src", "")
    if fs_name not in names:
        raise PackageError(f"package file system {fs_name!r} missing")
    fs = _read(z, fs_name)
    expected = fs_part.get("cs_sha256")
    if expected and hashlib.sha256(fs).hexdigest() != expected.lower():
        raise PackageError(
            "package file system does not match the SHA-256 in the package manifest (corrupted)"
        )
    try:
        if layout == "gen1-spiffs":
            image = spiffs_read(fs, filename)
        else:
            image = LittleFS(fs).read(filename)
    except FileNotFoundError as e:
        raise PackageError(f"{filename} not found in the package file system") from e
    except (SpiffsError, LittleFSError, IndexError, ValueError) as e:
        raise PackageError(
            f"cannot read {filename} from the package file system: {e}"
        ) from e
    if not 0 < len(image) <= MAX_IMAGE_SIZE:
        raise PackageError(f"{filename} has an implausible size ({len(image)} bytes)")
    info = PackageInfo(
        name=str(manifest.get("name", "?")),
        version=str(manifest.get("version", "?")),
        build_id=str(manifest.get("build_id", "?")),
        platform=str(manifest.get("platform", "?")),
        package_sha256=package_sha,
    )
    return image, info
