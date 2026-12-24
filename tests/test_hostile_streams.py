# =============================================================================
# SYNWAVE - tests/test_hostile_streams.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Streams made to keep an analyzer busy or to write to the terminal."""
import unittest
from unittest import mock

from synwave_tools import edi, fic, frames, reed_solomon
from synwave_tools.crc import crc16


def fragment(count: int, k: int, payload: bytes) -> bytes:
    head = b"PF" + (1).to_bytes(2, "big") + (0).to_bytes(3, "big") + count.to_bytes(3, "big")
    head += (0x8000 | len(payload)).to_bytes(2, "big") + bytes([k, 0])
    return head + crc16(head).to_bytes(2, "big") + payload


class HostileStreams(unittest.TestCase):
    def test_chunks_that_no_sender_makes_are_not_repaired(self):
        for count, k in ((49, 1), (4096, 207)):
            analyzer = edi.Analyzer()
            analyzer.feed(fragment(count, k, b"\x01" * 16383))
            with mock.patch.object(reed_solomon, "repair", side_effect=AssertionError("repaired")):
                report = analyzer.report()
            self.assertEqual(report["transport"]["pft_packets_lost"], 1)

    def test_a_damaged_file_is_cut_at_every_mark(self):
        data = b"xxAF\xff\xff\xff\xffyyPFzz"
        self.assertEqual(list(edi.split(data)), [b"xx", b"AF\xff\xff\xff\xffyy", b"PFzz"])
        self.assertEqual(sum(1 for _ in edi.split(b"AF\xff\xff\xff\xff" * 100_000)), 100_000)

    def test_labels_do_not_write_control_characters(self):
        label = b"\x1b]0;x\x07\x1b[2J".ljust(16, b" ")
        data = (bytes([0x20 | 21, 0xF0, 0x10, 0x01]) + label + b"\xff\x00").ljust(30, b"\xff")
        block = data + crc16(data).to_bytes(2, "big")
        checker = frames.Checker()
        checker.feed(frames.Frame(count=0, count_modulus=250, frame_phase=0, mode_id=1, stat=0xFF, fic=block))
        report = checker.report("eti")
        self.assertIn("\x1b", report["ensemble"]["label"])
        self.assertNotIn("\x1b", frames.text_report(report))


if __name__ == "__main__":
    unittest.main()
