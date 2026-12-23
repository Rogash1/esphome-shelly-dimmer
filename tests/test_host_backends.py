"""Builds the real backend sources against small ESPHome stubs (tests/host/stubs) and runs them
against simulated coprocessors on a recording UART: strict firmware validation, setup failure,
and that nothing is transmitted after a failure (tests/host/README.md)."""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

import pytest

REPO = Path(__file__).resolve().parent.parent
COMPONENT = REPO / "components" / "shelly_dimmer"
HOST = REPO / "tests" / "host"

BUILDS = {
    # name: (backend define, extra flags, extra sources)
    "d2_stock": ("USE_ESP8266", ["-DCFG_D2_STOCK", "-DUSE_SHD_FIRMWARE_MAJOR_VERSION=3",
                                 "-DUSE_SHD_FIRMWARE_MINOR_VERSION=111"], []),
    "d2_replacement_update": ("USE_ESP8266", ["-DCFG_D2_REPL_UPDATE", "-DUSE_SHD_FIRMWARE_MAJOR_VERSION=51",
                                              "-DUSE_SHD_FIRMWARE_MINOR_VERSION=7",
                                              "-DUSE_SHD_FIRMWARE_DATA={0x00,0x20,0x00,0x20}"],
                              [HOST / "stm32flash_double.cpp"]),
    "d1": ("USE_ESP8266", ["-DCFG_D1", "-DUSE_SHD_FIRMWARE_MAJOR_VERSION=2",
                           "-DUSE_SHD_FIRMWARE_MINOR_VERSION=58"], []),
    "stes": ("USE_ESP32", [], []),
}


def _esphome_site() -> Path:
    import esphome  # the real esphome/core/frame_reader.h is used, not a stub

    return Path(esphome.__file__).resolve().parent.parent


@pytest.mark.parametrize("name", sorted(BUILDS))
def test_backend(tmp_path: Path, name: str) -> None:
    cxx = os.environ.get("CXX") or shutil.which("g++") or shutil.which("clang++")
    if not cxx:
        pytest.skip("no C++ compiler")
    define, flags, extra = BUILDS[name]
    test_src = HOST / ("test_backend_esp8266.cpp" if define == "USE_ESP8266" else "test_backend_esp32.cpp")
    backend = COMPONENT / ("shelly_dimmer.cpp" if define == "USE_ESP8266" else "shelly_stes_dimmer.cpp")
    exe = tmp_path / name
    subprocess.run(
        [cxx, "-std=c++20", "-Wall", "-Wextra", "-Werror", f"-D{define}", *flags,
         f"-I{HOST / 'stubs'}", f"-I{HOST}", f"-I{COMPONENT}", "-idirafter", str(_esphome_site()),
         str(test_src), str(backend), *map(str, extra), "-o", str(exe)],
        check=True,
    )
    res = subprocess.run([str(exe)], capture_output=True, text=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "passed" in res.stdout
