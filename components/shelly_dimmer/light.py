import hashlib
import json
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
DEPENDENCIES = ["uart"]

shelly_dimmer_ns = cg.esphome_ns.namespace("shelly_dimmer")
ShellyDimmer = shelly_dimmer_ns.class_(
    "ShellyDimmer", light.LightOutput, cg.PollingComponent, uart.UARTDevice
)
ShellyStesDimmer = shelly_dimmer_ns.class_(
    "ShellyStesDimmer", light.LightOutput, cg.PollingComponent, uart.UARTDevice
)
proto_ns = shelly_dimmer_ns.namespace("proto")
Protocol = proto_ns.enum("Protocol", is_class=True)
FirmwareType = proto_ns.enum("FirmwareType", is_class=True)
Model = proto_ns.enum("Model", is_class=True)

CONF_MODEL = "model"
MODEL_DIMMER2 = "dimmer2"
MODEL_DIMMER1 = "dimmer1"
MODEL_GEN3 = "dimmer_gen3"
MODEL_GEN4 = "dimmer_gen4"
MODEL_GEN4_US = "dimmer_gen4_us"
MODEL_PRO_1PM = "pro_dimmer_1pm"
MODEL_PRO_2PM = "pro_dimmer_2pm"
MODELS = {
    MODEL_DIMMER2: Model.DIMMER_2,
    MODEL_DIMMER1: Model.DIMMER_1,
    MODEL_GEN3: Model.GEN3,
    MODEL_GEN4: Model.GEN4,
    MODEL_GEN4_US: Model.GEN4_US,
}
STES_MODELS = (MODEL_GEN3, MODEL_GEN4, MODEL_GEN4_US)
# ESP32 variant of each STES model (Shelly's packages: DimmerG3 esp32c3, DimmerG4/G4US esp32c6).
STES_VARIANTS = {
    MODEL_GEN3: "ESP32C3",
    MODEL_GEN4: "ESP32C6",
    MODEL_GEN4_US: "ESP32C6",
}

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
CONF_OVERCURRENT = "overcurrent"  # deprecated alias of protection_fault
CONF_PROTECTION_FAULT = "protection_fault"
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

# --------------------------------------------------------------------------
# Coprocessor firmware compatibility manifest (single source of truth; the C++ allowlist
# compat_generated.h is generated from the same file by tools/gen_compat.py).
# --------------------------------------------------------------------------

MANIFEST = json.loads((Path(__file__).parent / "firmware_manifest.json").read_text())


def manifest_entries(model: str, protocol: str | None = None) -> list[dict]:
    return [
        e
        for e in MANIFEST["coprocessor_firmware"]
        if model in e["models"] and (protocol is None or e["protocol"] == protocol)
    ]


def _image(entry: dict, image_type: str) -> dict:
    return next(i for i in entry["images"] if i["type"] == image_type)


def supported_versions(model: str) -> str:
    return ", ".join(f"{e['version']} ({e['protocol']})" for e in manifest_entries(model))


# Stock STM32 firmware of the Dimmer 2 (stm.bin in Shelly SHDM-2 firmware 1.14.0).  It is not
# redistributed.  The reconstructed firmware is accepted for flashing only when it is
# byte-identical to this image; any other build is refused as not validated.
_D2_STOCK = manifest_entries("dimmer2", "shelly-stock")[0]
STOCK_FIRMWARE_VERSION = _D2_STOCK["version"]
STOCK_FIRMWARE_SHA256 = _image(_D2_STOCK, "stock")["sha256"]
STOCK_FIRMWARE_SIZE = _D2_STOCK["size"]

# Simple `firmware:` values naming a type.
FIRMWARE_ALIASES = {
    TYPE_STOCK: {CONF_TYPE: TYPE_STOCK, CONF_VERSION: STOCK_FIRMWARE_VERSION},
    TYPE_RECONSTRUCTED: {
        CONF_TYPE: TYPE_RECONSTRUCTED,
        CONF_VERSION: STOCK_FIRMWARE_VERSION,
    },
}

# Supported replacement firmware releases of the Dimmer 2 (jamesturton/shelly-dimmer-stm32, GPLv3).
KNOWN_FIRMWARE = {
    e["version"]: (_image(e, "replacement")["url"], _image(e, "replacement")["sha256"])
    for e in manifest_entries("dimmer2", "shelly-replacement")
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
        known = KNOWN_FIRMWARE.get(config[CONF_VERSION])
        if known is None:
            # Only coprocessor firmware listed in the compatibility manifest is supported, with or
            # without update; an unknown version is never flashed or driven.
            raise cv.Invalid(
                f"Coprocessor firmware {config[CONF_VERSION]} is unknown: it is not in the compatibility "
                f"manifest for dimmer2 (supported: {supported_versions('dimmer2')})"
            )
        url, manifest_sha = known
        sha = config.get(CONF_SHA256, manifest_sha).lower()
        if sha != manifest_sha:
            raise cv.Invalid(
                f"Firmware {config[CONF_VERSION]} must be the image listed in the compatibility manifest "
                f"(SHA-256 {manifest_sha}); other images are refused"
            )
        config[CONF_SHA256] = manifest_sha
        if CONF_URL not in config and CONF_PATH not in config:
            config[CONF_URL] = url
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


# Dimmer 2: exactly the schema of component 1.0.0 (default model, backward compatible).
DIMMER2_SCHEMA = (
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
            # Stock firmware: protection latches of the STM32.  Bit 4 (ADC peak limit) is not
            # hardware-verified as over-current, hence the generic name; 'overcurrent' is the
            # deprecated key of component 1.0.0.
            cv.Exclusive(CONF_PROTECTION_FAULT, "protection_fault"): binary_sensor.binary_sensor_schema(
                device_class=DEVICE_CLASS_PROBLEM,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            cv.Exclusive(CONF_OVERCURRENT, "protection_fault"): binary_sensor.binary_sensor_schema(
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

# --------------------------------------------------------------------------
# Dimmer 1 (stock STM32 firmware 2.58 only; never flashed)
# --------------------------------------------------------------------------

D1_FIRMWARE_VERSION = manifest_entries("dimmer1")[0]["version"]
CONF_K_PULSE = "k_pulse"
CONF_LOAD_ERROR = "load_error"
D1_DEFAULT_K_PULSE = 1925000


def _d1_firmware(value: Any) -> ConfigType:
    if isinstance(value, str):
        value = {CONF_TYPE: value}
    value = cv.Schema(
        {
            cv.Optional(CONF_TYPE, default=TYPE_STOCK): cv.one_of(TYPE_STOCK, lower=True),
            cv.Optional(CONF_VERSION, default=D1_FIRMWARE_VERSION): cv.one_of(
                D1_FIRMWARE_VERSION
            ),
            cv.Optional(CONF_UPDATE, default=False): cv.boolean,
        }
    )(value)
    if value[CONF_UPDATE]:
        raise cv.Invalid(
            "Flashing the Dimmer 1 STM32 is not supported; its stock firmware (2.58) is always kept"
        )
    return value


DIMMER1_SCHEMA = (
    light.BRIGHTNESS_ONLY_LIGHT_SCHEMA.extend(
        {
            cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(ShellyDimmer),
            cv.Optional(CONF_FIRMWARE, default=TYPE_STOCK): _d1_firmware,
            cv.Optional(CONF_PROTOCOL, default="auto"): cv.one_of(
                "auto", "stock", lower=True
            ),
            # power_W = k_pulse / pulse period; Shelly's default factor is 1925000.
            cv.Optional(CONF_STOCK_POWER_CALIBRATION, default={}): cv.Schema(
                {
                    cv.Optional(CONF_K_PULSE, default=D1_DEFAULT_K_PULSE): cv.int_range(
                        min=1, max=1_000_000_000
                    ),
                }
            ),
            cv.Optional(CONF_NRST_PIN, default="GPIO5"): pins.gpio_output_pin_schema,
            cv.Optional(CONF_BOOT0_PIN, default="GPIO4"): pins.gpio_output_pin_schema,
            cv.Optional(CONF_LEADING_EDGE, default=False): cv.boolean,
            cv.Optional(CONF_WARMUP_BRIGHTNESS, default=100): cv.uint16_t,
            cv.Optional(CONF_BRIGHTNESS_TRANSFORM): cv.returning_lambda,
            cv.Optional(CONF_MIN_BRIGHTNESS, default=0): cv.uint16_t,
            cv.Optional(CONF_MAX_BRIGHTNESS, default=1000): cv.uint16_t,
            cv.Optional(CONF_POWER): sensor.sensor_schema(
                kind=sensor.POWER, accuracy_decimals=1
            ),
            # Pulse period of the metering IC (no unit).
            cv.Optional(CONF_POWER_RAW): sensor.sensor_schema(
                accuracy_decimals=0,
                state_class=STATE_CLASS_MEASUREMENT,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            cv.Optional(CONF_LOAD_ERROR): binary_sensor.binary_sensor_schema(
                device_class=DEVICE_CLASS_PROBLEM,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            cv.Optional(CONF_GAMMA_CORRECT, default=1.0): cv.positive_float,
        }
    ).extend(cv.polling_component_schema("10s"))
    .extend(uart.UART_DEVICE_SCHEMA)
)

# --------------------------------------------------------------------------
# Dimmer Gen3 / Gen4 / Gen4 US (STES protocol, stock coprocessor firmware only)
# --------------------------------------------------------------------------

CONF_COPROCESSOR_TRANSITION = "coprocessor_transition"
CONF_COPROCESSOR_GAMMA = "coprocessor_gamma"
CONF_OVERTEMPERATURE = "overtemperature"
CONF_PROTECTION_LATCH = "protection_latch"
CONF_UNDERVOLTAGE = "undervoltage"
CONF_UNCALIBRATED = "uncalibrated"
CONF_CALIBRATING = "calibrating"
CONF_NO_SYNC = "no_sync"
CONF_NO_LOAD = "no_load"
STES_BINARY_SENSORS = (
    CONF_OVERTEMPERATURE,
    CONF_PROTECTION_LATCH,
    CONF_UNDERVOLTAGE,
    CONF_UNCALIBRATED,
    CONF_CALIBRATING,
    CONF_NO_SYNC,
    CONF_NO_LOAD,
)


def _stes_firmware(value: Any) -> str:
    if isinstance(value, dict):
        if cv.boolean(value.get(CONF_UPDATE, False)):
            raise cv.Invalid(
                "Flashing the Gen3/Gen4 coprocessor is not supported; its stock firmware is always kept"
            )
        value = value.get(CONF_TYPE, TYPE_STOCK)
    value = cv.string(value).lower()
    if value != TYPE_STOCK:
        raise cv.Invalid(
            f"Only the stock coprocessor firmware is supported on this model, not '{value}'"
        )
    return value


def _problem_sensor():
    return binary_sensor.binary_sensor_schema(
        device_class=DEVICE_CLASS_PROBLEM,
        entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
    )


STES_SCHEMA = (
    light.BRIGHTNESS_ONLY_LIGHT_SCHEMA.extend(
        {
            cv.GenerateID(CONF_OUTPUT_ID): cv.declare_id(ShellyStesDimmer),
            cv.Optional(CONF_FIRMWARE, default=TYPE_STOCK): _stes_firmware,
            # Pins of Shelly's Gen3/Gen4 board (from Shelly's firmware: NRST GPIO4, BOOT0 GPIO5).
            cv.Optional(CONF_NRST_PIN, default="GPIO4"): pins.gpio_output_pin_schema,
            cv.Optional(CONF_BOOT0_PIN, default="GPIO5"): pins.gpio_output_pin_schema,
            cv.Optional(CONF_BRIGHTNESS_TRANSFORM): cv.returning_lambda,
            cv.Optional(CONF_MIN_BRIGHTNESS, default=0): cv.int_range(min=0, max=1000),
            cv.Optional(CONF_MAX_BRIGHTNESS, default=1000): cv.int_range(min=0, max=1000),
            # Ramp the coprocessor applies to each level change (0.1 s steps, 0.1..200 s).
            cv.Optional(
                CONF_COPROCESSOR_TRANSITION, default="100ms"
            ): cv.All(
                cv.positive_time_period_milliseconds,
                cv.Range(
                    min=cv.TimePeriod(milliseconds=100),
                    max=cv.TimePeriod(seconds=200),
                ),
            ),
            cv.Optional(CONF_COPROCESSOR_GAMMA, default=1.0): cv.float_range(
                min=0.4, max=4.0
            ),
            cv.Optional(CONF_POWER): sensor.sensor_schema(
                kind=sensor.POWER, accuracy_decimals=1
            ),
            cv.Optional(CONF_VOLTAGE): sensor.sensor_schema(
                kind=sensor.VOLTAGE, accuracy_decimals=0
            ),
            cv.Optional(CONF_CURRENT): sensor.sensor_schema(
                kind=sensor.CURRENT, accuracy_decimals=3
            ),
            **{cv.Optional(key): _problem_sensor() for key in STES_BINARY_SENSORS},
            cv.Optional(CONF_GAMMA_CORRECT, default=1.0): cv.positive_float,
        }
    )
    .extend(cv.polling_component_schema("5s"))
    .extend(uart.UART_DEVICE_SCHEMA)
)


def _unsupported_pro(value: Any) -> Any:
    raise cv.Invalid(
        "The Shelly Pro Dimmer 1PM/2PM has no dimmer coprocessor (the ESP32 drives the outputs "
        "and an ADE7953 measures power); it is not supported by this component yet"
    )


CONFIG_SCHEMA = cv.typed_schema(
    {
        MODEL_DIMMER2: DIMMER2_SCHEMA,
        MODEL_DIMMER1: DIMMER1_SCHEMA,
        MODEL_GEN3: STES_SCHEMA,
        MODEL_GEN4: STES_SCHEMA,
        MODEL_GEN4_US: STES_SCHEMA,
        MODEL_PRO_1PM: _unsupported_pro,
        MODEL_PRO_2PM: _unsupported_pro,
    },
    key=CONF_MODEL,
    default_type=MODEL_DIMMER2,
    lower=True,
)

_ESP8266_UART = uart.final_validate_device_schema(
    "shelly_dimmer",
    baud_rate=115200,
    require_rx=True,
    require_tx=True,
    data_bits=8,
    stop_bits=1,
)
_STES_UART = uart.final_validate_device_schema(
    "shelly_dimmer",
    baud_rate=57600,
    require_rx=True,
    require_tx=True,
    data_bits=8,
    stop_bits=1,
)


def FINAL_VALIDATE_SCHEMA(config: ConfigType) -> ConfigType:
    model = config[CONF_MODEL]
    if model in STES_MODELS:
        if not CORE.is_esp32:
            raise cv.Invalid(f"Model '{model}' runs on an ESP32 ({STES_VARIANTS[model]})")
        from esphome.components.esp32 import get_esp32_variant

        if (variant := get_esp32_variant()) != STES_VARIANTS[model]:
            raise cv.Invalid(
                f"Model '{model}' uses an {STES_VARIANTS[model]}, but the configuration is for {variant}"
            )
        return _STES_UART(config)
    if not CORE.is_esp8266:
        raise cv.Invalid(f"Model '{model}' runs on an ESP8266")
    return _ESP8266_UART(config)


async def to_code(config: ConfigType) -> None:
    model = config[CONF_MODEL]
    if model in STES_MODELS:
        await _stes_to_code(config)
        return
    if model == MODEL_DIMMER1:
        await _dimmer1_to_code(config)
        return
    await _dimmer2_to_code(config)


async def _register(config: ConfigType):
    var = cg.new_Pvariable(config[CONF_OUTPUT_ID])
    await cg.register_component(var, config)
    config.pop(CONF_UPDATE_INTERVAL)  # does not apply to the light component
    await light.register_light(var, config)
    await uart.register_uart_device(var, config)
    await cg.add_pin(var.set_nrst_pin, config[CONF_NRST_PIN])
    await cg.add_pin(var.set_boot0_pin, config[CONF_BOOT0_PIN])
    if CONF_BRIGHTNESS_TRANSFORM in config:
        lam = await cg.process_lambda(
            config[CONF_BRIGHTNESS_TRANSFORM],
            [(cg.float_, "x")],
            return_type=cg.optional.template(cg.float_),
        )
        cg.add(var.set_brightness_transform(lam))
    cg.add(var.set_min_brightness(config[CONF_MIN_BRIGHTNESS]))
    cg.add(var.set_max_brightness(config[CONF_MAX_BRIGHTNESS]))
    return var


async def _stes_to_code(config: ConfigType) -> None:
    var = await _register(config)
    cg.add(var.set_model(MODELS[config[CONF_MODEL]]))
    cg.add(
        var.set_coprocessor_transition(
            config[CONF_COPROCESSOR_TRANSITION].total_milliseconds // 100
        )
    )
    cg.add(var.set_coprocessor_gamma(config[CONF_COPROCESSOR_GAMMA]))
    for key in (CONF_POWER, CONF_VOLTAGE, CONF_CURRENT):
        if key in config:
            sens = await sensor.new_sensor(config[key])
            cg.add(getattr(var, f"set_{key}_sensor")(sens))
    for key in STES_BINARY_SENSORS:
        if key in config:
            bs = await binary_sensor.new_binary_sensor(config[key])
            cg.add(getattr(var, f"set_{key}_binary_sensor")(bs))


async def _dimmer1_to_code(config: ConfigType) -> None:
    major, minor = parse_firmware_version(D1_FIRMWARE_VERSION)
    cg.add_define("USE_SHD_FIRMWARE_MAJOR_VERSION", major)
    cg.add_define("USE_SHD_FIRMWARE_MINOR_VERSION", minor)
    var = await _register(config)
    cg.add(var.set_model(Model.DIMMER_1))
    cg.add(var.set_firmware_type(FirmwareType.STOCK))
    cg.add(var.set_update(False))
    cg.add(var.set_replace_stock_firmware(False))
    cg.add(var.set_protocol(PROTOCOLS[config[CONF_PROTOCOL]]))
    cg.add(var.set_d1_k_pulse(config[CONF_STOCK_POWER_CALIBRATION][CONF_K_PULSE]))
    cg.add(var.set_leading_edge(config[CONF_LEADING_EDGE]))
    cg.add(var.set_warmup_brightness(config[CONF_WARMUP_BRIGHTNESS]))
    for key in (CONF_POWER, CONF_POWER_RAW):
        if key in config:
            sens = await sensor.new_sensor(config[key])
            cg.add(getattr(var, f"set_{key}_sensor")(sens))
    if CONF_LOAD_ERROR in config:
        bs = await binary_sensor.new_binary_sensor(config[CONF_LOAD_ERROR])
        cg.add(var.set_load_error_binary_sensor(bs))


async def _dimmer2_to_code(config: ConfigType) -> None:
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

    for key, setter in [
        (CONF_PROTECTION_FAULT, "set_protection_fault_binary_sensor"),
        (CONF_OVERCURRENT, "set_protection_fault_binary_sensor"),
        (CONF_MAINS_FAULT, "set_mains_fault_binary_sensor"),
    ]:
        if key not in config:
            continue
        bs = await binary_sensor.new_binary_sensor(config[key])
        cg.add(getattr(var, setter)(bs))
