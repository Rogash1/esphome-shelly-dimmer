"""Configuration tests for the model selection (Dimmer 1, Dimmer 2, Gen3, Gen4, Gen4 US).

Uses the real ESPHome validator and code generator, like test_config.py.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from test_config import COMPONENTS, VALID, generate as generate_d2, run

PLATFORMS = {
    "esp8266": "esp8266:\n  board: esp01_1m\n",
    "esp32c3": "esp32:\n  board: esp32-c3-devkitm-1\n  variant: esp32c3\n  framework:\n    type: esp-idf\n",
    "esp32c6": "esp32:\n  board: esp32-c6-devkitc-1\n  variant: esp32c6\n  framework:\n    type: esp-idf\n",
    "esp32": "esp32:\n  board: esp32dev\n  framework:\n    type: esp-idf\n",
}
UART = {
    "esp8266": "uart:\n  tx_pin: 1\n  rx_pin: 3\n  baud_rate: {baud}\n",
    "esp32": "uart:\n  tx_pin: 10\n  rx_pin: 1\n  baud_rate: {baud}\n",
}


def write(tmp_path: Path, platform: str, body: str, baud: int, name: str = "shd-model-test") -> Path:
    text = f"esphome:\n  name: {name}\n" + PLATFORMS[platform]
    text += "logger:\n  baud_rate: 0\n" if platform == "esp8266" else "logger:\n"
    text += UART["esp8266" if platform == "esp8266" else "esp32"].format(baud=baud)
    text += (
        "external_components:\n  - source:\n      type: local\n"
        f'      path: "{COMPONENTS.as_posix()}"\n    components: [shelly_dimmer]\n'
        "light:\n  - platform: shelly_dimmer\n    name: Dimmer\n"
    )
    text += "".join(f"    {line}\n" for line in body.strip("\n").splitlines())
    path = tmp_path / f"{name}.yaml"
    path.write_text(text)
    return path


def check(tmp_path: Path, platform: str, body: str, baud: int):
    return run(["config", str(write(tmp_path, platform, body, baud))], tmp_path)


def generate(tmp_path: Path, platform: str, body: str, baud: int) -> str:
    res = run(["compile", "--only-generate", str(write(tmp_path, platform, body, baud))], tmp_path)
    assert res.returncode == 0, res.stdout + res.stderr
    return next((tmp_path / ".esphome" / "build").glob("*/src/main.cpp")).read_text()


STES_FULL = """
min_brightness: 10
max_brightness: 990
brightness_transform: !lambda return x * x;
coprocessor_transition: 1500ms
coprocessor_gamma: 2.0
power:
  name: Power
voltage:
  name: Voltage
current:
  name: Current
overtemperature:
  name: Overtemperature
protection_latch:
  name: Protection latch
undervoltage:
  name: Undervoltage
uncalibrated:
  name: Uncalibrated
calibrating:
  name: Calibrating
no_sync:
  name: No sync
no_load:
  name: No load
"""

# (platform, baud, body)
VALID_MODELS = {
    "dimmer2_explicit": ("esp8266", 115200, "model: dimmer2\nfirmware: stock"),
    "dimmer2_case": ("esp8266", 115200, "model: Dimmer2\nfirmware: stock"),
    "dimmer1_minimal": ("esp8266", 115200, "model: dimmer1"),
    "dimmer1_full": (
        "esp8266",
        115200,
        """
model: dimmer1
firmware: stock
leading_edge: true
min_brightness: 50
max_brightness: 950
brightness_transform: !lambda return x;
stock_power_calibration:
  k_pulse: 2000000
power:
  name: Power
power_raw:
  name: Pulses
load_error:
  name: Load error
""",
    ),
    "gen3_minimal": ("esp32c3", 57600, "model: dimmer_gen3"),
    "gen3_full": ("esp32c3", 57600, "model: dimmer_gen3\n" + STES_FULL),
    "gen4_minimal": ("esp32c6", 57600, "model: dimmer_gen4"),
    "gen4_us_full": ("esp32c6", 57600, "model: dimmer_gen4_us\n" + STES_FULL),
    "gen3_firmware_stock": ("esp32c3", 57600, "model: dimmer_gen3\nfirmware: stock"),
}


@pytest.mark.parametrize("name", sorted(VALID_MODELS))
def test_valid_models(tmp_path: Path, name: str) -> None:
    platform, baud, body = VALID_MODELS[name]
    res = check(tmp_path, platform, body, baud)
    assert res.returncode == 0, res.stdout + res.stderr


INVALID_MODELS = {
    "unknown_model": ("esp8266", 115200, "model: dimmer9", "Unknown value"),
    "pro_1pm": ("esp32", 115200, "model: pro_dimmer_1pm", "no dimmer coprocessor"),
    "pro_2pm": ("esp32", 115200, "model: pro_dimmer_2pm", "no dimmer coprocessor"),
    "gen3_on_esp8266": ("esp8266", 57600, "model: dimmer_gen3", "runs on an ESP32"),
    "gen3_on_c6": ("esp32c6", 57600, "model: dimmer_gen3", "uses an ESP32C3"),
    "gen4_on_c3": ("esp32c3", 57600, "model: dimmer_gen4", "uses an ESP32C6"),
    "gen4_us_on_c3": ("esp32c3", 57600, "model: dimmer_gen4_us", "uses an ESP32C6"),
    "gen3_wrong_baud": ("esp32c3", 115200, "model: dimmer_gen3", "57600"),
    "dimmer2_on_esp32": ("esp32c3", 115200, "model: dimmer2", "runs on an ESP8266"),
    "dimmer1_on_esp32": ("esp32c3", 115200, "model: dimmer1", "runs on an ESP8266"),
    "dimmer1_wrong_baud": ("esp8266", 57600, "model: dimmer1", "115200"),
    "dimmer1_update": ("esp8266", 115200, "model: dimmer1\nfirmware:\n  update: true", "not supported"),
    "dimmer1_replacement": ("esp8266", 115200, "model: dimmer1\nfirmware: replacement", "Unknown value"),
    "dimmer1_other_version": ("esp8266", 115200, "model: dimmer1\nfirmware:\n  version: '3.111'", "Unknown value"),
    "dimmer1_voltage_sensor": ("esp8266", 115200, "model: dimmer1\nvoltage:\n  name: V", "is an invalid option"),
    "gen3_update": ("esp32c3", 57600, "model: dimmer_gen3\nfirmware:\n  update: true", "not supported"),
    "gen3_replacement": ("esp32c3", 57600, "model: dimmer_gen3\nfirmware: replacement", "Only the stock"),
    "gen3_level_range": ("esp32c3", 57600, "model: dimmer_gen3\nmax_brightness: 1001", "1000"),
    "gen3_transition_long": ("esp32c3", 57600, "model: dimmer_gen3\ncoprocessor_transition: 300s", "200"),
    "gen3_gamma_range": ("esp32c3", 57600, "model: dimmer_gen3\ncoprocessor_gamma: 5", "4.0"),
    "gen3_d2_only_option": ("esp32c3", 57600, "model: dimmer_gen3\nleading_edge: true", "is an invalid option"),
}


@pytest.mark.parametrize("name", sorted(INVALID_MODELS))
def test_invalid_models(tmp_path: Path, name: str) -> None:
    platform, baud, body, message = INVALID_MODELS[name]
    res = check(tmp_path, platform, body, baud)
    assert res.returncode != 0, res.stdout
    assert message in res.stdout + res.stderr


def test_codegen_dimmer2_default_unchanged(tmp_path: Path) -> None:
    """Without `model` the generated code is exactly that of component 1.0.0 (no set_model)."""
    main = generate_d2(tmp_path, VALID["stock_full"])
    assert "set_model" not in main
    assert "ShellyStesDimmer" not in main


def test_codegen_dimmer1(tmp_path: Path) -> None:
    platform, baud, body = VALID_MODELS["dimmer1_full"]
    main = generate(tmp_path, platform, body, baud)
    assert "set_model(shelly_dimmer::proto::Model::DIMMER_1)" in main
    assert "set_firmware_type(shelly_dimmer::proto::FirmwareType::STOCK)" in main
    assert "set_update(false)" in main
    assert "set_d1_k_pulse(2000000)" in main
    assert "set_leading_edge(true)" in main
    assert "set_load_error_binary_sensor" in main
    assert "set_brightness_transform" in main
    defines = next((tmp_path / ".esphome" / "build").glob("*/src/esphome/core/defines.h")).read_text()
    assert "USE_SHD_FIRMWARE_MAJOR_VERSION 2" in defines
    assert "USE_SHD_FIRMWARE_MINOR_VERSION 58" in defines
    assert "USE_SHD_FIRMWARE_DATA" not in defines


@pytest.mark.parametrize(
    "name,model",
    [("gen3_full", "GEN3"), ("gen4_us_full", "GEN4_US")],
)
def test_codegen_stes(tmp_path: Path, name: str, model: str) -> None:
    platform, baud, body = VALID_MODELS[name]
    main = generate(tmp_path, platform, body, baud)
    assert "shelly_dimmer::ShellyStesDimmer();" in main
    assert f"set_model(shelly_dimmer::proto::Model::{model})" in main
    assert "set_coprocessor_transition(15)" in main
    assert "set_coprocessor_gamma(2.0f)" in main
    assert "set_min_brightness(10)" in main
    assert "set_max_brightness(990)" in main
    assert "set_brightness_transform" in main
    for key in ("power", "voltage", "current"):
        assert f"set_{key}_sensor" in main
    for key in (
        "overtemperature",
        "protection_latch",
        "undervoltage",
        "uncalibrated",
        "calibrating",
        "no_sync",
        "no_load",
    ):
        assert f"set_{key}_binary_sensor" in main
    # The default pins of Shelly's board.
    assert "esp32::ESP32InternalGPIOPin" in main
