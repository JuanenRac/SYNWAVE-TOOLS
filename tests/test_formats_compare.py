# =============================================================================
# SYNWAVE - tests/test_formats_compare.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The comparison of tools/formats_check.py lines the frames up by their count. Invented frames, no other program."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import formats_check  # noqa: E402


def frame(number: int, data: bytes = b"") -> tuple:
    return (number % 250, number % 8, 1, b"fic", [(1, 0, 0, data or number.to_bytes(2, "big"))])


class DifferencesTest(unittest.TestCase):
    theirs = [frame(n) for n in range(600)]

    def found(self, got: list) -> tuple:
        return formats_check.differences(got, self.theirs)[:4]

    def test_equal_from_a_later_frame(self):
        self.assertEqual(self.found(self.theirs[3:590]), (3, 587, 0, 0))

    def test_an_extra_frame_moves_nothing(self):
        for extra in (frame(4), frame(99999, b"own")):
            got = self.theirs[2:5] + [extra] + self.theirs[5:590]
            self.assertEqual(self.found(got), (2, 588, 1, 0))

    def test_a_missing_and_a_damaged_frame_are_counted(self):
        got = self.theirs[:100] + self.theirs[101:]
        self.assertEqual(self.found(got), (0, 599, 0, 1))
        got = self.theirs[:100] + [frame(100, b"bad")] + self.theirs[101:]
        self.assertEqual(self.found(got), (0, 599, 1, 1))

    def test_nothing_in_common(self):
        self.assertEqual(self.found([frame(n, b"other") for n in range(30)]), (0, 0, 30, 0))


if __name__ == "__main__":
    unittest.main()
