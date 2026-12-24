# =============================================================================
# SYNWAVE - src/synwave_tools/loas.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The access units of DAB+ in a LOAS stream (ISO/IEC 14496-3, AudioSyncStream with LATM), so that an AAC decoder of
your own choice can read them. Only the framing is here: nothing is decoded. DAB+ uses frames of 960 samples, which ADTS
cannot say and this can.
"""
from __future__ import annotations

_INDEX = {48000: 3, 32000: 5, 24000: 6, 16000: 8}  # sampling frequency index of the standard
AAC_LC, SBR, PS = 2, 5, 29
MAX_ELEMENT = 0x1FFF


def stream(units: list[bytes], dac_rate_hz: int, sbr: bool, stereo: bool, ps: bool) -> bytes:
    """One LOAS frame for each access unit, with the settings of the super frame repeated in every one."""
    value, bits = 0, 0

    def put(number: int, width: int) -> None:
        nonlocal value, bits
        value, bits = value << width | number, bits + width

    put(0, 1)  # the settings follow (useSameStreamMux)
    put(0, 1)  # audioMuxVersion
    put(1, 1)  # all streams in the same time frame
    put(0, 6 + 4 + 3)  # one sub-frame, one programme, one layer
    core = dac_rate_hz // 2 if sbr else dac_rate_hz
    put(PS if ps else SBR if sbr else AAC_LC, 5)
    put(_INDEX[core], 4)
    put(2 if stereo else 1, 4)
    if sbr:
        put(_INDEX[dac_rate_hz], 4)
        put(AAC_LC, 5)
    put(1, 1)  # frames of 960 samples
    put(0, 2)  # no core coder, no extension
    put(0, 3)  # frame length type 0
    put(0xFF, 8)  # buffer fullness: variable rate
    put(0, 2)  # no other data, no CRC
    settings, settings_bits = value, bits
    out = bytearray()
    for unit in units:
        value, bits = settings, settings_bits
        for _ in range(len(unit) // 255):
            put(255, 8)
        put(len(unit) % 255, 8)
        put(int.from_bytes(unit, "big"), 8 * len(unit))
        put(0, -bits % 8)
        length = bits // 8
        if length > MAX_ELEMENT:
            raise ValueError("an access unit is too long for LOAS")
        out += (0x2B7 << 13 | length).to_bytes(3, "big") + value.to_bytes(length, "big")
    return bytes(out)
