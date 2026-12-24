# =============================================================================
# SYNWAVE - src/synwave_tools/compose.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Writes the formats the analyzers read: ETI(NI) frames (ETSI ETS 300 799), EDI TAG packets with DETI items
(ETSI TS 102 693), AF packets and PFT fragments with Reed-Solomon protection (ETSI TS 102 821)."""
from __future__ import annotations

from synwave_tools import reed_solomon
from synwave_tools.crc import crc16
from synwave_tools.eti import FRAME_BYTES, FSYNC, NULL_TSTA
from synwave_tools.frames import Frame

FRAGMENT_BYTES = 1400  # payload of a PFT fragment that fits in an Ethernet frame


def eti_frame(frame: Frame, padded: bool = True) -> bytes:
    """The ETI(NI) frame of a logical frame: 6144 bytes, or without the padding (`padded=False`)."""
    if len(frame.streams) > 64 or any(len(s.data) % 8 or len(s.data) // 8 > 1023 for s in frame.streams):
        raise ValueError("the sub-channels of this frame do not fit in an ETI frame")
    stream = frame.fic + b"".join(s.data for s in frame.streams)
    words = len(frame.streams) + 1 + len(stream) // 4
    if len(stream) % 4 or words > 2047:
        raise ValueError("the data of this frame does not fit in an ETI frame")
    count = frame.count % 250
    header = bytes([count, (0x80 if frame.fic else 0) | len(frame.streams),
                    frame.frame_phase << 5 | frame.mode_id << 3 | words >> 8, words & 0xFF])
    for part in frame.streams:
        header += (part.scid << 10 | part.sad).to_bytes(2, "big")
        header += (part.tpl << 10 | len(part.data) // 8).to_bytes(2, "big")
    header += (0xFFFF if frame.mnsc is None else frame.mnsc).to_bytes(2, "big")
    stamp = NULL_TSTA if frame.tsta is None else frame.tsta
    sync = frame.sync if frame.sync in FSYNC else FSYNC[count % 2]
    out = bytes([frame.stat]) + sync.to_bytes(3, "big") + header + crc16(header).to_bytes(2, "big")
    out += stream + crc16(stream).to_bytes(2, "big") + b"\xff\xff" + b"\xff" + stamp.to_bytes(3, "big")
    if len(out) > FRAME_BYTES:
        raise ValueError("the data of this frame does not fit in an ETI frame")
    return out.ljust(FRAME_BYTES, b"\x55") if padded else out


def _tag(name: bytes, value: bytes) -> bytes:
    return name + (len(value) * 8).to_bytes(4, "big") + value


def tag_packet(frame: Frame, count: int) -> bytes:
    """The TAG packet of a logical frame; `count` is its frame count modulo 5000. A time stamp is written with the
    seconds of the frame, which must be known when it has one."""
    stamped = frame.tsta is not None and frame.seconds is not None
    flags = (0x8000 if stamped else 0) | (0x4000 if frame.fic else 0) | (count % 5000 // 250) << 8 | count % 250
    mnsc = 0xFFFF if frame.mnsc is None else frame.mnsc
    deti = flags.to_bytes(2, "big") + bytes([frame.stat, frame.mode_id << 6 | frame.frame_phase << 3])
    deti += mnsc.to_bytes(2, "big")
    if stamped:
        deti += bytes([frame.utco]) + (frame.seconds % (1 << 32)).to_bytes(4, "big") + frame.tsta.to_bytes(3, "big")
    out = _tag(b"*ptr", b"DETI\x00\x00\x00\x00") + _tag(b"deti", deti + frame.fic)
    for number, part in enumerate(frame.streams, start=1):
        head = bytes([part.scid << 2 | part.sad >> 8, part.sad & 0xFF, part.tpl << 2])
        out += _tag(b"est" + bytes([number]), head + part.data)
    return out


def af_packet(payload: bytes, sequence: int) -> bytes:
    """An AF packet with its CRC around a TAG packet."""
    head = b"AF" + len(payload).to_bytes(4, "big") + (sequence % 65536).to_bytes(2, "big") + b"\x90T" + payload
    return head + crc16(head).to_bytes(2, "big")


def pft_fragments(packet: bytes, sequence: int, recoverable: int = 2, size: int = FRAGMENT_BYTES) -> list[bytes]:
    """The PFT fragments of an AF packet. With `recoverable` above 0 any that many of them may be lost; with 0 there is
    no Reed-Solomon protection and every fragment is needed. `size` is the largest payload of one fragment."""
    if not 0 <= recoverable <= 16 or not 64 <= size <= 0x3FFF:
        raise ValueError("0 to 16 recoverable fragments and 64 to 16383 bytes per fragment")
    if recoverable == 0:
        parts = [packet[at:at + size] for at in range(0, len(packet), size)]
        extra, fec = b"", 0
    else:
        chunks = -(-len(packet) // reed_solomon.DATA)
        k = -(-len(packet) // chunks)
        zeros = chunks * k - len(packet)
        padded = packet + bytes(zeros)
        block = bytearray()
        for c in range(chunks):
            data = padded[c * k:(c + 1) * k]
            block += data + reed_solomon.parity(data)
        word = k + reed_solomon.PARITY
        count = max(-(-len(block) // size), recoverable + 1)
        while recoverable * -(-word // count) > reed_solomon.PARITY:
            count += 1
        length = -(-len(block) // count)
        if length * count - len(block) >= word:
            raise ValueError("this packet cannot be protected with fragments of that size")
        block += bytes(length * count - len(block))
        parts = [bytes(block[index::count]) for index in range(count)]
        extra, fec = bytes([k, zeros]), 0x8000
    out = []
    for index, body in enumerate(parts):
        head = b"PF" + (sequence % 65536).to_bytes(2, "big") + index.to_bytes(3, "big") + len(parts).to_bytes(3, "big")
        head += (fec | len(body)).to_bytes(2, "big") + extra
        out.append(head + crc16(head).to_bytes(2, "big") + body)
    return out
