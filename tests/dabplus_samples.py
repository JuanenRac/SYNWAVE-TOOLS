# =============================================================================
# SYNWAVE - tests/dabplus_samples.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Builds invented DAB+ super frames and programme associated data for the tests (simulated data, no audio, no radio)."""
from __future__ import annotations

from synwave_tools import superframe
from synwave_tools.crc import crc16

BITRATE = 64
UNITS = 6  # 48 kHz without SBR


def with_crc(data: bytes) -> bytes:
    return data + crc16(data).to_bytes(2, "big")


def parity(data: bytes) -> bytes:
    """The 10 check bytes of 110 data bytes, by division by the generator polynomial."""
    generator = [1]
    root = 1
    for _ in range(10):
        generator = [a ^ superframe._mul(b, root) for a, b in zip(generator + [0], [0] + generator)]
        root = superframe._mul(root, 2)
    rest = [0] * 10
    for byte in data:
        feedback = byte ^ rest[0]
        rest = [r ^ superframe._mul(feedback, g) for r, g in zip(rest[1:] + [0], generator[1:])]
    return bytes(rest)


def build(units: list[bytes], flags: int = 0x50) -> bytes:
    """A super frame at 64 kbit/s: 48 kHz, stereo, no SBR (flags 0x50) and six access units."""
    rows = BITRATE // 8
    block = bytearray(rows * 120)
    block[2] = flags
    at, starts = 11, []
    for unit in units:
        starts.append(at)
        block[at:at + len(unit) + 2] = with_crc(unit)
        at += len(unit) + 2
    assert at == rows * 110, at
    header = 0
    for start in starts[1:]:
        header = header << 12 | start
    block[3:11] = (header << 4).to_bytes(8, "big")
    block[0:2] = superframe.fire_code(block[2:11]).to_bytes(2, "big")
    for row in range(rows):
        block[rows * 110 + row::rows] = parity(bytes(block[row:rows * 110:rows]))
    return bytes(block)


def units_with(pads: list[bytes]) -> list[bytes]:
    """Six access units of the right size, each starting with a data_stream_element that holds one PAD field."""
    total = BITRATE // 8 * 110 - 11 - 2 * UNITS
    out = []
    for i in range(UNITS):
        size = total // UNITS + (1 if i < total % UNITS else 0)
        head = bytes([0x80, len(pads[i])]) + pads[i] if i < len(pads) and pads[i] else b"\x00"
        out.append(head + bytes((i + j) & 0x3F for j in range(size - len(head))))
    return out


def stream(pads: list[bytes], superframes: int | None = None) -> bytes:
    """Super frames that carry the PAD fields in order, repeated from the start when `superframes` asks for more."""
    count = superframes or max(1, -(-len(pads) // UNITS))
    at, out = 0, []
    for _ in range(count):
        chunk = [pads[(at + i) % len(pads)] if pads else b"" for i in range(UNITS)]
        at += UNITS
        out.append(build(units_with(chunk)))
    return b"".join(out)


def field(xpad: bytes, indicator: int = 2, contents: bool = True) -> bytes:
    """A PAD field: the X-PAD reversed, then the two F-PAD bytes."""
    return xpad[::-1] + bytes([indicator << 4, 0x02 if contents else 0x00])


def sub_field(application: int, data: bytes, size: int = 16) -> bytes:
    """A PAD field of variable size X-PAD with one sub-field."""
    code = (4, 6, 8, 12, 16, 24, 32, 48).index(size)
    return field(bytes([code << 5 | application, 0]) + data.ljust(size, b"\x00"))


def group_fields(start: int, more: int, group: bytes, size: int = 16) -> list[bytes]:
    return [sub_field(start if at == 0 else more, group[at:at + size], size) for at in range(0, len(group), size)]


def label_groups(text: str, toggle: int = 0, charset: int = 15) -> list[bytes]:
    raw = text.encode("utf-8")
    parts = [raw[at:at + 16] for at in range(0, len(raw), 16)]
    groups = []
    for number, part in enumerate(parts):
        first = toggle << 7 | (0x40 if number == 0 else 0) | (0x20 if number == len(parts) - 1 else 0) | (len(part) - 1)
        groups.append(with_crc(bytes([first, charset << 4 if number == 0 else number << 4]) + part))
    return groups


def tags_group(tags: list[tuple[int, int, int]], toggle: int = 0) -> bytes:
    body = bytes([0x04 | (len(tags) - 1)]) + b"".join(bytes(tag) for tag in tags)
    return with_crc(bytes([0x72, toggle << 7 | (len(body) - 1)]) + body)


def mot_groups(name: str, image: bytes, transport_id: int = 7, segment: int = 100) -> list[bytes]:
    """The data groups of a picture: header (type 3) and body (type 4), each segment in its own group."""
    extension = bytes([0x85, 0, 0, 0, 0, 0xCC, len(name) + 1, 0x40]) + name.encode("latin-1")
    subtype = 3 if image.startswith(b"\x89PNG") else 1
    core = len(image) << 28 | (7 + len(extension)) << 15 | 2 << 9 | subtype
    groups = []
    for kind, data in ((3, core.to_bytes(7, "big") + extension), (4, image)):
        parts = [data[at:at + segment] for at in range(0, len(data), segment)]
        for number, part in enumerate(parts):
            last = 0x8000 if number == len(parts) - 1 else 0
            head = bytes([0x70 | kind, (number & 0x0F) << 4]) + (last | number).to_bytes(2, "big")
            head += bytes([0x12]) + transport_id.to_bytes(2, "big") + len(part).to_bytes(2, "big")
            groups.append(with_crc(head + part))
    return groups


def mot_fields(groups: list[bytes]) -> list[bytes]:
    out = []
    for group in groups:
        out.append(sub_field(1, with_crc(len(group).to_bytes(2, "big")), 4))
        out += group_fields(12, 13, group)
    return out
