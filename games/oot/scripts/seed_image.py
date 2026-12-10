#!/usr/bin/env python3
"""The shader seed's per-shader files as image parts beside the seed folder, <folder>.img.000, .001, ... (2026-11-13,
after nxnative's b-<chain>.img, dm/tools/shader_lib.py). The runtime reads a shader's file in place through the part's
index (games/totk/third_party/d2r_gfx/gfx/nvn/totk_seed_image.h); an iPad used to unpack about 128,000 files at the
first start after an update and remove the last seed's 128,000 afterwards.

Format (little-endian): a 64-byte header ("TOTKIMG1", u32 version 1, u32 count, u64 index offset, u64 names offset,
u64 names length, zeros), the files' bytes each at a multiple of ALIGN, the index (count entries of u64 offset, u64 size,
u32 name offset, u32 name length, sorted by name bytes), then the names. Each part is a whole image: no file spans two.
"""
import hashlib
import mmap
import re
import struct
from pathlib import Path

MAGIC = b'TOTKIMG1'
VERSION = 1
HEADER = 64
ALIGN = 16
ENTRY = struct.Struct('<QQII')
# A shader's own files: <SHA-256 of its code>-<chain>_b.metal / .json / .metallib and <SHA-256>.variants. The seed's other
# files (seed-manifest.json, the lists, the device pipeline archives, variant-*.metallib) stay files in the folder.
SHADER_FILE = re.compile(r'^[0-9a-f]{64}[-.]')


def image_names(names):
    """The names among a seed folder's file names that go into its image."""
    return sorted(n for n in names if SHADER_FILE.match(n))


def _pad(f, at):
    gap = -at % ALIGN
    if gap: f.write(b'\0' * gap)
    return at + gap


def _finish(f, at, entries):
    """The index and names after the files, then the header: the part is whole."""
    at = _pad(f, at)
    index = at; names = bytearray(); table = bytearray()
    for name, off, size in sorted(entries, key=lambda e: e[0]):
        table += ENTRY.pack(off, size, len(names), len(name)); names += name
    f.write(table); f.write(names)
    f.seek(0)
    f.write(MAGIC + struct.pack('<IIQQQ', VERSION, len(entries), index, index + len(table), len(names)) + b'\0' * (HEADER - 40))


def _part_full(at, size, count, part_size):
    return at + -at % ALIGN + size + (count + 1) * (ENTRY.size + 128) > part_size


def write_parts(seed, names, base, part_size, on_part=None, *, digests=None):
    """The files names of the folder seed into parts <base>.img.000, ... of at most part_size bytes each (a file larger
    than that gets a part of its own). Check the optional SHA-256 digests while copying. on_part(path) is called as each
    part is complete. Returns the parts' paths."""
    seed, base = Path(seed), Path(base)
    names = sorted(names, key=lambda n: n.encode())
    parts = []; f = None; at = 0; entries = []

    def close():
        nonlocal f
        _finish(f, at, entries); f.close(); f = None
        if on_part: on_part(parts[-1])
    try:
        for name in names:
            size = (seed/name).stat().st_size
            if entries and _part_full(at, size, len(entries), part_size):
                close()
            if f is None:
                parts.append(base.with_name(f'{base.name}.img.{len(parts):03d}'))
                f = open(parts[-1], 'wb')
                f.write(b'\0' * HEADER)
                at, entries = HEADER, []
            at = _pad(f, at)
            digest = hashlib.sha256() if digests is not None else None
            with open(seed/name, 'rb') as src:
                while chunk := src.read(1 << 20):
                    f.write(chunk)
                    if digest is not None:
                        digest.update(chunk)
            if f.tell() != at + size or (digest is not None and digest.hexdigest() != digests[name]):
                raise ValueError(f'{seed/name}: shader changed while writing image')
            entries.append((name.encode(), at, size)); at += size
        if f is not None:
            close()
    finally:
        if f is not None:
            f.close()
    return parts


def parts_match(parts, digests, part_size):
    """Validate the layout and contents of parts that have no trusted file identity record yet."""
    names = iter(sorted(digests, key=lambda name: name.encode()))
    previous = None
    try:
        for path in parts:
            with path.open('rb') as source, mmap.mmap(source.fileno(), 0, access=mmap.ACCESS_READ) as data, memoryview(data) as view:
                version, count, index, start, length = struct.unpack_from('<IIQQQ', view, 8)
                if (view[:8] != MAGIC or version != VERSION or any(view[40:HEADER]) or not count or index < HEADER or
                        start != index + count * ENTRY.size or start + length != len(view)):
                    return False
                at, name_at = HEADER, 0
                for i in range(count):
                    offset, size, name_offset, name_length = ENTRY.unpack_from(view, index + i * ENTRY.size)
                    name = next(names)
                    encoded = name.encode()
                    if (offset != at + -at % ALIGN or offset + size > index or any(view[at:offset]) or
                            name_offset != name_at or name_length != len(encoded) or name_at + name_length > length or
                            view[start + name_at:start + name_at + name_length] != encoded):
                        return False
                    if i and _part_full(at, size, i, part_size):
                        return False
                    if i == 0 and previous and not _part_full(previous[0], size, previous[1], part_size):
                        return False
                    if hashlib.sha256(view[offset:offset + size]).hexdigest() != digests[name]:
                        return False
                    at, name_at = offset + size, name_at + name_length
                if index != at + -at % ALIGN or any(view[at:index]) or name_at != length:
                    return False
                previous = at, count
    except (OSError, ValueError, struct.error, StopIteration):
        return False
    return next(names, None) is None


def read_part(path):
    """{name: bytes} of one part (tests and checks)."""
    data = Path(path).read_bytes()
    if data[:8] != MAGIC: raise ValueError(f'{path}: not a seed image')
    version, count, index, names, nlen = struct.unpack_from('<IIQQQ', data, 8)
    if version != VERSION or names != index + count * ENTRY.size or names + nlen != len(data): raise ValueError(f'{path}: damaged')
    out = {}
    for i in range(count):
        off, size, name, length = ENTRY.unpack_from(data, index + i * ENTRY.size)
        out[data[names + name:names + name + length].decode()] = data[off:off + size]
    return out
