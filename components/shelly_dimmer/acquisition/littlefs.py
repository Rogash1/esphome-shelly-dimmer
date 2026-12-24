"""Read-only LittleFS v2 reader (pure Python), enough to read files from the
file system image (fs.img) of a Shelly Gen2+ firmware package.

Written from the LittleFS on-disk specification (SPEC.md of littlefs v2):
metadata pairs with XOR-chained big-endian tags and CRC-checked commits,
CREATE/DELETE splices, inline and CTZ skip-list files, and directory
continuation through hard tails.  Nothing is ever written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import struct
import zlib


class LittleFSError(ValueError):
    """The image is not a readable LittleFS v2 file system."""


TYPE_NAME_REG = 0x001
TYPE_NAME_DIR = 0x002
TYPE_SUPERBLOCK = 0x0FF
TYPE_DIRSTRUCT = 0x200
TYPE_INLINESTRUCT = 0x201
TYPE_CTZSTRUCT = 0x202
TYPE_CREATE = 0x401
TYPE_DELETE = 0x4FF
TYPE_SOFTTAIL = 0x600
TYPE_HARDTAIL = 0x601
BLOCK_NULL = 0xFFFFFFFF


def _crc(crc: int, data: bytes) -> int:
    """LittleFS CRC-32 (reflected 0x04c11db7, no final inversion)."""
    return ~zlib.crc32(data, ~crc & 0xFFFFFFFF) & 0xFFFFFFFF


@dataclass
class _Entry:
    type: int = 0
    name: bytes = b""
    struct_type: int = 0
    struct: bytes = b""


@dataclass
class _Dir:
    entries: list[_Entry] = field(default_factory=list)
    tail: tuple[int, int] | None = None
    hard_tail: bool = False


class LittleFS:
    def __init__(self, image: bytes, block_size: int = 4096) -> None:
        if len(image) < 2 * block_size or len(image) % block_size:
            raise LittleFSError("image size is not a multiple of the block size")
        self.image = image
        self.block_size = block_size
        self.block_count = len(image) // block_size
        root = self._fetch((0, 1))
        sb = next((e for e in root.entries if e.type == TYPE_SUPERBLOCK), None)
        if sb is None or sb.name != b"littlefs" or sb.struct_type != TYPE_INLINESTRUCT:
            raise LittleFSError("no LittleFS superblock")
        version, block_size_sb, block_count_sb = struct.unpack_from("<III", sb.struct)
        if version >> 16 != 2:
            raise LittleFSError(
                f"unsupported LittleFS version {version >> 16}.{version & 0xFFFF}"
            )
        if block_size_sb != block_size:
            # Re-read with the block size the superblock declares.
            if block_size_sb < 128 or len(image) % block_size_sb:
                raise LittleFSError(f"inconsistent block size {block_size_sb}")
            self.block_size = block_size_sb
            self.block_count = len(image) // block_size_sb
        if block_count_sb > self.block_count:
            raise LittleFSError("image is smaller than the file system")

    # -- metadata ---------------------------------------------------------
    def _block(self, n: int) -> bytes:
        if not 0 <= n < self.block_count:
            raise LittleFSError(f"block {n} out of range")
        return self.image[n * self.block_size : (n + 1) * self.block_size]

    def _parse_block(self, n: int) -> tuple[int, list[list[tuple[int, bytes]]]]:
        """Revision count and the valid commits (lists of (tag, data)) of one block."""
        blk = self._block(n)
        (rev,) = struct.unpack_from("<I", blk, 0)
        commits: list[list[tuple[int, bytes]]] = []
        pending: list[tuple[int, bytes]] = []
        off = 4
        ptag = 0xFFFFFFFF
        crc = _crc(0xFFFFFFFF, blk[0:4])
        while off + 4 <= len(blk):
            raw = blk[off : off + 4]
            tag = struct.unpack(">I", raw)[0] ^ ptag
            if tag & 0x80000000:  # invalid: end of the log
                break
            ttype = (tag >> 20) & 0x7FF
            size = tag & 0x3FF
            dsize = 0 if size == 0x3FF else size
            if off + 4 + dsize > len(blk):
                break
            data = blk[off + 4 : off + 4 + dsize]
            # Commit CRC (0x500/0x501) closes a commit.  0x5ff is the forward CRC of
            # littlefs >= 2.6 (erased-state checksum), an ordinary checksummed tag.
            if ttype & 0x7FE == 0x500:
                crc = _crc(crc, raw)
                if len(data) < 4 or struct.unpack_from("<I", data)[0] != crc:
                    break
                commits.append(pending)
                pending = []
                ptag = tag ^ (((ttype & 0xFF) & 1) << 31)
                off += 4 + dsize
                crc = 0xFFFFFFFF
                continue
            crc = _crc(crc, raw + data)
            pending.append((tag, data))
            ptag = tag
            off += 4 + dsize
        return rev, commits

    def _fetch(self, pair: tuple[int, int]) -> _Dir:
        parsed = [self._parse_block(b) for b in pair]
        order = [0, 1]
        # Newer revision first (sequence comparison), falling back to the other block.
        if ((parsed[1][0] - parsed[0][0]) & 0xFFFFFFFF) < 0x80000000 and parsed[1][
            0
        ] != parsed[0][0]:
            order = [1, 0]
        for i in order:
            rev, commits = parsed[i]
            if commits:
                return self._apply(commits)
        raise LittleFSError(f"metadata pair {pair} has no valid commit")

    @staticmethod
    def _apply(commits: list[list[tuple[int, bytes]]]) -> _Dir:
        d = _Dir()
        for commit in commits:
            for tag, data in commit:
                ttype = (tag >> 20) & 0x7FF
                tid = (tag >> 10) & 0x3FF
                if ttype == TYPE_CREATE:
                    d.entries.insert(min(tid, len(d.entries)), _Entry())
                elif ttype == TYPE_DELETE:
                    if tid < len(d.entries):
                        del d.entries[tid]
                elif ttype & 0x700 == 0x000:  # name
                    while tid >= len(d.entries):
                        d.entries.append(_Entry())
                    d.entries[tid].type = ttype
                    d.entries[tid].name = data
                elif ttype & 0x700 == 0x200:  # struct
                    while tid >= len(d.entries):
                        d.entries.append(_Entry())
                    d.entries[tid].struct_type = ttype
                    d.entries[tid].struct = data
                elif ttype in (TYPE_SOFTTAIL, TYPE_HARDTAIL):
                    a, b = struct.unpack_from("<II", data)
                    d.tail = (a, b)
                    d.hard_tail = ttype == TYPE_HARDTAIL
        return d

    def _dir_entries(self, pair: tuple[int, int]) -> list[_Entry]:
        out: list[_Entry] = []
        seen = set()
        while True:
            if pair in seen:
                raise LittleFSError("directory tail loop")
            seen.add(pair)
            d = self._fetch(pair)
            out.extend(e for e in d.entries if e.type in (TYPE_NAME_REG, TYPE_NAME_DIR))
            if not (d.hard_tail and d.tail and BLOCK_NULL not in d.tail):
                return out
            pair = d.tail

    # -- files ------------------------------------------------------------
    def _lookup(self, path: str) -> _Entry:
        pair = (0, 1)
        parts = [p for p in path.split("/") if p]
        if not parts:
            raise LittleFSError("empty path")
        for i, name in enumerate(parts):
            entry = next(
                (e for e in self._dir_entries(pair) if e.name == name.encode()), None
            )
            if entry is None:
                raise FileNotFoundError(path)
            if i == len(parts) - 1:
                return entry
            if entry.type != TYPE_NAME_DIR or entry.struct_type != TYPE_DIRSTRUCT:
                raise FileNotFoundError(path)
            pair = struct.unpack_from("<II", entry.struct)
        raise FileNotFoundError(path)

    def listdir(self, path: str = "/") -> list[str]:
        pair = (0, 1)
        for name in [p for p in path.split("/") if p]:
            entry = next(
                (e for e in self._dir_entries(pair) if e.name == name.encode()), None
            )
            if entry is None or entry.type != TYPE_NAME_DIR:
                raise FileNotFoundError(path)
            pair = struct.unpack_from("<II", entry.struct)
        return [e.name.decode(errors="replace") for e in self._dir_entries(pair)]

    def read(self, path: str) -> bytes:
        entry = self._lookup(path)
        if entry.type != TYPE_NAME_REG:
            raise LittleFSError(f"{path} is not a regular file")
        if entry.struct_type == TYPE_INLINESTRUCT:
            return entry.struct
        if entry.struct_type != TYPE_CTZSTRUCT:
            raise LittleFSError(f"{path}: unknown file structure")
        head, size = struct.unpack_from("<II", entry.struct)
        return self._read_ctz(head, size)

    def _read_ctz(self, head: int, size: int) -> bytes:
        if size == 0:
            return b""

        def skips(i: int) -> int:
            return 0 if i == 0 else ((i & -i).bit_length())  # ctz(i) + 1 pointers

        # Index of the last block: blocks hold block_size minus their pointer words.
        last, total = 0, self.block_size
        while total < size:
            last += 1
            total += self.block_size - 4 * skips(last)
            if last > self.block_count:
                raise LittleFSError("file larger than the image")
        blocks = [0] * (last + 1)
        blocks[last] = head
        for i in range(last, 0, -1):
            (blocks[i - 1],) = struct.unpack_from("<I", self._block(blocks[i]), 0)
        out = bytearray()
        for i, b in enumerate(blocks):
            out += self._block(b)[4 * skips(i) :]
        return bytes(out[:size])
