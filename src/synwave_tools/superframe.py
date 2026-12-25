# =============================================================================
# SYNWAVE - src/synwave_tools/superframe.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The DAB+ audio super frame (ETSI TS 102 563): Reed-Solomon RS(120, 110), Fire code, header and access units.

A sub-channel of s times 8 kbit/s carries a super frame of 120 * s bytes in five logical frames. It holds s interleaved
code words; each corrects up to five wrong bytes. The audio inside the access units is not decoded.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from synwave_tools.crc import crc16

WORD, DATA, PARITY = 120, 110, 10
LOGICAL_FRAMES = 5
MAX_BITRATE = 192

_EXP = [0] * 510
_LOG = [0] * 256
_value = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _value
    _LOG[_value] = _i
    _value <<= 1
    if _value & 0x100:
        _value ^= 0x11D  # x^8 + x^4 + x^3 + x^2 + 1

# Multiplication by alpha^j, one table per syndrome (the roots of the generator are alpha^0 to alpha^9).
_TIMES = [bytes(0 if v == 0 else _EXP[_LOG[v] + j] for v in range(256)) for j in range(PARITY)]


def _mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _feedback() -> tuple[int, ...]:
    """For every feedback byte of the encoder, what it adds to the 10 parity bytes, as one number."""
    generator = [1]  # product of (x + alpha^j), highest power first
    for j in range(PARITY):
        generator = [a ^ _mul(b, _EXP[j]) for a, b in zip(generator + [0], [0] + generator)]
    return tuple(int.from_bytes(bytes(_mul(f, g) for g in generator[1:]), "big") for f in range(256))


_FEEDBACK = _feedback()


def _intact(word) -> bool:
    """True when the parity of the first 110 bytes is the last 10: then every syndrome is zero. It costs one table step a
    byte instead of ten."""
    register, keep, top, feedback = 0, (1 << 8 * PARITY) - 1, 8 * (PARITY - 1), _FEEDBACK
    for byte in word[:DATA]:
        register = ((register << 8) & keep) ^ feedback[(register >> top) ^ byte]
    return register.to_bytes(PARITY, "big") == word[DATA:]


def _syndromes(word) -> list[int]:
    out = []
    for times in _TIMES:
        total = 0
        for byte in word:
            total = times[total] ^ byte
        out.append(total)
    return out


def _value_at(poly: list[int], x: int) -> int:
    """A polynomial with the constant term first."""
    total = 0
    for coefficient in reversed(poly):
        total = _mul(total, x) ^ coefficient
    return total


def correct(word: bytearray) -> int | None:
    """Corrects one code word of 120 bytes in place. The number of bytes changed, or None (word untouched) when more
    are wrong than the code can correct."""
    if len(word) == WORD and _intact(word):
        return 0
    s = _syndromes(word)
    if not any(s):
        return 0
    locator, previous, length, shift, last = [1], [1], 0, 1, 1
    for n in range(PARITY):  # Berlekamp-Massey
        difference = s[n]
        for i in range(1, length + 1):
            if i < len(locator):
                difference ^= _mul(locator[i], s[n - i])
        if not difference:
            shift += 1
            continue
        factor = _mul(difference, _EXP[255 - _LOG[last]])
        updated = locator + [0] * max(0, len(previous) + shift - len(locator))
        for i, coefficient in enumerate(previous):
            updated[i + shift] ^= _mul(factor, coefficient)
        if 2 * length <= n:
            previous, last, length, shift = locator, difference, n + 1 - length, 1
        else:
            shift += 1
        locator = updated
    if length > PARITY // 2:
        return None
    degrees = [d for d in range(WORD) if _value_at(locator, _EXP[(255 - d) % 255]) == 0]
    if len(degrees) != length:
        return None
    evaluator = [0] * PARITY
    for i in range(PARITY):
        for j in range(min(i + 1, len(locator))):
            evaluator[i] ^= _mul(locator[j], s[i - j])
    derivative = [locator[i] if i % 2 else 0 for i in range(1, len(locator))]
    fixed = bytearray(word)
    for degree in degrees:
        inverse = _EXP[(255 - degree) % 255]
        slope = _value_at(derivative, inverse)
        if not slope:
            return None
        fixed[WORD - 1 - degree] ^= _mul(_mul(_EXP[degree], _value_at(evaluator, inverse)), _EXP[255 - _LOG[slope]])
    if any(_syndromes(fixed)):
        return None
    word[:] = fixed
    return length


def _fire_table() -> tuple[int, ...]:
    out = []
    for byte in range(256):
        value = byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x782F) if value & 0x8000 else value << 1
        out.append(value & 0xFFFF)
    return tuple(out)


_FIRE = _fire_table()


def fire_code(data) -> int:
    """(x^11 + 1)(x^5 + x^3 + x^2 + x + 1), register preset to zero."""
    value = 0
    for byte in data:
        value = ((value << 8) & 0xFFFF) ^ _FIRE[(value >> 8) ^ byte]
    return value


@dataclass
class SuperFrame:
    dac_rate_hz: int
    sbr: bool
    stereo: bool
    ps: bool
    mpeg_surround: int
    units: list = field(default_factory=list)  # (bytes, CRC is right)
    header_problem: str | None = None


def error_correction(block: bytearray) -> tuple[int, int]:
    """Corrects every interleaved code word of a super frame in place: (bytes corrected, words that cannot be)."""
    rows = len(block) // WORD
    corrected = failed = 0
    for row in range(rows):
        word = bytearray(block[row::rows])
        changed = correct(word)
        if changed is None:
            failed += 1
        elif changed:
            corrected += changed
            block[row::rows] = word
    return corrected, failed


def parse(block) -> SuperFrame | None:
    """The header and access units of a corrected super frame; None when the Fire code or the positions are wrong."""
    rows = len(block) // WORD
    if not rows or len(block) != rows * WORD or fire_code(block[2:11]) != (block[0] << 8 | block[1]):
        return None
    flags = block[2]
    dac_48k, sbr = bool(flags & 0x40), bool(flags & 0x20)
    count = (3 if dac_48k else 2) if sbr else (6 if dac_48k else 4)
    first = {2: 5, 3: 6, 4: 8, 6: 11}[count]
    header = int.from_bytes(block[3:first], "big")
    spare = (first - 3) * 8
    starts = [first] + [(header >> (spare - 12 * i)) & 0xFFF for i in range(1, count)] + [rows * DATA]
    if any(b - a < 3 for a, b in zip(starts, starts[1:])) or starts[-2] >= starts[-1]:
        return None
    out = SuperFrame(48000 if dac_48k else 32000, sbr, bool(flags & 0x10), bool(flags & 0x08), flags & 0x07)
    if flags & 0x80 or (out.ps and (not sbr or out.stereo)) or out.mpeg_surround not in (0, 1, 2, 7):
        out.header_problem = "the audio parameters are not a combination of the standard"
    for start, end in zip(starts, starts[1:]):
        unit = bytes(block[start:end - 2])
        out.units.append((unit, crc16(unit) == (block[end - 2] << 8 | block[end - 1])))
    return out
