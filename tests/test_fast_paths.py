# =============================================================================
# SYNWAVE - tests/test_fast_paths.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The shorter ways of the analyzers and the receiver give what the long ones give (random, simulated data)."""
import io
import random
import unittest

import dab_samples as dab
from synwave_tools import inspector, mp2, superframe
from synwave_tools.crc import crc16


def crc_bit_by_bit(data: bytes, value: int, polynomial: int) -> int:
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            value = ((value << 1) ^ polynomial) if value & 0x8000 else value << 1
            value &= 0xFFFF
    return value


class FastPathTest(unittest.TestCase):
    def setUp(self):
        self.random = random.Random(11)

    def test_the_checksums(self):
        for size in range(0, 200, 3):
            data = self.random.randbytes(size)
            self.assertEqual(crc16(data), crc_bit_by_bit(data, 0xFFFF, 0x1021) ^ 0xFFFF)
            self.assertEqual(superframe.fire_code(data), crc_bit_by_bit(data, 0, 0x782F))
        self.assertEqual(crc16(b"123456789"), 0xD64E)

    def test_the_crc_of_a_layer_two_frame(self):
        for bits in range(1, 200):
            data = self.random.randbytes(64)
            register = 0xFFFF
            for i in [*range(16, 32), *range(48, 48 + bits)]:
                top = (register >> 15) ^ (data[i // 8] >> (7 - i % 8) & 1)
                register = (register << 1) & 0xFFFF
                if top:
                    register ^= 0x8005
            self.assertEqual(mp2.frame_crc(data, bits), register, bits)

    def test_a_code_word_is_intact_only_without_syndromes(self):
        feedback = superframe._FEEDBACK
        for _ in range(100):
            data = self.random.randbytes(superframe.DATA)
            register = 0
            for byte in data:
                register = ((register << 8) & ((1 << 80) - 1)) ^ feedback[(register >> 72) ^ byte]
            word = bytearray(data + register.to_bytes(10, "big"))
            self.assertTrue(superframe._intact(word))
            self.assertFalse(any(superframe._syndromes(word)))
            word[self.random.randrange(superframe.WORD)] ^= 1 + self.random.randrange(255)
            self.assertFalse(superframe._intact(word))
            self.assertEqual(superframe.correct(word), 1)
            self.assertEqual(word[: superframe.DATA], data)

    def test_a_repeated_fig_is_reported_as_a_new_one_would_be(self):
        def fib(value: int) -> bytes:  # FIG 0/10, the date and time: the first and the last one are kept
            return dab.fib(dab.fig(0, bytes([10]) + (60000 << 14 | value).to_bytes(4, "big")))

        stream = b"".join(dab.eti(n, fic_data=fib(v) + fib(v) + fib(v)) for n, v in enumerate((1, 2, 1, 3, 3, 2)))
        kept = inspector.Inspector(listing=True)
        forgetful = inspector.Inspector(listing=True)
        report = inspector.inspect(io.BytesIO(stream), kept)
        original = inspector.MAX_CACHED
        try:
            inspector.MAX_CACHED = 0
            plain = inspector.inspect(io.BytesIO(stream), forgetful)
        finally:
            inspector.MAX_CACHED = original
        self.assertEqual(report, plain)
        self.assertEqual([entry["minutes"] for entry in report["signalling"]["0/10"]], [1, 2])


if __name__ == "__main__":
    unittest.main()
