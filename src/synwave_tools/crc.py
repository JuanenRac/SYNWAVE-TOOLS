# =============================================================================
# SYNWAVE - src/synwave_tools/crc.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The CRC-16 of the DAB transport formats: x^16 + x^12 + x^5 + 1, preset to all ones, inverted (check value 0xD64E)."""
from __future__ import annotations


def _table() -> tuple[int, ...]:
    out = []
    for byte in range(256):
        value = byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x1021) if value & 0x8000 else value << 1
        out.append(value & 0xFFFF)
    return tuple(out)


_TABLE = _table()


def crc16(data) -> int:
    value = 0xFFFF
    for byte in data:
        value = ((value << 8) & 0xFFFF) ^ _TABLE[(value >> 8) ^ byte]
    return value ^ 0xFFFF
