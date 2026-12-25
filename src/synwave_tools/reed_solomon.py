# =============================================================================
# SYNWAVE - src/synwave_tools/reed_solomon.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The Reed-Solomon code RS(255,207) of the PFT layer (ETSI TS 102 821 clause 7.3): GF(2^8) with x^8+x^4+x^3+x^2+1,
generator roots alpha^1 to alpha^48. Enough to check a chunk and to restore bytes lost at known places; wrong bytes at
unknown places are detected, not corrected."""
from __future__ import annotations

from functools import cache

DATA = 207
PARITY = 48
WORD = DATA + PARITY

_EXP = [0] * 510
_LOG = [0] * 256
_value = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _value
    _LOG[_value] = _i
    _value <<= 1
    if _value & 0x100:
        _value ^= 0x11D

def _mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


# The two tables below are built at the first use: reading a stream without lost fragments needs neither.
@cache
def _times() -> list[bytes]:
    """Multiplication by alpha^j, one table per syndrome."""
    return [bytes(0 if v == 0 else _EXP[_LOG[v] + j] for v in range(256)) for j in range(1, PARITY + 1)]


@cache
def _feedback() -> tuple[int, ...]:
    """For every feedback byte of the encoder, what it adds to the 48 parity bytes, as one number."""
    generator = [1]  # product of (x + alpha^j), highest power first
    for j in range(1, PARITY + 1):
        generator = [a ^ _mul(b, _EXP[j]) for a, b in zip(generator + [0], [0] + generator)]
    return tuple(int.from_bytes(bytes(_mul(f, g) for g in generator[1:]), "big") for f in range(256))


def parity(data: bytes) -> bytes:
    """The 48 parity bytes of a shortened chunk of at most 207 data bytes."""
    if not 1 <= len(data) <= DATA:
        raise ValueError("a Reed-Solomon chunk holds 1 to 207 bytes")
    register, keep, top = 0, (1 << 8 * PARITY) - 1, 8 * (PARITY - 1)
    feedback = _feedback()
    for byte in bytes(data) + bytes(DATA - len(data)):
        register = ((register << 8) & keep) ^ feedback[(register >> top) ^ byte]
    return register.to_bytes(PARITY, "big")


def _word(chunk: bytes, k: int) -> bytes:
    """The full code word of a shortened chunk: k data bytes, zeros that are not sent, the parity."""
    return bytes(chunk[:k]) + bytes(DATA - k) + bytes(chunk[k:])


def syndromes(word: bytes) -> list[int]:
    out = []
    for times in _times():
        total = 0
        for byte in word:
            total = times[total] ^ byte
        out.append(total)
    return out


def repair(chunk: bytearray, k: int, erasures: list[int]) -> bool:
    """`chunk` holds k data bytes and 48 parity bytes, with zeros at the `erasures` positions. Restores those in place.
    False, leaving the chunk as it was, when that is not possible or the result is not a code word."""
    if not 1 <= k <= DATA or len(chunk) != k + PARITY or len(erasures) > PARITY:
        return False
    word = bytearray(_word(chunk, k))
    s = syndromes(word)
    if any(s):
        if not erasures:
            return False
        places = [at if at < k else at + DATA - k for at in erasures]
        locators = [_EXP[WORD - 1 - place] for place in places]
        size = len(places)
        # Linear system sum(e_i * X_i^j) = S_j for j = 1..size, solved by Gauss-Jordan elimination.
        rows = []
        powers = list(locators)
        for j in range(size):
            rows.append(powers + [s[j]])
            powers = [_mul(p, x) for p, x in zip(powers, locators)]
        for column in range(size):
            pivot = next((r for r in range(column, size) if rows[r][column]), None)
            if pivot is None:
                return False
            rows[column], rows[pivot] = rows[pivot], rows[column]
            inverse = _EXP[255 - _LOG[rows[column][column]]]
            rows[column] = [_mul(v, inverse) for v in rows[column]]
            for r in range(size):
                factor = rows[r][column]
                if r != column and factor:
                    rows[r] = [v ^ _mul(factor, p) for v, p in zip(rows[r], rows[column])]
        for index, place in enumerate(places):
            word[place] ^= rows[index][size]
        if any(syndromes(word)):
            return False
    chunk[:k] = word[:k]
    chunk[k:] = word[DATA:]
    return True
