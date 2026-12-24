# =============================================================================
# SYNWAVE - tests/fig_samples.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""An invented ensemble that sends every FIG the inspector decodes (simulated data, no radio).

The bytes are written field by field from the layouts of ETSI EN 300 401. Also used by tools/inspect_compare.py.
"""
from __future__ import annotations

import dab_samples as dab

SID, DATA_SID, OTHER_SID, OTHER_EID = 0x4001, 0xE1C00099, 0x4002, 0x4FFE
SC_ID = 0x123


def b16(value: int) -> bytes:
    return value.to_bytes(2, "big")


def fig0(extension: int, body: bytes, *, pd: int = 0, oe: int = 0, cn: int = 0) -> bytes:
    return dab.fig(0, bytes([cn << 7 | oe << 6 | pd << 5 | extension]) + body)


def fig1(extension: int, identifier: bytes, text: bytes, flags: int = 0xF000, charset: int = 0) -> bytes:
    return dab.fig(1, bytes([charset << 4 | extension]) + identifier + text.ljust(16, b"\x00") + b16(flags))


def every_fig() -> list[bytes]:
    sid = b16(SID)
    data_sid = DATA_SID.to_bytes(4, "big")
    extended = "Extended señal".encode("utf-8")
    return [
        fig0(0, b16(dab.EID) + bytes([0, 0])),
        fig0(1, bytes([dab.SUB_CHANNEL << 2, 0, 0x80 | 2 << 2, 48]) + bytes([5 << 2, 48, 7])),
        fig0(2, sid + bytes([1, 63, dab.SUB_CHANNEL << 2 | 2])),
        fig0(2, data_sid + bytes([1, 3 << 6 | SC_ID >> 6, (SC_ID & 0x3F) << 2 | 2]), pd=1),
        fig0(3, b16(SC_ID << 4 | 1) + bytes([60]) + b16(5 << 10 | 0x155) + b16(0x1234)),
        fig0(5, bytes([dab.SUB_CHANNEL, 0x09]) + bytes([0x80 | SC_ID >> 8, SC_ID & 0xFF, 0x0A])),
        fig0(6, b16(0x8000 | 0x4000 | 0x123) + bytes([2]) + sid + b16(OTHER_SID)),
        fig0(6, b16(0x8000 | 0x2000 | 0x1000 | 0x456) + bytes([1 << 5 | 1, 0xE2]) + b16(0xD318)),
        fig0(7, b16(2 << 10 | 5)),
        fig0(8, sid + bytes([0, dab.SUB_CHANNEL])),
        fig0(8, data_sid + bytes([1]) + b16(0x8000 | SC_ID), pd=1),
        fig0(9, bytes([2, 0xE1, 1])),
        fig0(10, (60676 << 14 | 1 << 11 | 13 << 6 | 45).to_bytes(4, "big") + b16(12 << 10 | 500)),
        fig0(13, sid + bytes([0x01]) + b16(2 << 5 | 2) + bytes([0x0C, 0x3C])),
        fig0(13, data_sid + bytes([0x11]) + b16(7 << 5 | 1) + bytes([0x01]), pd=1),
        fig0(14, bytes([5 << 2 | 1])),
        fig0(17, sid + bytes([0, 10])),
        fig0(18, sid + b16(0x0003) + bytes([2, 1, 2])),
        fig0(19, bytes([1]) + b16(0x0002) + bytes([0x80 | dab.SUB_CHANNEL])),
        fig0(19, bytes([2]) + b16(0x0010) + bytes([0x40 | dab.SUB_CHANNEL, 9])),
        fig0(21, b16(6) + sid + bytes([0 << 4 | 3, 0x00]) + b16(225648 // 16)[-2:]),
        fig0(21, b16(5) + b16(0xD318) + bytes([8 << 4 | 2, 5, 115])),
        fig0(24, b16(OTHER_SID) + bytes([1]) + b16(OTHER_EID)),
        fig0(25, b16(OTHER_SID) + b16(0x0002) + bytes([1]) + b16(OTHER_EID)),
        fig0(26, bytes([1]) + b16(0x0002) + bytes([0x80]) + b16(OTHER_EID) + bytes([3])),
        fig1(0, b16(dab.EID), b"Test ensemble"),
        fig1(1, sid, b"Test radio"),
        fig1(4, bytes([0]) + sid, b"Test component"),
        fig1(5, data_sid, b"Test data"),
        fig1(6, bytes([0x80]) + data_sid + bytes([12]), b"Test application"),
        dab.fig(2, bytes([1]) + sid + bytes([1 << 4]) + b16(0xF000) + extended[:12]),
        dab.fig(2, bytes([1 << 4 | 1]) + sid + extended[12:]),
    ]


def charset_figs() -> list[bytes]:
    """Service labels that hold every code of the EBU Latin table except the zero that pads."""
    codes = bytes(code for code in range(1, 256) if code not in (0x0A, 0x0B))
    sids = range(0xC000, 0xC000 + (len(codes) + 15) // 16)
    # The services are declared first: a label alone names nothing.
    declared = [fig0(2, b16(sid) + bytes([1, 63, dab.SUB_CHANNEL << 2 | 2])) for sid in sids]
    return declared + [fig1(1, b16(sid), codes[at:at + 16], 0xFF00) for sid, at in zip(sids, range(0, len(codes), 16))]


def fibs(figs: list[bytes]) -> list[bytes]:
    out, held = [], []
    for item in figs:
        if sum(map(len, held)) + len(item) > 30:
            out.append(dab.fib(*held))
            held = []
        held.append(item)
    out.append(dab.fib(*held))
    return out


def stream(figs: list[bytes], frames: int = 100) -> bytes:
    """ETI(NI) frames that send the FIGs over and over, three FIBs in each."""
    blocks = fibs(figs)
    while len(blocks) % 3:
        blocks.append(dab.fib())
    groups = [b"".join(blocks[at:at + 3]) for at in range(0, len(blocks), 3)]
    return b"".join(dab.eti(number, fic_data=groups[number % len(groups)]) for number in range(frames))


def cycle(figs: list[bytes]) -> int:
    """Frames it takes to send all of them once."""
    return (len(fibs(figs)) + 2) // 3
