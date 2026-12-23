import hashlib
from pathlib import Path
import re
from typing import Any

from esphome import external_files, pins
import esphome.codegen as cg
from esphome.components import binary_sensor, light, sensor, uart
from esphome.components.const import CONF_FIRMWARE, CONF_SHA256
import esphome.config_validation as cv
from esphome.const import (
    CONF_CURRENT,
    CONF_GAMMA_CORRECT,
    CONF_MAX_BRIGHTNESS,
    CONF_MIN_BRIGHTNESS,
    CONF_OUTPUT_ID,
    CONF_PATH,
    CONF_POWER,
    CONF_TYPE,
    CONF_UPDATE_INTERVAL,
    CONF_URL,
    CONF_VERSION,
    CONF_VOLTAGE,
    DEVICE_CLASS_PROBLEM,
    ENTITY_CATEGORY_DIAGNOSTIC,
    STATE_CLASS_MEASUREMENT,
)
from esphome.core import CORE, HexInt
from esphome.external_files import RemoteFile
from esphome.types import ConfigType

DOMAIN = "shelly_dimmer"
AUTO_LOAD = ["sensor", "binary_sensor"]
DEPENDENCIES = ["uart", "esp8266"]

shelly_dimmer_ns = cg.esphome_ns.namespace("shelly_dimmer")
ShellyDimmer = shelly_dimmer_ns.class_(
    "ShellyDimmer", light.LightOutput, cg.PollingComponent, uart.UARTDevice
)
proto_ns = shelly_dimmer_ns.namespace("proto")
Protocol = proto_ns.enum("Protocol", is_class=True)
FirmwareType = proto_ns.enum("FirmwareType", is_class=True)

CONF_UPDATE = "update"

CONF_LEADING_EDGE = "leading_edge"
CONF_WARMUP_BRIGHTNESS = "warmup_brightness"
CONF_BRIGHTNESS_TRANSFORM = "brightness_transform"
CONF_PROTOCOL = "protocol"
CONF_REPLACE_STOCK_FIRMWARE = "replace_stock_firmware"
CONF_STOCK_POWER_CALIBRATION = "stock_power_calibration"
CONF_K_APPARENT = "k_apparent"
CONF_CORR60HZ = "corr60hz"
CONF_BYPASS = "bypass"
CONF_POWER_RAW = "power_raw"
CONF_OVERCURRENT = "overcurrent"
CONF_MAINS_FAULT = "mains_fault"
# CONF_WARMUP_TIME = "warmup_time"


CONF_NRST_PIN = "nrst_pin"
CONF_BOOT0_PIN = "boot0_pin"

TYPE_REPLACEMENT = "replacement"
TYPE_STOCK = "stock"
TYPE_RECONSTRUCTED = "reconstructed"
FIRMWARE_TYPES = {
    TYPE_REPLACEMENT: FirmwareType.REPLACEMENT,
    TYPE_STOCK: FirmwareType.STOCK,
    TYPE_RECONSTRUCTED: FirmwareType.RECONSTRUCTED,
}
PROTOCOLS = {
    "auto": Protocol.UNKNOWN,
    "replacement": Protocol.REPLACEMENT,
    "stock": Protocol.STOCK,
}

# Stock STM32 firmware: stm.bin in Shelly SHDM-2 firmware 1.14.0 (see firmware_manifest.json).
# It is not redistributed.  The reconstructed firmware is accepted for flashing only when it
# is byte-identical to this image; any other build is refused as not validated.
STOCK_FIRMWARE_VERSION = "3.111"
STOCK_FIRMWARE_SHA256 = (
    "2857249f84ac13ff46057a69ed1945a5750514203aa101e9b0e666f986a128d5"
)
STOCK_FIRMWARE_SIZE = 38528

# Simple `firmware:` values naming a type.
FIRMWARE_ALIASES = {
    TYPE_STOCK: {CONF_TYPE: TYPE_STOCK, CONF_VERSION: STOCK_FIRMWARE_VERSION},
    TYPE_RECONSTRUCTED: {
        CONF_TYPE: TYPE_RECONSTRUCTED,
        CONF_VERSION: STOCK_FIRMWARE_VERSION,
    },
}

# Replacement firmware releases (jamesturton/shelly-dimmer-stm32, GPLv3).
KNOWN_FIRMWARE = {
    "51.5": (
        "https://github.com/jamesturton/shelly-dimmer-stm32/releases/download/v51.5/shelly-dimmer-stm32_v51.5.bin",
        "553fc1d78ed113227af7683eaa9c26189a961c4ea9a48000fb5aa8f8ac5d7b60",
    ),
    "51.6": (
        "https://github.com/jamesturton/shelly-dimmer-stm32/releases/download/v51.6/shelly-dimmer-stm32_v51.6.bin",
        "eda483e111c914723a33f5088f1397d5c0b19333db4a88dc965636b976c16c36",
    ),
    "51.7": (
        "https://github.com/jamesturton/shelly-dimmer-stm32/releases/download/v51.7/shelly-dimmer-stm32_v51.7.bin",
        "7a20f1c967c469917368a79bc56498009045237080408cef7190743e08031889",
    ),
}


def parse_firmware_version(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)", value)
    if match is None:
        raise ValueError(f"Not a valid version number {value}")
    major = int(match[1])
    minor = int(match[2])
    return major, minor


def _firmware_cache_path(name: str) -> Path:
    return external_files.compute_local_file_dir(DOMAIN) / f"{name}_fw_stm.bin"


def _firmware_path(url: str, sha: str | None) -> Path:
    """Cache path for a firmware blob: sha-keyed when verifiable, else
    URL-keyed. Shared by the validator and the prefetch hook."""
    return _firmware_cache_path(
        sha.lower() if sha else external_files.url_cache_key(url)
    )


def _check_hash(data: bytes, expected: str | None, source: str) -> None:
    if expected and (actual := hashlib.sha256(data).hexdigest()) != expected.lower():
        raise cv.Invalid(f"Hash mismatch for {source}: {actual} != {expected.lower()}")


def get_firmware(value: ConfigType) -> list[HexInt] | None:
    if not value[CONF_UPDATE]:
        return None

    expected = value.get(CONF_SHA256)

    if CONF_PATH in value:
        # Local image, e.g. a reconstruction build or a stock image extracted with
        # tools/extract_stock_firmware.py.
        path = Path(CORE.relative_config_path(value[CONF_PATH]))
        try:
            firmware_data = path.read_bytes()
        except OSError as e:
            raise cv.Invalid(f"Cannot read firmware file {path}: {e}") from e
        _check_hash(firmware_data, expected, str(path))
        return [HexInt(x) for x in firmware_data]

    url = value[CONF_URL]

    if expected:
        expected = expected.lower()
        path = _firmware_path(url, expected)
        if path.is_file():
            firmware_data = path.read_bytes()
            if hashlib.sha256(firmware_data).hexdigest() == expected:
                return [HexInt(x) for x in firmware_data]
            # A corrupted or foreign cache entry must never be trusted just
            # because the file exists; discard it and download again.
            path.unlink()
        firmware_data = external_files.download_content(url, path)
        if (actual := hashlib.sha256(firmware_data).hexdigest()) != expected:
            path.unlink(missing_ok=True)
            raise cv.Invalid(f"Hash mismatch for {url}: {actual} != {expected}")
    else:
        # No hash to verify the bytes, so an unrevalidated copy is an
        # error rather than a silent fallback.
        firmware_data = external_files.download_content(
            url,
            _firmware_path(url, None),
            allow_stale=False,
        )

    return [HexInt(x) for x in firmware_data]


def _extract_firmware_ref(entry: ConfigType) -> RemoteFile | None:
    firmware = entry.get(CONF_FIRMWARE)
    if not isinstance(firmware, dict):
        return None
    try:
        # cv.boolean, not truthiness: `update: "false"` is a valid False.
        if not cv.boolean(firmware.get(CONF_UPDATE, False)):
            return None
    except cv.Invalid:
        return None
    if CONF_PATH in firmware:
        return None
    url = firmware.get(CONF_URL)
    sha = firmware.get(CONF_SHA256)
    if url is None and (known := KNOWN_FIRMWARE.get(str(firmware.get(CONF_VERSION)))):
        url, sha = known
    if not isinstance(url, str):
        return None
    if sha is None and str(firmware.get(CONF_TYPE)) in (
        TYPE_STOCK,
        TYPE_RECONSTRUCTED,
    ):
        sha = STOCK_FIRMWARE_SHA256
    if sha is not None:
        # Reject anything but a well-formed hash; a raw string would
        # otherwise become a path component before validation runs.
        try:
            sha = validate_sha256(sha)
        except (cv.Invalid, ValueError, TypeError):
            return None
    path = _firmware_path(url, sha)
    if sha is not None and path.is_file():
        # Content-addressed and already on disk; get_firmware verifies it
        # by hash, so there is nothing to revalidate.
        return None
    # No hash means no stale copies, matching the validator's policy.
    return RemoteFile(url, path, allow_stale=sha is not None)


PREFETCH_FILES = external_files.single_stage_prefetch(_extract_firmware_ref)


def validate_sha256(value: Any) -> str:
    value = cv.string(value)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError(f"Not a valid SHA256 hex string: {value}")
    return value


def validate_version(value: str) -> str:
    value = cv.string(value)
    parse_firmware_version(value)
    return value


def expand_firmware_alias(value: Any) -> Any:
    """`firmware: stock` / `firmware: reconstructed` / `firmware: "51.6"`."""
    if isinstance(value, str) and (alias := FIRMWARE_ALIASES.get(value.lower())):
        return dict(alias)
    if not isinstance(value, dict):
        return {CONF_VERSION: value}
    return value


def validate_firmware(value: ConfigType) -> ConfigType:
    config = value.copy()
    major, _ = parse_firmware_version(config[CONF_VERSION])
    # Older configurations name only a version: 3.x is the stock firmware.
    fw_type = config.setdefault(
        CONF_TYPE, TYPE_STOCK if major == 3 else TYPE_REPLACEMENT
    )
    if CONF_URL in config and CONF_PATH in config:
        raise cv.Invalid(f"Use either '{CONF_URL}' or '{CONF_PATH}', not both")

    if fw_type in (TYPE_STOCK, TYPE_RECONSTRUCTED):
        if config[CONF_VERSION] != STOCK_FIRMWARE_VERSION:
            raise cv.Invalid(
                f"Firmware type '{fw_type}' is version {STOCK_FIRMWARE_VERSION}, not {config[CONF_VERSION]}"
            )
        sha = config.get(CONF_SHA256, STOCK_FIRMWARE_SHA256).lower()
        if sha != STOCK_FIRMWARE_SHA256:
            raise cv.Invalid(
                f"Firmware type '{fw_type}' must be byte-identical to the stock image "
                f"(SHA-256 {STOCK_FIRMWARE_SHA256}); other builds are not validated and are refused"
            )
        config[CONF_SHA256] = STOCK_FIRMWARE_SHA256
        if config[CONF_UPDATE] and CONF_URL not in config and CONF_PATH not in config:
            # Nothing is published: the image has to come from the user.
            raise cv.Invalid(
                f"Flashing firmware type '{fw_type}' needs a '{CONF_PATH}' (or '{CONF_URL}') to the image; "
                "build it from the reconstruction or extract it from the official Shelly firmware "
                "with tools/extract_stock_firmware.py"
            )
    else:
        if major == 3:
            raise cv.Invalid(
                f"Version {config[CONF_VERSION]} is the stock firmware; use 'type: {TYPE_STOCK}' or '{TYPE_RECONSTRUCTED}'"
            )
        if CONF_URL not in config and CONF_PATH not in config:
            if known := KNOWN_FIRMWARE.get(config[CONF_VERSION]):
                config[CONF_URL], config[CONF_SHA256] = known
            elif config[CONF_UPDATE]:
                raise cv.Invalid(
                    f"Firmware {config[CONF_VERSION]} is unknown, please specify an '{CONF_URL}' ..."
                )
    get_firmware(config)
    return config


FIRMWARE_SCHEMA = cv.All(
    expand_firmware_alias,
    cv.Schema(
        {
            cv.Optional(CONF_TYPE): cv.one_of(*FIRMWARE_TYPES, lower=True),
            cv.Required(CONF_VERSION): validate_version,
            cv.Optional(CONF_URL): cv.url,
            cv.Optional(CONF_PATH): cv.string,
            cv.Optional(CONF_SHA256): validate_sha256,
            cv.Optional(CONF_UPDATE, default=False): cv.boolean,
        }
    ),
    validate_firmware,
)

STOCK_POWER_CALIBRATION_SCHEMA = cv.Schema(
    {
        # Watts per 1e6 raw units; Shelly's per-device setting dimmer.k_apparent.
        # 0 = not calibrated yet: no power value is published.
        cv.Required(CONF_K_APPARENT): cv.int_range(min=0, max=100_000_000),
        # 60 Hz correction in 1/1000 (dimmer.corr60hz); needed for a power value at 60 Hz.
        cv.Optional(CONF_CORR60HZ, default=0): cv.int_range(min=0, max=100_000),
        cv.Optional(CONF_BYPASS, default=False): cv.boolean,
    }
)


def validate_protocol(config: ConfigType) -> ConfigType:
    protocol = config[CONF_PROTOCOL]
    fw = config[CONF_FIRMWARE]
    expected = TYPE_REPLACEMENT if fw[CONF_TYPE] == TYPE_REPLACEMENT else "stock"
    if protocol != "auto" and protocol != expected:
        raise cv.Invalid(
            f"'{CONF_PROTOCOL}: {protocol}' does not match firmware type '{fw[CONF_TYPE]}', "
            f"which uses the {expected} protocol"
        )
    if config[CONF_REPLACE_STOCK_FIRMWARE] and not (
        fw[CONF_UPDATE] and fw[CONF_TYPE] == TYPE_REPLACEMENT
    ):
        raise cv.Invalid(
            f"'{CONF_REPLACE_STOCK_FIRMWARE}' only applies to 'type: {TYPE_REPLACEMENT}' with 'update: true'"
        )
    return config


CONFIG_SCHEMA = (
    light.BRIGHTNESS_ONLY_LIGHT_SCHEMA.extend(
        {
            cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(ShellyDimmer),
            cv.Optional(CONF_FIRMWARE, default="51.6"): FIRMWARE_SCHEMA,
            # auto: identify the STM32 firmware with a poll at start-up.  A forced protocol
            # that the firmware does not speak blocks all commands.
            cv.Optional(CONF_PROTOCOL, default="auto"): cv.one_of(
                *PROTOCOLS, lower=True
            ),
            # The stock firmware is kept unless this is set.
            cv.Optional(CONF_REPLACE_STOCK_FIRMWARE, default=False): cv.boolean,
            cv.Optional(CONF_STOCK_POWER_CALIBRATION): STOCK_POWER_CALIBRATION_SCHEMA,
            cv.Optional(CONF_NRST_PIN, default="GPIO5"): pins.gpio_output_pin_schema,
            cv.Optional(CONF_BOOT0_PIN, default="GPIO4"): pins.gpio_output_pin_schema,
            cv.Optional(CONF_LEADING_EDGE, default=False): cv.boolean,
            cv.Optional(CONF_WARMUP_BRIGHTNESS, default=100): cv.uint16_t,
            # Optional user curve f(x) -> optional<float>, applied to the relative
            # brightness (0..1) before the min/max mapping.
            cv.Optional(CONF_BRIGHTNESS_TRANSFORM): cv.returning_lambda,
            # cv.Optional(CONF_WARMUP_TIME, default=20): cv.uint16_t,
            cv.Optional(CONF_MIN_BRIGHTNESS, default=0): cv.uint16_t,
            cv.Optional(CONF_MAX_BRIGHTNESS, default=1000): cv.uint16_t,
            cv.Optional(CONF_POWER): sensor.sensor_schema(
                kind=sensor.POWER, accuracy_decimals=1
            ),
            cv.Optional(CONF_VOLTAGE): sensor.sensor_schema(
                kind=sensor.VOLTAGE, accuracy_decimals=1
            ),
            cv.Optional(CONF_CURRENT): sensor.sensor_schema(
                kind=sensor.CURRENT, accuracy_decimals=2
            ),
            # Stock firmware: uncalibrated power estimate, no unit.
            cv.Optional(CONF_POWER_RAW): sensor.sensor_schema(
                accuracy_decimals=0,
                state_class=STATE_CLASS_MEASUREMENT,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            # Stock firmware: protection latches of the STM32.
            cv.Optional(CONF_OVERCURRENT): binary_sensor.binary_sensor_schema(
                device_class=DEVICE_CLASS_PROBLEM,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            cv.Optional(CONF_MAINS_FAULT): binary_sensor.binary_sensor_schema(
                device_class=DEVICE_CLASS_PROBLEM,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            # Change the default gamma_correct setting.
            cv.Optional(CONF_GAMMA_CORRECT, default=1.0): cv.positive_float,
        }
    )
    .extend(cv.polling_component_schema("10s"))
    .extend(uart.UART_DEVICE_SCHEMA)
    .add_extra(validate_protocol)
)

FINAL_VALIDATE_SCHEMA = uart.final_validate_device_schema(
    "shelly_dimmer",
    baud_rate=115200,
    require_rx=True,
    require_tx=True,
    data_bits=8,
    stop_bits=1,
)


async def to_code(config: ConfigType) -> None:
    fw = config[CONF_FIRMWARE]
    fw_hex = get_firmware(fw)
    fw_major, fw_minor = parse_firmware_version(fw[CONF_VERSION])

    if fw_hex is not None:
        cg.add_define("USE_SHD_FIRMWARE_DATA", fw_hex)
    cg.add_define("USE_SHD_FIRMWARE_MAJOR_VERSION", fw_major)
    cg.add_define("USE_SHD_FIRMWARE_MINOR_VERSION", fw_minor)

    var = cg.new_Pvariable(config[CONF_OUTPUT_ID])
    await cg.register_component(var, config)
    config.pop(
        CONF_UPDATE_INTERVAL
    )  # drop UPDATE_INTERVAL as it does not apply to the light component

    await light.register_light(var, config)
    await uart.register_uart_device(var, config)

    await cg.add_pin(var.set_nrst_pin, config[CONF_NRST_PIN])
    await cg.add_pin(var.set_boot0_pin, config[CONF_BOOT0_PIN])

    cg.add(var.set_firmware_type(FIRMWARE_TYPES[fw[CONF_TYPE]]))
    cg.add(var.set_update(fw[CONF_UPDATE]))
    cg.add(var.set_replace_stock_firmware(config[CONF_REPLACE_STOCK_FIRMWARE]))
    cg.add(var.set_protocol(PROTOCOLS[config[CONF_PROTOCOL]]))
    if cal := config.get(CONF_STOCK_POWER_CALIBRATION):
        cg.add(
            var.set_stock_power_calibration(
                cal[CONF_K_APPARENT], cal[CONF_CORR60HZ], cal[CONF_BYPASS]
            )
        )
    cg.add(var.set_leading_edge(config[CONF_LEADING_EDGE]))
    cg.add(var.set_warmup_brightness(config[CONF_WARMUP_BRIGHTNESS]))
    if CONF_BRIGHTNESS_TRANSFORM in config:
        lam = await cg.process_lambda(
            config[CONF_BRIGHTNESS_TRANSFORM],
            [(cg.float_, "x")],
            return_type=cg.optional.template(cg.float_),
        )
        cg.add(var.set_brightness_transform(lam))
    # cg.add(var.set_warmup_time(config[CONF_WARMUP_TIME]))
    cg.add(var.set_min_brightness(config[CONF_MIN_BRIGHTNESS]))
    cg.add(var.set_max_brightness(config[CONF_MAX_BRIGHTNESS]))

    for key in [CONF_POWER, CONF_VOLTAGE, CONF_CURRENT, CONF_POWER_RAW]:
        if key not in config:
            continue

        conf = config[key]
        sens = await sensor.new_sensor(conf)
        cg.add(getattr(var, f"set_{key}_sensor")(sens))

    for key in [CONF_OVERCURRENT, CONF_MAINS_FAULT]:
        if key not in config:
            continue
        bs = await binary_sensor.new_binary_sensor(config[key])
        cg.add(getattr(var, f"set_{key}_binary_sensor")(bs))
