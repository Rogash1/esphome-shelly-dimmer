"""Minimal read-only SPIFFS reader for the file system image (fs.bin) of a
Shelly Gen1 (Mongoose OS) firmware package: 256-byte pages, 4 KiB blocks,
one object-lookup page per block.  Nothing is ever written."""

from __future__ import annotations

import struct

SPIFFS_PAGE = 256
SPIFFS_BLOCK = 4096
SPIFFS_LOOKUP_PAGES = 1  # 16 pages per block x 2-byte ids fit in one page


class SpiffsError(ValueError):
    """The file is missing from the image or the image is inconsistent."""


def spiffs_read(fs: bytes, name: str) -> bytes:
    """Return the contents of file `name` in the SPIFFS image `fs`."""
    pages = range(0, len(fs) - SPIFFS_PAGE + 1, SPIFFS_PAGE)

    def data_page(off: int) -> bool:
        return (off % SPIFFS_BLOCK) // SPIFFS_PAGE >= SPIFFS_LOOKUP_PAGES

    header = None
    for off in filter(data_page, pages):
        obj_id, span, flags = struct.unpack_from("<HHB", fs, off)
        # Index header: index flag in obj_id, span 0, used/final/index flags set (active low),
        # not deleted (bit 7 still set).
        if (
            obj_id & 0x8000
            and span == 0
            and flags & 0x07 == 0
            and flags & 0x80
            and fs[off + 13 : off + 14 + len(name)] == name.encode() + b"\0"
        ):
            header = (obj_id & 0x7FFF, struct.unpack_from("<I", fs, off + 8)[0])
    if header is None:
        raise SpiffsError(f"{name} not found in the file system image")
    data_id, size = header
    chunks: dict[int, bytes] = {}
    for off in filter(data_page, pages):
        obj_id, span, flags = struct.unpack_from("<HHB", fs, off)
        if obj_id == data_id and flags & 0x80 and flags & 0x03 == 0:
            chunks[span] = fs[off + 5 : off + SPIFFS_PAGE]
    try:
        data = b"".join(chunks[i] for i in range(len(chunks)))
    except KeyError as e:
        raise SpiffsError(f"{name}: missing data page {e}") from e
    if len(data) < size:
        raise SpiffsError(f"{name}: incomplete ({len(data)} of {size} bytes)")
    return data[:size]
