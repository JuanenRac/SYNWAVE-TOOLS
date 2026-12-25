# =============================================================================
# SYNWAVE - src/synwave_tools/crc.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The CRC-16 of the DAB transport formats: x^16 + x^12 + x^5 + 1, preset to all ones, inverted (check value 0xD64E)."""
from __future__ import annotations

from binascii import crc_hqx  # the same polynomial, most significant bit first, computed in C


def crc16(data) -> int:
    return crc_hqx(data, 0xFFFF) ^ 0xFFFF
