"""Configuration regression tests for the shelly_dimmer component.

Runs the real ESPHome validator (`esphome config`) and code generator
(`esphome compile --only-generate`) on small YAML configurations.

    pip install esphome==2026.12.2 pytest
    pytest tests

Set SHELLY_STOCK_IMAGE to a local copy of the stock STM32 image (see
tools/extract_stock_firmware.py) to also test flashing configurations that
need the real image.  The image itself is never part of this repository.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO = Path(__file__).resolve().parent.parent
COMPONENTS = REPO / "components"
STOCK_SHA256 = "2857249f84ac13ff46057a69ed1945a5750514203aa101e9b0e666f986a128d5"


def _esphome() -> list[str]:
    exe = os.environ.get("ESPHOME") or shutil.which("esphome")
    if exe:
        return [exe]
    return [sys.executable, "-m", "esphome"]


HEADER = """\
esphome:
  name: {name}
esp8266:
  board: esp01_1m
logger:
  baud_rate: 0
uart:
  tx_pin: 1
  rx_pin: 3
  baud_rate: 115200
external_components:
  - source:
      type: local
      path: "{components}"
    components: [shelly_dimmer]
light:
  - platform: shelly_dimmer
    name: Dimmer
"""


def write_config(tmp_path: Path, body: str, name: str = "shd2-test") -> Path:
    text = HEADER.format(name=name, components=COMPONENTS.as_posix())
    text += "".join(f"    {line}\n" for line in body.strip("\n").splitlines())
    path = tmp_path / f"{name}.yaml"
    path.write_text(text)
    return path


def run(args: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        _esphome() + args,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=600,
    )


def check_config(tmp_path: Path, body: str) -> subprocess.CompletedProcess:
    return run(["config", str(write_config(tmp_path, body))], tmp_path)


def generate(tmp_path: Path, body: str) -> str:
    cfg = write_config(tmp_path, body)
    res = run(["compile", "--only-generate", str(cfg)], tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    main = next((tmp_path / ".esphome" / "build").glob("*/src/main.cpp"))
    return main.read_text()


def generated_defines(tmp_path: Path) -> str:
    return next((tmp_path / ".esphome" / "build").glob("*/src/esphome/core/defines.h")).read_text()


@pytest.fixture
def dummy_image(tmp_path: Path) -> tuple[Path, str]:
    data = bytes(range(256)) * 4
    path = tmp_path / "dummy.bin"
    path.write_bytes(data)
    return path, hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------
# Accepted configurations (backward compatibility first)
# --------------------------------------------------------------------------

VALID = {
    "upstream_minimal": "",
    "upstream_firmware_version": 'firmware: "51.6"',
    "user_style_legacy": """
firmware:
  version: "51.6"
  update: false
leading_edge: false
min_brightness: 50
max_brightness: 950
brightness_transform: !lambda |-
  if (x < 0.02f) return {};
  return x * x;
power:
  name: Power
voltage:
  name: Voltage
current:
  name: Current
""",
    "stock_alias": "firmware: stock",
    "replacement_51_5": 'firmware: "51.5"',
    "replacement_51_7": 'firmware: "51.7"',
    "protection_fault_key": "firmware: stock\nprotection_fault:\n  name: Protection fault",
    "overcurrent_alias_of_v100": "firmware: stock\novercurrent:\n  name: Over-current",
    "reconstructed_alias": "firmware: reconstructed",
    "stock_by_version": 'firmware:\n  version: "3.111"',
    # Acquisition settings without update: nothing is downloaded (example.invalid never resolves).
    "url_without_update": "firmware:\n  version: '51.6'\n  url: https://example.invalid/fw.bin",
    "shelly_latest_without_update": "firmware:\n  type: stock\n  source: shelly\n  version: latest\n  channel: beta",
    "github_keys_without_update": (
        "firmware:\n  type: replacement\n  source: github\n  repository: example/none\n"
        "  release: v51.6\n  asset: fw.bin\n  refresh: never"
    ),
    "latest_replacement_alias": "firmware: latest",
    "stock_full": """
firmware: stock
protocol: stock
stock_power_calibration:
  k_apparent: 1000000
  corr60hz: 1000
power:
  name: Power
power_raw:
  name: Power raw
overcurrent:
  name: Over-current
mains_fault:
  name: Mains fault
brightness_transform: !lambda return x;
""",
}


@pytest.mark.parametrize("name", sorted(VALID))
def test_valid(tmp_path: Path, name: str) -> None:
    res = check_config(tmp_path, VALID[name])
    assert res.returncode == 0, res.stdout + res.stderr


# --------------------------------------------------------------------------
# Refused configurations
# --------------------------------------------------------------------------

INVALID = {
    # Without a cached image and with the network disabled (refresh: never), nothing is fetched.
    "stock_update_offline_without_cache": (
        "firmware:\n  type: stock\n  version: '3.111'\n  update: true\n  refresh: never",
        "offline build",
    ),
    "stock_from_github": ("firmware:\n  type: stock\n  source: github\n  update: true", "not distributed through GitHub"),
    "reconstructed_from_shelly": (
        "firmware:\n  type: reconstructed\n  source: shelly\n  update: true",
        "provide only the stock coprocessor firmware",
    ),
    "path_with_github_source": ("firmware:\n  version: '51.6'\n  source: github\n  path: x.bin", "does not apply"),
    "channel_with_local": ("firmware:\n  version: '51.6'\n  path: x.bin\n  channel: beta", "does not apply"),
    "http_url_refused": (
        "firmware:\n  version: '51.6'\n  url: http://example.com/fw.bin\n  update: true",
        "only https://",
    ),
    "bad_repository": ("firmware:\n  version: '51.6'\n  repository: nope", "owner/name"),
    "reconstructed_update_without_image": (
        "firmware:\n  type: reconstructed\n  version: '3.111'\n  update: true",
        "needs a 'path'",
    ),
    "reconstructed_other_build": (
        "firmware:\n  type: reconstructed\n  version: '3.111'\n  sha256: '" + "ab" * 32 + "'",
        "not validated",
    ),
    "replacement_with_stock_version": (
        "firmware:\n  type: replacement\n  version: '3.111'",
        "is the stock firmware",
    ),
    "stock_wrong_version": ("firmware:\n  type: stock\n  version: '3.112'", "is version 3.111"),
    "protocol_mismatch": ("firmware: stock\nprotocol: replacement", "does not match firmware type"),
    "protocol_mismatch_2": ('firmware: "51.6"\nprotocol: stock', "does not match firmware type"),
    "replace_stock_without_update": ("replace_stock_firmware: true", "only applies"),
    "k_apparent_negative": ("firmware: stock\nstock_power_calibration:\n  k_apparent: -1", "k_apparent"),
    "unknown_replacement_update": ("firmware:\n  version: '52.9'\n  update: true", "is unknown"),
    "unknown_replacement_no_update": ("firmware: '52.9'", "not in the compatibility manifest"),
    "unknown_older_replacement": ("firmware:\n  version: '51.3'\n  update: false", "not in the compatibility manifest"),
    "unknown_with_replace_stock": (
        "firmware:\n  version: '50.1'\n  update: true\nreplace_stock_firmware: true",
        "not in the compatibility manifest",
    ),
    "known_version_foreign_hash": ("firmware:\n  version: '51.6'\n  sha256: '" + "cd" * 32 + "'", "must be the image"),
    "protection_fault_twice": (
        "firmware: stock\nprotection_fault:\n  name: A\novercurrent:\n  name: B",
        "protection_fault",
    ),
}


@pytest.mark.parametrize("name", sorted(INVALID))
def test_invalid(tmp_path: Path, name: str) -> None:
    body, message = INVALID[name]
    res = check_config(tmp_path, body)
    assert res.returncode != 0, res.stdout
    assert message in res.stdout + res.stderr


def test_reconstructed_refuses_non_identical_file(tmp_path: Path, dummy_image) -> None:
    path, _ = dummy_image
    res = check_config(
        tmp_path,
        f"firmware:\n  type: reconstructed\n  version: '3.111'\n  path: {path}\n  update: true",
    )
    assert res.returncode != 0
    assert "not in the compatibility manifest" in res.stdout + res.stderr


def test_url_and_path_exclusive(tmp_path: Path, dummy_image) -> None:
    path, sha = dummy_image
    res = check_config(
        tmp_path,
        f"firmware:\n  version: '52.1'\n  url: https://example.invalid/fw.bin\n  path: {path}\n  sha256: {sha}",
    )
    assert res.returncode != 0
    assert "not both" in res.stdout + res.stderr


# --------------------------------------------------------------------------
# Generated code
# --------------------------------------------------------------------------


def test_codegen_stock_never_embeds_firmware(tmp_path: Path) -> None:
    main = generate(tmp_path, VALID["stock_full"])
    assert "set_firmware_type(shelly_dimmer::proto::FirmwareType::STOCK)" in main
    assert "set_update(false)" in main
    assert "set_protocol(shelly_dimmer::proto::Protocol::STOCK)" in main
    assert "set_stock_power_calibration(1000000, 1000, false)" in main
    assert "set_power_raw_sensor" in main
    assert "set_protection_fault_binary_sensor" in main
    assert "USE_SHD_FIRMWARE_DATA" not in generated_defines(tmp_path)


def test_codegen_legacy_keeps_brightness_transform(tmp_path: Path) -> None:
    main = generate(tmp_path, VALID["user_style_legacy"])
    assert "set_brightness_transform([](float x) -> std::optional<float>" in main
    assert "set_firmware_type(shelly_dimmer::proto::FirmwareType::REPLACEMENT)" in main
    assert "set_protocol(shelly_dimmer::proto::Protocol::UNKNOWN)" in main
    assert "set_replace_stock_firmware(false)" in main
    defines = generated_defines(tmp_path)
    assert "USE_SHD_FIRMWARE_MAJOR_VERSION 51" in defines
    assert "USE_SHD_FIRMWARE_DATA" not in defines


def test_unknown_version_from_path_is_refused(tmp_path: Path, dummy_image) -> None:
    # An image for a version that is not in the compatibility manifest is never flashed, even
    # with a matching user-supplied hash and replace_stock_firmware.
    path, sha = dummy_image
    res = check_config(
        tmp_path,
        f"firmware:\n  version: '52.1'\n  path: {path}\n  sha256: {sha}\n  update: true\nreplace_stock_firmware: true",
    )
    assert res.returncode != 0
    assert "not in the compatibility manifest" in res.stdout + res.stderr


def test_known_version_with_foreign_image_is_refused(tmp_path: Path, dummy_image) -> None:
    # A known version must be exactly the image listed in the manifest.
    path, sha = dummy_image
    res = check_config(tmp_path, f"firmware:\n  version: '51.6'\n  path: {path}\n  sha256: {sha}\n  update: true")
    assert res.returncode != 0
    assert "must be the image listed in the compatibility manifest" in res.stdout + res.stderr
    res = check_config(tmp_path, f"firmware:\n  version: '51.6'\n  path: {path}\n  update: true")
    assert res.returncode != 0
    assert "not in the compatibility manifest" in res.stdout + res.stderr


STOCK_IMAGE = os.environ.get("SHELLY_STOCK_IMAGE")


@pytest.mark.skipif(not STOCK_IMAGE, reason="SHELLY_STOCK_IMAGE not set")
def test_codegen_reconstructed_from_local_image(tmp_path: Path) -> None:
    assert hashlib.sha256(Path(STOCK_IMAGE).read_bytes()).hexdigest() == STOCK_SHA256
    main = generate(
        tmp_path,
        f"firmware:\n  type: reconstructed\n  version: '3.111'\n  path: {STOCK_IMAGE}\n  update: true",
    )
    assert "set_firmware_type(shelly_dimmer::proto::FirmwareType::RECONSTRUCTED)" in main
    defines = generated_defines(tmp_path)
    assert "USE_SHD_FIRMWARE_DATA" in defines
    assert "USE_SHD_FIRMWARE_MAJOR_VERSION 3" in defines
    assert "USE_SHD_FIRMWARE_MINOR_VERSION 111" in defines


def test_codegen_overcurrent_alias(tmp_path: Path) -> None:
    main = generate(tmp_path, VALID["overcurrent_alias_of_v100"])
    assert "set_protection_fault_binary_sensor" in main


def test_codegen_no_embedding_without_update(tmp_path: Path) -> None:
    generate(tmp_path, VALID["url_without_update"])
    assert "USE_SHD_FIRMWARE_DATA" not in generated_defines(tmp_path)
    assert not (tmp_path / ".esphome" / "shelly_dimmer" / "firmware" / "images").exists()


def test_offline_build_from_cached_local_verified_image(tmp_path: Path, dummy_image) -> None:
    # A local file is the only source that is read on every build; an unknown one is refused
    # even offline, and nothing is fetched.
    path, _ = dummy_image
    res = check_config(tmp_path, f"firmware:\n  version: latest\n  path: {path}\n  update: true\n  refresh: never")
    assert res.returncode != 0
    assert "not in the compatibility manifest" in res.stdout + res.stderr
