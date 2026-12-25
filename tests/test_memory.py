# =============================================================================
# SYNWAVE - tests/test_memory.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""What keeps the inspector small: EDI read in blocks and no option parser for a plain file."""
import io
import random
import unittest
from unittest import mock

from synwave_tools import edi, inspector


class Memory(unittest.TestCase):
    def test_a_plain_file_gets_the_same_options_as_argparse(self):
        import argparse

        seen = []
        parse = argparse.ArgumentParser.parse_args
        with mock.patch.object(argparse.ArgumentParser, "parse_args",
                               lambda self, args: seen.append(parse(self, args)) or seen[0]):
            inspector._options(["file.eti", "--json"])
        expected = {**vars(seen[0]), "json": False}
        plain = inspector._options(["file.eti"])
        self.assertEqual({name: getattr(plain, name) for name in expected}, expected)

    def test_edi_read_in_blocks_gives_the_same_pieces(self):
        af = b"AF" + (5).to_bytes(4, "big") + b"\x00" * 4 + b"AFxPF" + b"\x00\x00"
        data = b"junk" * 9 + af * 3 + b"AF\xff\xff\xff\xffyy" + af + b"PFzz" + af[:9]
        for block in (1, 2, 7, 13, 14, 31, 4096):
            self.assertEqual(list(edi.split_file(io.BytesIO(data), block)), list(edi.split(data)), block)
        noise = random.Random(7)
        for _ in range(200):
            data = b"".join(noise.choice((af, b"AF", b"PF", b"x", b"PF" + b"\x00" * 8 + b"\x00\x03abc\x00\x00"))
                            for _ in range(12))
            self.assertEqual(list(edi.split_file(io.BytesIO(data), noise.randint(1, 40))), list(edi.split(data)), data)


if __name__ == "__main__":
    unittest.main()
