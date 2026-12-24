# =============================================================================
# SYNWAVE - tests/dab_samples.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Builds small invented DAB multiplexes for the tests (simulated data, no radio): FIC, ETI(NI), AF and PFT."""
from __future__ import annotations

from synwave_tools import reed_solomon
from synwave_tools.crc import crc16

EID = 0x4FFF
SID = 0x4001
SUB_CHANNEL = 3
BITRATE = 64
CUS = 48  # 64 kbit/s, protection 3-A


def fib(*figs: bytes) -> bytes:
    body = b"".join(figs)
    assert len(body) <= 30
    if len(body) < 30:
        body = (body + b"\xff").ljust(30, b"\x00")
    return body + crc16(body).to_bytes(2, "big")


def fig(kind: int, data: bytes) -> bytes:
    return bytes([kind << 5 | len(data)]) + data


def label(extension: int, ident: int, text: str, flags: int = 0xF800) -> bytes:
    data = bytes([extension]) + ident.to_bytes(2, "big") + text.encode("ascii").ljust(16, b"\x00")
    return fig(1, data + flags.to_bytes(2, "big"))


def fic(count: int, size: int = CUS) -> bytes:
    """The three FIBs of a frame; FIG 0/0 only every fourth frame, as in transmission mode I."""
    info = fig(0, bytes([0, EID >> 8, EID & 0xFF, count % 5000 // 250, count % 250]))
    organisation = fig(0, bytes([1, SUB_CHANNEL << 2, 0, 0x80 | 2 << 2, size]))
    service = fig(0, bytes([2, SID >> 8, SID & 0xFF, 1, 63, SUB_CHANNEL << 2 | 2]))
    first = [info] if count % 4 == 0 else []
    return fib(*first, organisation, service) + fib(label(0, EID, "Test ensemble")) + fib(label(1, SID, "Test radio"))


def payload_data(count: int) -> bytes:
    return bytes((count + i) & 0xFF for i in range(BITRATE * 3))


def eti(count: int, *, fic_data: bytes | None = None, tsta: int | None = None, data: bytes | None = None) -> bytes:
    fic_data = fic(count) if fic_data is None else fic_data
    data = payload_data(count) if data is None else data
    header = bytes([count % 250, 0x81])
    words = 1 + 1 + (len(fic_data) + len(data)) // 4
    header += bytes([(count % 8) << 5 | 1 << 3 | words >> 8, words & 0xFF])
    header += (SUB_CHANNEL << 10).to_bytes(2, "big") + ((0x22 << 10) | len(data) // 8).to_bytes(2, "big")
    header += b"\xff\xff"
    stream = fic_data + data
    out = bytes([0xFF]) + (0x073AB6 if count % 2 == 0 else 0xF8C549).to_bytes(3, "big")
    out += header + crc16(header).to_bytes(2, "big") + stream + crc16(stream).to_bytes(2, "big") + b"\xff\xff"
    stamp = ((count * 393216) % 16384000) if tsta is None else tsta
    out += stamp.to_bytes(3, "big") + b"\xff"
    return out.ljust(6144, b"\x55")


def tag(name: bytes, value: bytes) -> bytes:
    return name + (len(value) * 8).to_bytes(4, "big") + value


def af(count: int, sequence: int | None = None) -> bytes:
    sequence = count if sequence is None else sequence
    ticks = count * 393216
    deti = (0xC000 | (count % 5000 // 250) << 8 | count % 250).to_bytes(2, "big")
    deti += bytes([0xFF, 1 << 6 | (count % 8) << 3]) + b"\xff\xff"
    deti += bytes([5]) + (1000 + ticks // 16384000).to_bytes(4, "big") + (ticks % 16384000).to_bytes(3, "big")
    deti += fic(count)
    item = bytes([SUB_CHANNEL << 2, 0, 0x22 << 2]) + payload_data(count)
    body = tag(b"*ptr", b"DETI\x00\x00\x00\x00") + tag(b"deti", deti) + tag(b"est\x01", item)
    head = b"AF" + len(body).to_bytes(4, "big") + (sequence % 65536).to_bytes(2, "big") + b"\x90T" + body
    return head + crc16(head).to_bytes(2, "big")


def _parity(data: bytes) -> bytes:
    """Parity of a shortened chunk, obtained by treating the 48 parity bytes as erased."""
    chunk = bytearray(data) + bytearray(48)
    assert reed_solomon.repair(chunk, len(data), list(range(len(data), len(data) + 48)))
    return bytes(chunk[len(data):])


def pft(packet: bytes, pseq: int, fragments: int = 6) -> list[bytes]:
    """PFT fragments with Reed-Solomon protection and interleaving."""
    chunks = -(-len(packet) // 207)
    k = -(-len(packet) // chunks)
    padded = packet.ljust(chunks * k, b"\x00")
    block = b"".join(padded[c * k:(c + 1) * k] + _parity(padded[c * k:(c + 1) * k]) for c in range(chunks))
    size = -(-len(block) // fragments)
    block = block.ljust(size * fragments, b"\x00")
    out = []
    for index in range(fragments):
        body = bytes(block[row * fragments + index] for row in range(size))
        head = b"PF" + pseq.to_bytes(2, "big") + index.to_bytes(3, "big") + fragments.to_bytes(3, "big")
        head += (0x8000 | size).to_bytes(2, "big") + bytes([k, chunks * k - len(packet)])
        out.append(head + crc16(head).to_bytes(2, "big") + body)
    return out
