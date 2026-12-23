"""Manifest consistency, protocol unit tests (C++) and the extraction tool."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parent.parent
COMPONENT = REPO / "components" / "shelly_dimmer"
MANIFEST = json.loads((COMPONENT / "firmware_manifest.json").read_text())


def load_light():
    spec = importlib.util.spec_from_file_location("shelly_dimmer_light", COMPONENT / "light.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _entry(entry_id: str) -> dict:
    return next(e for e in MANIFEST["coprocessor_firmware"] if e["id"] == entry_id)


def test_manifest_matches_component() -> None:
    light = load_light()
    stock = _entry("d2-stock-3.111")
    images = {i["type"]: i for i in stock["images"]}
    assert images["stock"]["sha256"] == images["reconstructed"]["sha256"] == light.STOCK_FIRMWARE_SHA256
    assert stock["version"] == light.STOCK_FIRMWARE_VERSION
    assert stock["size"] == light.STOCK_FIRMWARE_SIZE
    # Nothing proprietary is downloadable through the component.
    assert not images["stock"]["redistributable"] and not images["reconstructed"]["redistributable"]
    assert "url" not in images["stock"] and "url" not in images["reconstructed"]
    for version, (url, sha) in light.KNOWN_FIRMWARE.items():
        image = _entry(f"d2-replacement-{version}")["images"][0]
        assert image["url"] == url and image["sha256"] == sha and image["redistributable"]


def test_manifest_matches_cpp_constant() -> None:
    header = (COMPONENT / "compat_generated.h").read_text()
    assert '"d2-stock-3.111", MODEL_DIMMER_2, Protocol::SHELLY_STOCK, 3, 111, true' in header


@pytest.mark.parametrize("name", ["test_protocol", "test_stes", "test_models"])
def test_protocol_unit_tests(tmp_path: Path, name: str) -> None:
    cxx = os.environ.get("CXX") or shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        pytest.skip("no C++ compiler")
    exe = tmp_path / name
    subprocess.run(
        [cxx, "-std=c++20", "-Wall", "-Wextra", "-Werror", f"-I{COMPONENT}",
         str(REPO / "tests" / "cpp" / f"{name}.cpp"), "-o", str(exe)],
        check=True,
    )
    res = subprocess.run([str(exe)], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout


def test_spiffs_reader_roundtrip() -> None:
    spec = importlib.util.spec_from_file_location("extract", REPO / "tools" / "extract_stock_firmware.py")
    extract = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(extract)

    # Build a tiny SPIFFS image: block 0 = lookup page + index header + 2 data pages.
    page, block = extract.SPIFFS_PAGE, extract.SPIFFS_BLOCK
    payload = bytes(range(256)) + b"tail"
    fs = bytearray(b"\xff" * block * 2)
    hdr = bytearray(b"\xff" * page)
    hdr[0:5] = (0x8007).to_bytes(2, "little") + (0).to_bytes(2, "little") + bytes([0xF8])
    hdr[8:12] = len(payload).to_bytes(4, "little")
    hdr[12] = 1
    hdr[13:13 + 8] = b"stm.bin\0"
    fs[page:2 * page] = hdr
    for span in range(2):
        chunk = payload[span * (page - 5):(span + 1) * (page - 5)]
        p = bytearray(b"\xff" * page)
        p[0:5] = (0x0007).to_bytes(2, "little") + span.to_bytes(2, "little") + bytes([0xFC])
        p[5:5 + len(chunk)] = chunk
        fs[(2 + span) * page:(3 + span) * page] = p
    assert extract.spiffs_read(bytes(fs), "stm.bin") == payload


PACKAGE = os.environ.get("SHELLY_SHDM2_PACKAGE")


@pytest.mark.skipif(not PACKAGE, reason="SHELLY_SHDM2_PACKAGE not set")
def test_extract_official_package(tmp_path: Path) -> None:
    out = tmp_path / "stm.bin"
    subprocess.run(
        [sys.executable, str(REPO / "tools" / "extract_stock_firmware.py"), PACKAGE, "-o", str(out)],
        check=True,
    )
    assert hashlib.sha256(out.read_bytes()).hexdigest() == _entry("d2-stock-3.111")["sha256"][0]


def test_manifest_new_models_are_stock_only() -> None:
    light = load_light()
    others = [e for e in MANIFEST["coprocessor_firmware"] if "dimmer2" not in e["models"]]
    assert {e["id"] for e in others} == {"d1-stock-2.58", "stes-eu-0.20", "stes-us-60.20"}
    for e in others:
        for image in e["images"]:
            assert image["type"] == "stock" and not image["redistributable"]
            assert image["flash"].startswith("never") and "url" not in image
        assert not e["hardware_validation"]["validated"]
    # Only the Dimmer 2 stock firmware is hardware-validated.
    assert [e["id"] for e in MANIFEST["coprocessor_firmware"] if e["hardware_validation"]["validated"]] == [
        "d2-stock-3.111"
    ]
    assert set(MANIFEST["models"]) == set(light.MODELS) | {light.MODEL_PRO_1PM, light.MODEL_PRO_2PM}
