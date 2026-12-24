# =============================================================================
# SYNWAVE - src/synwave_tools/na.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""ETI(NA, G.704), the form of ETI for 2 048 kbit/s lines (ETSI ETS 300 799 clause 8), in its two variants "5592" and
"5376": multiframes of 6144 bytes with Reed-Solomon RS(240,235) or RS(240,226) and interleaving.

`encode` makes the multiframe of one logical frame; `Decoder` takes the bytes of a line, finds the frames (also when
they start in the middle of a byte or arrive inverted), corrects them and gives back ETI(NI) frames."""
from __future__ import annotations

from operator import itemgetter

from synwave_tools.eti import FRAME_BYTES, FSYNC, NULL_TSTA

MULTIFRAME = 6144
VARIANTS = {"5592": 235, "5376": 226}  # data bytes of each code word of 240
CODE_WORD = 240
ROWS = 24
FIRST_ROOT = 120
G0 = (0x9B, 0xDF)  # ts0 of G.704: frame alignment signal and the other frame, in turns
G1 = 0xFF          # ts16, not used here

# GF(2^8) with x^8+x^7+x^2+x+1
_EXP = [0] * 510
_LOG = [0] * 256
_value = 1
for _i in range(255):
    _EXP[_i] = _EXP[_i + 255] = _value
    _LOG[_value] = _i
    _value <<= 1
    if _value & 0x100:
        _value ^= 0x187


def _mul(a: int, b: int) -> int:
    return 0 if a == 0 or b == 0 else _EXP[_LOG[a] + _LOG[b]]


def _feedback(check: int) -> tuple[int, ...]:
    generator = [1]  # product of (x + alpha^i), highest power first
    for i in range(FIRST_ROOT, FIRST_ROOT + check):
        generator = [a ^ _mul(b, _EXP[i]) for a, b in zip(generator + [0], [0] + generator)]
    return tuple(int.from_bytes(bytes(_mul(f, g) for g in generator[1:]), "big") for f in range(256))


_FEEDBACK = {CODE_WORD - k: _feedback(CODE_WORD - k) for k in VARIANTS.values()}


def parity(data: bytes, check: int) -> bytes:
    """The `check` parity bytes (5 or 14) of a code word."""
    table = _FEEDBACK[check]
    register, keep, top = 0, (1 << 8 * check) - 1, 8 * (check - 1)
    for byte in data:
        register = ((register << 8) & keep) ^ table[(register >> top) ^ byte]
    return register.to_bytes(check, "big")


def _syndromes(word, check: int) -> list[int]:
    out = []
    for i in range(FIRST_ROOT, FIRST_ROOT + check):
        total = 0
        for byte in word:
            if total:
                total = _EXP[_LOG[total] + i % 255]
            total ^= byte
        out.append(total)
    return out


def _value_at(poly: list[int], x: int) -> int:
    total = 0
    for coefficient in reversed(poly):  # lowest power first
        total = _mul(total, x) ^ coefficient
    return total


def repair(word: bytearray, check: int) -> int | None:
    """Corrects a code word of 240 bytes in place. Returns the number of bytes corrected, None when there are too many
    wrong ones (the word is then left as it was)."""
    if parity(word[:CODE_WORD - check], check) == word[CODE_WORD - check:]:
        return 0
    syndromes = _syndromes(word, check)
    # Berlekamp-Massey: the error locator polynomial, lowest power first
    locator, previous, errors, gap, last = [1], [1], 0, 1, 1
    for n in range(check):
        difference = syndromes[n]
        for i in range(1, errors + 1):
            difference ^= _mul(locator[i] if i < len(locator) else 0, syndromes[n - i])
        if not difference:
            gap += 1
            continue
        factor = _mul(difference, _EXP[255 - _LOG[last]])
        updated = locator + [0] * max(0, len(previous) + gap - len(locator))
        for i, coefficient in enumerate(previous):
            updated[i + gap] ^= _mul(factor, coefficient)
        if 2 * errors <= n:
            errors, previous, last, gap = n + 1 - errors, locator, difference, 1
        else:
            gap += 1
        locator = updated
    if 2 * errors > check:
        return None
    places = [degree for degree in range(CODE_WORD) if not _value_at(locator, _EXP[255 - degree])]
    if len(places) != errors:
        return None
    omega = [0] * check
    for i, coefficient in enumerate(locator[:check]):
        for j in range(check - i):
            omega[i + j] ^= _mul(coefficient, syndromes[j])
    derivative = [locator[i] if i % 2 else 0 for i in range(1, len(locator))]
    fixed = bytearray(word)
    for degree in places:
        inverse = _EXP[255 - degree]
        below = _value_at(derivative, inverse)
        if not below:
            return None
        magnitude = _mul(_value_at(omega, inverse), _EXP[255 - _LOG[below]])
        fixed[CODE_WORD - 1 - degree] ^= _mul(magnitude, _EXP[(degree * (1 - FIRST_ROOT)) % 255])
    if any(_syndromes(fixed, check)):
        return None
    word[:] = fixed
    return len(places)


def _places() -> list[list[int]]:
    """Where in the multiframe each byte of the coding array C[24][240] goes (clauses 8.4.2.2 and 8.4.2.3)."""
    out = []
    for i in range(ROWS):
        row = []
        for j in range(CODE_WORD):
            p = 1920 * (i // 8) + 8 * j + i % 8
            row.append(p + p // 15 + 1)
        out.append(row)
    return out


_ROWS = _places()
_ROW = [itemgetter(*row) for row in _ROWS]


def _data_places(k: int) -> list[int]:
    """The places of the information bytes B[0..] in order: row by row, leaving out the management bytes (row 0 of each
    eight) and the supervision bytes (row 1), which are in every thirtieth column."""
    return [_ROWS[i][j] for i in range(ROWS) for j in range(k) if not (i % 8 < 2 and j % 30 == 0)]


_DATA = {name: _data_places(k) for name, k in VARIANTS.items()}


def capacity(variant: str) -> int:
    """Bytes of ETI(LI) data one multiframe carries."""
    return len(_DATA[variant])


def encode(ni: bytes, variant: str = "5592", phase: int = 0) -> bytes:
    """The multiframe of one ETI(NI) frame (padded or not). `phase` (0 or 1) says with which of the two ts0 bytes the
    multiframe starts."""
    k = VARIANTS[variant]
    size = _li_size(ni[4:8]) if len(ni) >= 8 else 0
    if not size or len(ni) < 4 + size:
        raise ValueError("not an ETI(NI) frame")
    if size > capacity(variant):
        raise ValueError(f"the frame has {size} bytes and ETI(NA) {variant} carries {capacity(variant)}: use 5592"
                         if variant == "5376" else f"the frame has {size} bytes, more than ETI(NA) {variant} carries")
    li = ni[4:4 + size]
    nst = li[1] & 0x7F
    stamp = int.from_bytes(li[-3:], "big") if nst <= 64 else NULL_TSTA
    out = bytearray(MULTIFRAME)
    for at, byte in zip(_DATA[variant], li.ljust(capacity(variant), b"\xff")):
        out[at] = byte
    signal = {8 + bit: ni[0] >> (7 - bit) & 1 for bit in range(8)}  # STAT, table 16
    signal[1] = int(variant == "5376")
    for s in range(3):
        for block in range(8):
            number = 8 * s + block
            management = block << 5 | s << 3 | (stamp >> (23 - number) & 1) << 2 | signal.get(number, 0) << 1
            out[_ROWS[8 * s][30 * block]] = management
            out[_ROWS[8 * s + 1][30 * block]] = 0xFF  # no network signalling
    for row in range(ROWS):
        places = _ROWS[row]
        for at, byte in zip(places[k:], parity(bytes(_ROW[row](out)[:k]), CODE_WORD - k)):
            out[at] = byte
    for frame in range(MULTIFRAME // 32):
        out[32 * frame] = G0[(frame + phase) % 2]
        out[32 * frame + 16] = G1
    return bytes(out)


def _li_size(fc: bytes) -> int:
    """Bytes of the LIDATA field, from its frame characterisation; 0 when it cannot be right."""
    nst, words = fc[1] & 0x7F, (fc[2] & 0x07) << 8 | fc[3]
    size = (words + 3) * 4
    return size if nst <= 64 and words >= nst + 1 and size <= MULTIFRAME - 4 else 0


def decode(multiframe: bytes) -> tuple[bytes, dict]:
    """The ETI(NI) frame of one aligned multiframe and {"variant", "corrected", "uncorrected"}."""
    data = bytearray(multiframe)
    # The variant is told by a bit of M1,0; a wrong one is found out because nothing else would check.
    told = "5376" if data[_ROWS[0][30]] & 0x02 else "5592"
    best = None
    for variant in (told, "5592" if told == "5376" else "5376"):
        k = VARIANTS[variant]
        check = CODE_WORD - k
        copy, corrected, uncorrected = bytearray(data), 0, 0
        for row in range(ROWS):
            word = bytearray(_ROW[row](copy))
            count = repair(word, check)
            if count is None:
                uncorrected += 1
                if variant != told and uncorrected > 2:
                    break
            elif count:
                corrected += count
                for at, byte in zip(_ROWS[row], word):
                    copy[at] = byte
        if best is None or uncorrected < best[3]:
            best = (variant, copy, corrected, uncorrected)
        if uncorrected <= 2:
            break
    variant, data, corrected, uncorrected = best
    stat = 0
    for bit in range(8):
        stat = stat << 1 | (data[_ROWS[8][30 * bit]] >> 1 & 1)
    li = bytes(data[at] for at in _DATA[variant])
    size = _li_size(li[:4]) or len(li)
    li = li[:size]
    ni = bytes([stat]) + FSYNC[li[0] % 2].to_bytes(3, "big") + li
    return ni[:FRAME_BYTES].ljust(FRAME_BYTES, b"\x55"), {"variant": variant, "corrected": corrected,
                                                         "uncorrected": uncorrected}


def _framed(buffer: bytes, at: int, frames: int = 16) -> bool:
    """Whether G.704 ts0 bytes come every 32 bytes from `at`."""
    if at + 32 * frames > len(buffer):
        return False
    first = 0 if buffer[at] & 0x7F == 0x1B else 1
    for n in range(frames):
        byte = buffer[at + 32 * n]
        if (n + first) % 2 == 0:
            if byte & 0x7F != 0x1B:
                return False
        elif not byte & 0x40:
            return False
    return True


def _counted(buffer: bytes, at: int) -> int:
    """How many of the 24 management bytes of a multiframe starting at `at` have the block and superblock expected."""
    return sum(buffer[at + 1 + 256 * n] >> 3 == ((n % 8) << 2 | n // 8) for n in range(24))


def find(buffer: bytes) -> int | None:
    """Where the first whole multiframe starts in a byte-aligned buffer."""
    for at in range(len(buffer) - MULTIFRAME + 1):
        if buffer[at] & 0x40 or buffer[at] & 0x7F == 0x1B:  # a ts0 byte of G.704
            if _framed(buffer, at, 4) and _counted(buffer, at) >= 22 and _framed(buffer, at):
                return at
    return None


def shifted(data: bytes, shift: int, invert: bool, before: int = 0) -> bytes:
    """`data` read `shift` bits later (the first bits come from the byte `before`), inverted when asked."""
    if shift:
        whole = before << 8 * len(data) | int.from_bytes(data, "big")
        data = (whole >> (8 - shift) & ((1 << 8 * len(data)) - 1)).to_bytes(len(data), "big")
    return data.translate(_INVERT) if invert else data


_INVERT = bytes(255 - value for value in range(256))
SEARCH = 3 * MULTIFRAME  # enough to hold a whole multiframe whatever the start


class Decoder:
    """Takes the bytes of a line as they come and gives (ETI(NI) frame, information) of each multiframe."""

    def __init__(self) -> None:
        self.raw = bytearray()      # not yet brought to byte alignment
        self.buffer = bytearray()   # aligned
        self.mode: tuple[int, bool] | None = None
        self.before = 0
        self.lost = 0               # times the alignment was lost or bytes did not belong to any multiframe

    def _lock(self) -> bool:
        if len(self.raw) < SEARCH:
            return False
        window = bytes(self.raw[:SEARCH])
        for shift in range(8):
            for invert in (False, True):
                aligned = shifted(window, shift, invert)
                if shift:
                    aligned = aligned[1:]  # its first byte lacks the bits before the buffer
                if find(aligned) is not None:
                    data = bytes(self.raw)
                    self.mode, self.before = (shift, invert), data[-1]
                    out = shifted(data, shift, invert)
                    self.buffer = bytearray(out[1:] if shift else out)
                    self.raw.clear()
                    return True
        del self.raw[:MULTIFRAME]
        self.lost += 1
        return False

    def feed(self, data: bytes):
        if self.mode is None:
            self.raw += data
            if not self._lock():
                return
        elif data:
            self.buffer += shifted(data, *self.mode, before=self.before)
            self.before = data[-1]
        yield from self._frames()

    def _frames(self):
        while len(self.buffer) >= MULTIFRAME:
            if _counted(self.buffer, 0) >= 12:
                yield decode(bytes(self.buffer[:MULTIFRAME]))
                del self.buffer[:MULTIFRAME]
                continue
            if len(self.buffer) < 2 * MULTIFRAME:
                return
            at = find(bytes(self.buffer))
            if at == 0:  # weak counters but the best there is
                yield decode(bytes(self.buffer[:MULTIFRAME]))
                at = MULTIFRAME
            else:
                self.lost += 1
            del self.buffer[:at if at else MULTIFRAME]

    def finish(self):
        """The multiframes still held when the line ends."""
        if self.mode is None and self.raw:
            # A short recording: search what there is.
            self.raw += bytes(max(0, SEARCH - len(self.raw)))
            if not self._lock():
                return
        yield from self._frames()
        if self.buffer:
            at = find(bytes(self.buffer))
            if at is not None:
                del self.buffer[:at]
                yield from self._frames()
