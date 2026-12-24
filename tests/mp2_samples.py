# =============================================================================
# SYNWAVE - tests/mp2_samples.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A very plain Layer II coder for the tests: no psychoacoustics, the same bits for every subband it can pay for.
Test signals only (simulated data)."""
from __future__ import annotations

import math
from operator import mul

from synwave_tools import mp2

_ANALYSIS = [[math.cos((2 * k + 1) * (i - 16) * math.pi / 64) for i in range(64)] for k in range(32)]
_C = [v / 32 for v in mp2.WINDOW]


def analyse(pcm: list[float]) -> list[list[float]]:
    """The 32 subband samples of every 32 PCM samples."""
    fifo, out = [0.0] * 512, []
    for at in range(0, len(pcm) - 31, 32):
        fifo = pcm[at:at + 32][::-1] + fifo[:-32]
        weighted = list(map(mul, fifo, _C))
        folded = [sum(weighted[i::64]) for i in range(64)]
        out.append([sum(map(mul, row, folded)) for row in _ANALYSIS])
    return out


class _Writer:
    def __init__(self) -> None:
        self.value, self.bits = 0, 0

    def put(self, number: int, width: int) -> None:
        self.value, self.bits = self.value << width | number, self.bits + width


def _frame(header: mp2.Header, third: int, fourth: int, blocks: list, wanted: int) -> bytes:
    """One frame from 36 sets of subband samples of each channel."""
    table, channels = header.table, header.channels
    bound = min(header.bound, len(table))
    budget = (header.size - header.scale_crc_bytes - 2 - 40) * 8  # room for a little programme associated data
    spent = 48 + sum(width * (channels if sb < bound else 1) for sb, (width, _) in enumerate(table))
    index = [0] * len(table)
    for sb, (_, choices) in enumerate(table):
        choice = min(wanted, len(choices))
        steps = choices[choice - 1]
        codes = mp2.GROUPED[steps] if steps in mp2.GROUPED else 3 * steps.bit_length()
        cost = channels * (2 + 18) + (channels if sb < bound else 1) * 12 * codes
        if spent + cost > budget:
            break
        spent += cost
        index[sb] = choice
    out = _Writer()
    for sb, (width, _) in enumerate(table):
        for _ in range(channels if sb < bound else 1):
            out.put(index[sb], width)
    used = [sb for sb in range(len(table)) if index[sb]]
    for _ in used:
        for _ in range(channels):
            out.put(0, 2)  # three scale factors
    protected_bits = out.bits
    scales = {}
    for sb in used:
        for ch in range(channels):
            sent = []
            for part in range(3):
                peak = max(abs(blocks[ch][b][sb]) for b in range(12 * part, 12 * part + 12))
                sent.append(max((i for i in range(63) if mp2.SCALE[i] >= peak), default=0))
            scales[ch, sb] = sent
            for number in sent:
                out.put(number, 6)
    for granule in range(12):
        for sb in used:
            steps = table[sb][1][index[sb] - 1]
            for ch in range(channels if sb < bound else 1):
                values = [blocks[ch][3 * granule + i][sb] / mp2.SCALE[scales[ch, sb][granule // 4]] for i in range(3)]
                codes = [min(steps - 1, max(0, int((v + 1) * steps / 2))) for v in values]
                if steps in mp2.GROUPED:
                    out.put(codes[0] + steps * codes[1] + steps * steps * codes[2], mp2.GROUPED[steps])
                else:
                    for code in codes:
                        out.put(code, steps.bit_length())
    pad = -out.bits % 8
    body = (out.value << pad).to_bytes((out.bits + pad) // 8, "big")
    head = bytes([0xFF, 0xFC if header.sample_rate_hz == 48000 else 0xF4, third, fourth])
    crc = mp2.frame_crc(head + bytes(2) + body, protected_bits)
    frame = head + crc.to_bytes(2, "big") + body
    return frame + bytes(header.size - len(frame))


def encode(pcm: list[list[float]], rate: int = 48000, bitrate: int = 192, mode: int = 0, wanted: int = 15) -> bytes:
    """Frames of the PCM of one or two channels (-1 to 1). `wanted` is the allocation index asked for every subband."""
    index = (mp2.RATES_48K if rate == 48000 else mp2.RATES_24K).index(bitrate) + 1
    third, fourth = index << 4 | 0x04, mode << 6
    header = mp2.read_header(bytes([0xFF, 0xFC if rate == 48000 else 0xF4, third, fourth]))
    bands = [analyse(channel) for channel in pcm]
    out = []
    for at in range(0, len(bands[0]) - 35, 36):
        out.append(_frame(header, third, fourth, [channel[at:at + 36] for channel in bands], wanted))
    return b"".join(out)


def with_pad(stream: bytes, fields: list[bytes]) -> bytes:
    """The stream with one PAD field in each frame, the fields repeated as often as there are frames."""
    out = bytearray(stream)
    header = mp2.read_header(stream)
    for number in range(len(stream) // header.size):
        field = fields[number % len(fields)]
        end = (number + 1) * header.size
        stop = end - 2 - header.scale_crc_bytes
        out[stop - (len(field) - 2):stop] = field[:-2]
        out[end - 2:end] = field[-2:]
    return bytes(out)
