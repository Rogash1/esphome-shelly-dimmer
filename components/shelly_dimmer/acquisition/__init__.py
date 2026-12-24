"""Build-time acquisition and verification of coprocessor firmware images.

Pure Python, no dependencies beyond ESPHome's own (requests).  See
docs/FIRMWARE_ACQUISITION.md for the architecture.
"""

from .cache import Cache
from .packages import PackageError, PackageInfo, extract_coprocessor
from .resolve import (
    CHANNELS,
    LATEST,
    SOURCES,
    AcquisitionError,
    Manifest,
    Request,
    Resolved,
    Resolver,
    UnknownImageError,
    VersionMismatchError,
    validate_request,
)
from .transport import FetchError, RequestsTransport, Transport

__all__ = [
    "CHANNELS",
    "LATEST",
    "SOURCES",
    "AcquisitionError",
    "Cache",
    "FetchError",
    "Manifest",
    "PackageError",
    "PackageInfo",
    "Request",
    "RequestsTransport",
    "Resolved",
    "Resolver",
    "Transport",
    "UnknownImageError",
    "VersionMismatchError",
    "extract_coprocessor",
    "validate_request",
]
