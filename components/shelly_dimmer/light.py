import json
import logging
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
    CONF_REFRESH,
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
from esphome.types import ConfigType

from . import acquisition

DOMAIN = "shelly_dimmer"
_LOGGER = logging.getLogger(__name__)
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
    return ", ".join(
        f"{e['version']} ({e['protocol']})" for e in manifest_entries(model)
    )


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


# --------------------------------------------------------------------------
# Firmware acquisition (build time) -- see docs/FIRMWARE_ACQUISITION.md
# --------------------------------------------------------------------------

CONF_SOURCE = "source"
CONF_CHANNEL = "channel"
CONF_REPOSITORY = "repository"
CONF_RELEASE = "release"
CONF_ASSET = "asset"
ACQUISITION_KEYS = (
    CONF_SOURCE,
    CONF_CHANNEL,
    CONF_PATH,
    CONF_URL,
    CONF_REPOSITORY,
    CONF_RELEASE,
    CONF_ASSET,
)
REFRESH_NEVER = "never"
DEFAULT_REFRESH = 86400

# Images verified during validation, by SHA-256, for code generation in the same run.
_RESOLVED: dict[str, bytes] = {}


def _resolver(offline: bool) -> acquisition.Resolver:
    cache = acquisition.Cache(
        external_files.compute_local_file_dir(DOMAIN) / "firmware"
    )
    return acquisition.Resolver(
        MANIFEST, cache, acquisition.RequestsTransport(), offline=offline
    )


def _request(config: ConfigType, model: str) -> acquisition.Request:
    refresh = config.get(CONF_REFRESH, DEFAULT_REFRESH)
    path = config.get(CONF_PATH)
    return acquisition.Request(
        model=model,
        type=config[CONF_TYPE],
        source=config[CONF_SOURCE],
        version=config.get(CONF_VERSION, acquisition.LATEST),
        channel=config.get(CONF_CHANNEL, "stable"),
        path=Path(CORE.relative_config_path(path)) if path else None,
        url=config.get(CONF_URL),
        repository=config.get(CONF_REPOSITORY),
        release=config.get(CONF_RELEASE),
        asset=config.get(CONF_ASSET),
        sha256=config.get(CONF_SHA256),
        refresh=0 if refresh == REFRESH_NEVER else float(refresh),
    )


def acquire_firmware(config: ConfigType, model: str) -> acquisition.Resolved:
    """Obtain and verify the configured coprocessor image (only called with update: true)."""
    req = _request(config, model)
    resolver = _resolver(offline=config.get(CONF_REFRESH) == REFRESH_NEVER)
    try:
        res = resolver.resolve(req)
    except acquisition.AcquisitionError as e:
        raise cv.Invalid(f"Coprocessor firmware acquisition failed: {e}") from e
    _LOGGER.info(
        "Coprocessor firmware %s (%s, %s) from %s, SHA-256 %s",
        res.version,
        res.entry_id,
        "hardware-validated" if res.hardware_validated else "software-tested",
        res.origin,
        res.sha256,
    )
    _RESOLVED[res.sha256] = res.data
    return res


def get_firmware(value: ConfigType) -> list[HexInt] | None:
    """The verified image to embed, or None when nothing is flashed (update: false)."""
    if not value[CONF_UPDATE]:
        return None
    data = _RESOLVED.get(value[CONF_SHA256])
    if data is None:
        data = acquire_firmware(value, "dimmer2").data
    return [HexInt(x) for x in data]


def validate_sha256(value: Any) -> str:
    value = cv.string(value)
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError(f"Not a valid SHA256 hex string: {value}")
    return value.lower()


def validate_version(value: str) -> str:
    value = cv.string(value)
    if value.lower() == acquisition.LATEST:
        return acquisition.LATEST
    parse_firmware_version(value)
    return value


def validate_repository(value: Any) -> str:
    value = cv.string(value)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", value):
        raise cv.Invalid(f"repository must be 'owner/name', not {value!r}")
    return value


def validate_refresh(value: Any) -> Any:
    if isinstance(value, str) and value.lower() in (REFRESH_NEVER, "always"):
        return REFRESH_NEVER if value.lower() == REFRESH_NEVER else 0
    return cv.positive_time_period_seconds(value).total_seconds


def expand_firmware_alias(value: Any) -> Any:
    """`firmware: stock` / `firmware: reconstructed` / `firmware: "51.6"` / `firmware: latest`."""
    if isinstance(value, str) and (alias := FIRMWARE_ALIASES.get(value.lower())):
        return dict(alias)
    if not isinstance(value, dict):
        return {CONF_VERSION: value}
    return value


def _infer_source(config: ConfigType) -> str | None:
    if CONF_SOURCE in config:
        return config[CONF_SOURCE]
    if CONF_PATH in config:
        return "local"
    if CONF_URL in config:
        return "url"
    if any(k in config for k in (CONF_REPOSITORY, CONF_RELEASE, CONF_ASSET)):
        return "github"
    return {TYPE_STOCK: "shelly", TYPE_REPLACEMENT: "github"}.get(config[CONF_TYPE])


def validate_firmware(value: ConfigType) -> ConfigType:
    config = value.copy()
    version = config.setdefault(CONF_VERSION, acquisition.LATEST)
    if CONF_URL in config and CONF_PATH in config:
        raise cv.Invalid(f"Use either '{CONF_URL}' or '{CONF_PATH}', not both")
    if version == acquisition.LATEST:
        source_hint = config.get(CONF_SOURCE)
        fw_type = config.setdefault(
            CONF_TYPE, TYPE_STOCK if source_hint == "shelly" else TYPE_REPLACEMENT
        )
    else:
        major, _ = parse_firmware_version(version)
        # Older configurations name only a version: 3.x is the stock firmware.
        fw_type = config.setdefault(
            CONF_TYPE, TYPE_STOCK if major == 3 else TYPE_REPLACEMENT
        )

    if fw_type in (TYPE_STOCK, TYPE_RECONSTRUCTED):
        if version not in (acquisition.LATEST, STOCK_FIRMWARE_VERSION):
            raise cv.Invalid(
                f"Firmware type '{fw_type}' is version {STOCK_FIRMWARE_VERSION}, not {version}"
            )
        sha = config.get(CONF_SHA256, STOCK_FIRMWARE_SHA256)
        if sha != STOCK_FIRMWARE_SHA256:
            raise cv.Invalid(
                f"Firmware type '{fw_type}' must be byte-identical to the stock image "
                f"(SHA-256 {STOCK_FIRMWARE_SHA256}); other builds are not validated and are refused"
            )
    elif version != acquisition.LATEST:
        if parse_firmware_version(version)[0] == 3:
            raise cv.Invalid(
                f"Version {version} is the stock firmware; use 'type: {TYPE_STOCK}' or '{TYPE_RECONSTRUCTED}'"
            )
        known = KNOWN_FIRMWARE.get(version)
        if known is None:
            # Only coprocessor firmware listed in the compatibility manifest is supported, with
            # or without update; an unknown version is never flashed or driven.
            raise cv.Invalid(
                f"Coprocessor firmware {version} is unknown: it is not in the compatibility "
                f"manifest for dimmer2 (supported: {supported_versions('dimmer2')})"
            )
        if config.get(CONF_SHA256, known[1]) != known[1]:
            raise cv.Invalid(
                f"Firmware {version} must be the image listed in the compatibility manifest "
                f"(SHA-256 {known[1]}); other images are refused"
            )

    source = _infer_source(config)
    explicit = any(k in value for k in ACQUISITION_KEYS)
    if source is None:
        if config[CONF_UPDATE]:
            # The reconstructed firmware is not published as a binary: it comes from the user.
            raise cv.Invalid(
                f"Flashing firmware type '{fw_type}' needs a '{CONF_PATH}' (or '{CONF_URL}' / GitHub "
                "release) to the image; build it from the reconstruction"
            )
    else:
        config[CONF_SOURCE] = source
        if explicit or config[CONF_UPDATE]:
            try:
                acquisition.validate_request(
                    _request(config, "dimmer2"), acquisition.Manifest(MANIFEST)
                )
            except acquisition.AcquisitionError as e:
                raise cv.Invalid(str(e)) from e

    if config[CONF_UPDATE]:
        res = acquire_firmware(config, "dimmer2")
        config[CONF_VERSION] = res.version
        config[CONF_SHA256] = res.sha256
    else:
        # Nothing is downloaded, embedded or flashed.  `latest` names the newest supported
        # version for the runtime's informational "configured version" only.
        if version == acquisition.LATEST:
            config[CONF_VERSION] = max(
                (
                    e["version"]
                    for e in manifest_entries("dimmer2")
                    if any(i["type"] == fw_type for i in e["images"])
                ),
                key=parse_firmware_version,
            )
        if fw_type in (TYPE_STOCK, TYPE_RECONSTRUCTED):
            config[CONF_SHA256] = STOCK_FIRMWARE_SHA256
        else:
            config[CONF_SHA256] = KNOWN_FIRMWARE[config[CONF_VERSION]][1]
    return config


FIRMWARE_SCHEMA = cv.All(
    expand_firmware_alias,
    cv.Schema(
        {
            cv.Optional(CONF_TYPE): cv.one_of(*FIRMWARE_TYPES, lower=True),
            cv.Optional(CONF_SOURCE): cv.one_of(*acquisition.SOURCES, lower=True),
            cv.Optional(CONF_VERSION): validate_version,
            cv.Optional(CONF_CHANNEL): cv.one_of(*acquisition.CHANNELS, lower=True),
            cv.Optional(CONF_URL): cv.url,
            cv.Optional(CONF_PATH): cv.string,
            cv.Optional(CONF_REPOSITORY): validate_repository,
            cv.Optional(CONF_RELEASE): cv.string,
            cv.Optional(CONF_ASSET): cv.string,
            cv.Optional(CONF_SHA256): validate_sha256,
            cv.Optional(CONF_REFRESH): validate_refresh,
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
    if protocol not in ("auto", expected):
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
            cv.Exclusive(
                CONF_PROTECTION_FAULT, "protection_fault"
            ): binary_sensor.binary_sensor_schema(
                device_class=DEVICE_CLASS_PROBLEM,
                entity_category=ENTITY_CATEGORY_DIAGNOSTIC,
            ),
            cv.Exclusive(
                CONF_OVERCURRENT, "protection_fault"
            ): binary_sensor.binary_sensor_schema(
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
            cv.Optional(CONF_TYPE, default=TYPE_STOCK): cv.one_of(
                TYPE_STOCK, lower=True
            ),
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
    )
    .extend(cv.polling_component_schema("10s"))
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
            cv.Optional(CONF_MAX_BRIGHTNESS, default=1000): cv.int_range(
                min=0, max=1000
            ),
            # Ramp the coprocessor applies to each level change (0.1 s steps, 0.1..200 s).
            cv.Optional(CONF_COPROCESSOR_TRANSITION, default="100ms"): cv.All(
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
            raise cv.Invalid(
                f"Model '{model}' runs on an ESP32 ({STES_VARIANTS[model]})"
            )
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
