# =============================================================================
# SYNWAVE - src/synwave_tools/mp2.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""MPEG audio Layer II as DAB uses it (ETSI EN 300 401 clause 7), decoded to PCM: 48 kHz (ISO/IEC 11172-3) and 24 kHz
(ISO/IEC 13818-3). Written for checking the streams of SYNWAVE. The synthesis filter runs with NumPy when the system has
it, several times faster, and in plain Python when it does not; both give the same samples.
"""
from __future__ import annotations

import math
import struct
from array import array
from dataclasses import dataclass
from operator import mul

from synwave_tools.pad import PadDecoder

try:
    import numpy as np
except ImportError:  # plain Python, much slower
    np = None

RATES_48K = (32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384)  # kbit/s of the header index 1 to 14
RATES_24K = (8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
MODES = ("stereo", "joint stereo", "dual channel", "mono")

# Numbers of levels a subband sample can be quantised to, for each value of the bit allocation of a subband.
_A0 = (3, 7, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383, 32767, 65535)
_A1 = (3, 5, 7, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 65535)
_A2 = (3, 5, 7, 9, 15, 31, 65535)
_A3 = (3, 5, 65535)
_C0 = (3, 5, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383, 32767)
_C1 = (3, 5, 9, 15, 31, 63, 127)
_L0 = (3, 5, 7, 9, 15, 31, 63, 127, 255, 511, 1023, 2047, 4095, 8191, 16383)
_L1 = (3, 5, 9, 15, 31, 63, 127)
_L2 = (3, 5, 9)
# (bits of the allocation field, levels) of every subband that can be coded.
TABLE_HIGH = [(4, _A0)] * 3 + [(4, _A1)] * 8 + [(3, _A2)] * 12 + [(2, _A3)] * 4  # 48 kHz, 56 kbit/s a channel or more
TABLE_LOW = [(4, _C0)] * 2 + [(3, _C1)] * 6  # 48 kHz, 32 and 48 kbit/s a channel
TABLE_HALF = [(4, _L0)] * 4 + [(3, _L1)] * 7 + [(2, _L2)] * 19  # 24 kHz
GROUPED = {3: 5, 5: 7, 9: 10}  # levels whose samples travel three in one code: bits of the code
SCALE = tuple(2.0 ** (1 - i / 3) for i in range(63))

# The synthesis window of the standard in 65536ths, its first half and the centre. The second half mirrors it.
_WINDOW = """
0 -1 -1 -1 -1 -1 -1 -2 -2 -2 -2 -3 -3 -4 -4 -5 -5 -6 -7 -7 -8 -9 -10 -11 -13 -14 -16 -17 -19 -21 -24 -26
-29 -31 -35 -38 -41 -45 -49 -53 -58 -63 -68 -73 -79 -85 -91 -97 -104 -111 -117 -125 -132 -139 -147 -154
-161 -169 -176 -183 -190 -196 -202 -208
213 218 222 225 227 228 228 227 224 221 215 208 200 189 177 163 146 127 106 83 57 29 -2 -36 -72 -111 -153 -197
-244 -294 -347 -401 -459 -519 -581 -645 -711 -779 -848 -919 -991 -1064 -1137 -1210 -1283 -1356 -1428 -1498
-1567 -1634 -1698 -1759 -1817 -1870 -1919 -1962 -2001 -2032 -2057 -2075 -2085 -2087 -2080 -2063
2037 2000 1952 1893 1822 1739 1644 1535 1414 1280 1131 970 794 605 402 185 -45 -288 -545 -814 -1095 -1388
-1692 -2006 -2330 -2663 -3004 -3351 -3705 -4063 -4425 -4788 -5153 -5517 -5879 -6237 -6589 -6935 -7271 -7597
-7910 -8209 -8491 -8755 -8998 -9219 -9416 -9585 -9727 -9838 -9916 -9959 -9966 -9935 -9863 -9750 -9592 -9389
-9139 -8840 -8492 -8092 -7640 -7134
6574 5959 5288 4561 3776 2935 2037 1082 70 -998 -2122 -3300 -4533 -5818 -7154 -8540 -9975 -11455 -12980 -14548
-16155 -17799 -19478 -21189 -22929 -24694 -26482 -28289 -30112 -31947 -33791 -35640 -37489 -39336 -41176 -43006
-44821 -46617 -48390 -50137 -51853 -53534 -55178 -56778 -58333 -59838 -61289 -62684 -64019 -65290 -66494 -67629
-68692 -69679 -70590 -71420 -72169 -72835 -73415 -73908 -74313 -74630 -74856 -74992
75038
"""


def _window() -> tuple[float, ...]:
    half = [int(v) for v in _WINDOW.split()]
    window = [0] * 512
    for i, value in enumerate(half):
        window[i] = value
        if i:
            window[512 - i] = value if i % 64 == 0 else -value
    return tuple(v / 65536 for v in window)


WINDOW = _window()
_MATRIX = [[math.cos((16 + i) * (2 * k + 1) * math.pi / 64) for k in range(32)] for i in range(64)]


class Synthesis:
    """The synthesis subband filter of one channel: 32 subband samples in, 32 PCM samples (-1 to 1) out."""

    def __init__(self) -> None:
        self.v = [0.0] * 1024

    def run(self, subbands: list[float]) -> list[float]:
        used = 32
        while used and not subbands[used - 1]:
            used -= 1
        head = subbands[:used]
        self.v = [sum(map(mul, row, head)) for row in _MATRIX] + self.v[:-64]
        v, u = self.v, []
        for i in range(0, 1024, 128):
            u += v[i:i + 32]
            u += v[i + 96:i + 128]
        weighted = list(map(mul, u, WINDOW))
        return [sum(weighted[j::32]) for j in range(32)]

    def frame(self, subbands: list[float]) -> list[float]:
        """The 1152 PCM samples of the 36 sets of 32 subband samples of one frame, one set after another."""
        return [value for at in range(0, len(subbands), 32) for value in self.run(subbands[at:at + 32])]


if np is not None:
    _ARRAY_MATRIX = np.array(_MATRIX).T  # 32 subbands by 64 values
    _ARRAY_WINDOW = np.array(WINDOW).reshape(16, 32)


class ArraySynthesis:
    """The same filter as Synthesis, a whole frame at once with NumPy."""

    def __init__(self) -> None:
        self.old = np.zeros((15, 64))  # the last values of the matrix, the oldest first

    def frame(self, subbands: list[float]):
        blocks = np.frombuffer(array("d", subbands)).reshape(36, 32)
        values = np.concatenate((self.old, blocks @ _ARRAY_MATRIX))
        self.old = values[36:].copy()
        # Term g of the window takes the values made g blocks before, the first half of them when g is even. The terms are
        # added in that order, as Synthesis does, on views: nothing is gathered first.
        out = values[15:51, :32] * _ARRAY_WINDOW[0]
        for g in range(1, 16):
            first = 32 * (g % 2)
            out += values[15 - g:51 - g, first:first + 32] * _ARRAY_WINDOW[g]
        return out.reshape(1152)


def _pcm(channels: list) -> bytes:
    """Signed 16 bit little endian samples, the channels interleaved, of samples from -1 to 1."""
    if np is not None:
        both = np.stack(channels, axis=1) * 32768
        return np.clip(np.rint(both), -32768, 32767).astype("<i2").tobytes()
    flat = [max(-32768, min(32767, round(channel[i] * 32768))) for i in range(1152) for channel in channels]
    return struct.pack(f"<{len(flat)}h", *flat)


@dataclass(frozen=True)
class Header:
    sample_rate_hz: int
    bitrate_kbps: int
    mode: int  # index of MODES
    bound: int  # first subband that both channels share
    protected: bool

    @property
    def channels(self) -> int:
        return 1 if self.mode == 3 else 2

    @property
    def size(self) -> int:
        """Bytes of the frame: 24 ms at 48 kHz, 48 ms at 24 kHz."""
        return (3 if self.sample_rate_hz == 48000 else 6) * self.bitrate_kbps

    @property
    def table(self) -> list:
        if self.sample_rate_hz == 24000:
            return TABLE_HALF
        return TABLE_HIGH if self.bitrate_kbps // self.channels >= 56 else TABLE_LOW

    @property
    def scale_crc_bytes(self) -> int:
        """Bytes of the scale factor CRC that DAB puts between the X-PAD and the F-PAD."""
        return 4 if self.sample_rate_hz == 24000 or self.bitrate_kbps // self.channels >= 56 else 2


def read_header(data, at: int = 0) -> Header | None:
    """The header at `at` if it is one DAB can use: Layer II, 48 or 24 kHz, a fixed bit rate, no padding."""
    if at + 4 > len(data):
        return None
    first, second, third, fourth = data[at:at + 4]
    if first != 0xFF or second & 0xF6 != 0xF4 or third & 0x0C != 0x04 or third & 0x02:
        return None
    index = third >> 4
    if not 1 <= index <= 14:
        return None
    full = bool(second & 0x08)
    mode = fourth >> 6
    bound = 4 + 4 * ((fourth >> 4) & 0x03) if mode == 1 else 32
    return Header(48000 if full else 24000, (RATES_48K if full else RATES_24K)[index - 1], mode, bound, not second & 0x01)


class _Bits:
    def __init__(self, data: bytes, at: int) -> None:
        self.value, self.length, self.at = int.from_bytes(data, "big"), len(data) * 8, at * 8

    def read(self, count: int) -> int:
        end = self.at + count
        if end > self.length:
            raise ValueError("the frame ends before its audio does")
        self.at = end
        return self.value >> (self.length - end) & ((1 << count) - 1)


def _crc_table() -> tuple[int, ...]:
    out = []
    for byte in range(256):
        register = byte << 8
        for _ in range(8):
            register = ((register << 1) ^ 0x8005) if register & 0x8000 else register << 1
        out.append(register & 0xFFFF)
    return tuple(out)


_CRC = _crc_table()


def frame_crc(data: bytes, bits: int) -> int:
    """The CRC of ISO/IEC 11172-3: header bytes 3 and 4, then the bit allocation and scale factor selection (`bits`)."""
    register = 0xFFFF
    whole = 6 + bits // 8
    for byte in data[2:4] + data[6:whole]:
        register = ((register << 8) & 0xFFFF) ^ _CRC[(register >> 8) ^ byte]
    for i in range(8 * whole, 48 + bits):
        top = (register >> 15) ^ (data[i // 8] >> (7 - i % 8) & 1)
        register = (register << 1) & 0xFFFF
        if top:
            register ^= 0x8005
    return register


def _requantised(code: int, steps: int) -> float:
    return (2 * code + 1 - steps) / steps


def _triples(steps: int) -> tuple[tuple[float, float, float], ...]:
    """The three samples of every code that carries three at once."""
    return tuple((_requantised(code % steps, steps), _requantised(code // steps % steps, steps),
                  _requantised(code // steps // steps % steps, steps)) for code in range(1 << GROUPED[steps]))


_TRIPLES = {steps: _triples(steps) for steps in GROUPED}


def subband_samples(frame: bytes, header: Header) -> list[list[float]]:
    """For each channel the 36 sets of 32 subband samples, one set after another. ValueError when the frame cannot be
    read."""
    table, channels = header.table, header.channels
    limit = len(table)
    bound = min(header.bound, limit)
    bits = _Bits(frame, 6 if header.protected else 4)
    start = bits.at
    levels = [[0] * limit for _ in range(channels)]
    for sb, (width, choices) in enumerate(table):
        for ch in range(channels if sb < bound else 1):
            index = bits.read(width)
            if index > len(choices):
                raise ValueError("a bit allocation that the standard does not have")
            levels[ch][sb] = choices[index - 1] if index else 0
        if sb >= bound and channels == 2:
            levels[1][sb] = levels[0][sb]
    selection = [[bits.read(2) if levels[ch][sb] else 0 for ch in range(channels)] for sb in range(limit)]
    if header.protected and frame_crc(frame, bits.at - start) != int.from_bytes(frame[4:6], "big"):
        raise ValueError("the CRC of the frame is wrong")
    scales = [[None] * limit for _ in range(channels)]
    for sb in range(limit):
        for ch in range(channels):
            if not levels[ch][sb]:
                continue
            kind = selection[sb][ch]
            sent = [bits.read(6) for _ in range((3, 2, 1, 2)[kind])]
            if 63 in sent:
                raise ValueError("a scale factor that the standard does not have")
            parts = (sent, (sent[0], sent[0], sent[-1]), sent * 3, (sent[0], sent[-1], sent[-1]))[kind]
            scales[ch][sb] = [SCALE[i] for i in parts]
    # What is sent, in order: (bits of one read, codes of three, steps, where it goes).
    coded = []
    for sb in range(limit):
        for ch in range(channels if sb < bound else 1):
            steps = levels[ch][sb]
            if not steps:
                continue
            targets = [(target * 1152 + sb, scales[target][sb]) for target in ([ch] if sb < bound else range(channels))]
            grouped = _TRIPLES.get(steps)
            coded.append((GROUPED[steps] if grouped else 3 * steps.bit_length(), grouped, steps, targets))
    out = [0.0] * (1152 * channels)
    value, length, at = bits.value, bits.length, bits.at  # read here: a call for every code costs more than the rest
    for granule in range(12):
        part, row = granule // 4, 96 * granule
        for width, grouped, steps, targets in coded:
            at += width
            if at > length:
                raise ValueError("the frame ends before its audio does")
            code = value >> (length - at) & ((1 << width) - 1)
            if grouped:
                first, second, third = grouped[code]
            else:
                one = steps.bit_length()
                first = (2 * (code >> 2 * one) + 1 - steps) / steps
                second = (2 * (code >> one & steps) + 1 - steps) / steps
                third = (2 * (code & steps) + 1 - steps) / steps
            for offset, scale in targets:
                factor, place = scale[part], offset + row
                out[place] = first * factor
                out[place + 32] = second * factor
                out[place + 64] = third * factor
    return [out[ch * 1152:(ch + 1) * 1152] for ch in range(channels)]


class Decoded:
    """What came out of the bytes of a sub-channel."""

    def __init__(self) -> None:
        self.header: Header | None = None
        self.pcm = bytearray()  # signed 16 bit little endian, channels interleaved
        self.pads = PadDecoder()
        self.problems: dict[tuple[str, str, str], list] = {}  # (severity, code, message) -> [count, first frame]
        self.counts = {"frames": 0, "frames_muted": 0, "bytes_skipped": 0, "losses_of_synchronisation": 0}

    def problem(self, severity: str, code: str, message: str, count: int = 1) -> None:
        entry = self.problems.setdefault((severity, code, message), [0, self.counts["frames"]])
        entry[0] += count


def looks_like_layer_two(data: bytes, bitrate_kbps: int) -> bool:
    """True when two headers of this bit rate follow each other as frames do, near the start."""
    for at in range(min(len(data), 12 * bitrate_kbps)):
        header = read_header(data, at)
        if header and header.bitrate_kbps == bitrate_kbps and read_header(data, at + header.size):
            return True
    return False


class Reader:
    """The frames of a DAB sub-channel, fed piece by piece. The sound is added to `out.pcm`; take it from there."""

    def __init__(self, bitrate_kbps: int) -> None:
        self.bitrate_kbps = bitrate_kbps
        self.out = Decoded()
        self.filters: list = []
        self.buffer = bytearray()
        self.locked = False
        self.on_frame = None  # called with every frame as it was received

    def feed(self, data: bytes) -> None:
        self.buffer += data
        self._run(False)

    def finish(self) -> Decoded:
        self._run(True)
        out = self.out
        if not out.counts["frames"]:
            out.problem("error", "no-frame", "no Layer II frame of this bit rate was found")
        elif self.buffer:
            out.problem("warning", "partial-frame", "the stream ends inside a frame")
        if out.counts["bytes_skipped"] and not out.counts["losses_of_synchronisation"] and out.counts["frames"]:
            out.problem("info", "late-synchronisation", "the stream does not start with a frame",
                        out.counts["bytes_skipped"])
        return out

    def _run(self, final: bool) -> None:
        data, out, filters = self.buffer, self.out, self.filters
        at = 0
        while at + 4 <= len(data):
            header = read_header(data, at)
            if header and (header.bitrate_kbps != self.bitrate_kbps
                           or (out.header and header.sample_rate_hz != out.header.sample_rate_hz)):
                header = None
            if header and not final and at + header.size + (0 if self.locked else 4) > len(data):
                break  # the rest of the frame, or the header after it, has not arrived yet
            if header and at + header.size > len(data):
                header = None
            if header and not self.locked and at + header.size + 4 <= len(data) and not read_header(data, at + header.size):
                header = None  # not a frame: the next one does not follow
            if header is None:
                if self.locked:
                    self.locked = False
                    out.counts["losses_of_synchronisation"] += 1
                    out.problem("error", "frame-lost", "there is no frame header where one was expected")
                    out.pads.gap()
                out.counts["bytes_skipped"] += 1
                at += 1
                continue
            self.locked = True
            if out.header is None:
                out.header = header
                kind = Synthesis if np is None else ArraySynthesis
                filters.extend(kind() for _ in range(header.channels))
            elif header.channels != out.header.channels:
                out.problem("error", "channels-changed", "the number of channels changes: the first one is kept")
            frame = bytes(data[at:at + header.size])
            out.counts["frames"] += 1
            if self.on_frame is not None:
                self.on_frame(frame)
            if not header.protected:
                out.problem("warning", "no-crc", "the frame has no CRC, which DAB needs")
            try:
                samples = subband_samples(frame, header)
            except ValueError as error:
                out.problem("error", "frame-damaged", str(error))
                out.counts["frames_muted"] += 1
                out.pads.gap()
                samples = [[0.0] * 1152 for _ in range(header.channels)]
            else:
                end = header.size - 2 - header.scale_crc_bytes
                out.pads.feed(frame[6:end] + frame[-2:])
            channels = []
            for ch, synthesis in enumerate(filters):
                channels.append(synthesis.frame(samples[min(ch, len(samples) - 1)]))
            out.pcm += _pcm(channels)
            at += header.size
        del data[:at]


def decode(data: bytes, bitrate_kbps: int) -> Decoded:
    """The sound and the programme associated data of the bytes of a DAB sub-channel. A frame that cannot be read gives
    silence of the same length."""
    reader = Reader(bitrate_kbps)
    reader.feed(data)
    return reader.finish()
