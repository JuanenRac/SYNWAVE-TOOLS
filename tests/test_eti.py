# =============================================================================
# SYNWAVE - tests/test_eti.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import dab_samples as dab
from synwave_tools import eti
from synwave_tools.crc import crc16
from synwave_tools.frames import Issues

FRAMES = 100


def stream(count: int = FRAMES) -> bytes:
    return b"".join(dab.eti(i) for i in range(count))


def analyse(data: bytes) -> dict:
    return eti.analyse(io.BytesIO(data))


def codes(report: dict) -> set[str]:
    return {issue["code"] for issue in report["issues"]}


class Eti(unittest.TestCase):
    def test_crc_check_value(self):
        self.assertEqual(crc16(b"123456789"), 0xD64E)

    def test_a_clean_stream_passes(self):
        report = analyse(stream())
        self.assertEqual((report["result"], report["errors"], report["warnings"]), ("PASS", 0, 0), report["issues"])
        self.assertEqual(report["frames"], FRAMES)
        self.assertEqual((report["ensemble"]["eid"], report["ensemble"]["label"]), (dab.EID, "Test ensemble"))
        row = report["sub_channels"][0]
        self.assertEqual((row["id"], row["bitrate_kbps"], row["fig"]["size"]), (dab.SUB_CHANNEL, 64, 48))
        self.assertEqual(report["services"][0]["label"], "Test radio")
        self.assertEqual(report["services"][0]["short_label"], "Test")
        self.assertEqual(report["time"]["stamped_frames"], FRAMES)

    def test_damage_is_named(self):
        for offset, code in ((1, "frame-sync"), (5, "header-crc"), (20, "data-crc"), (6000, "padding")):
            data = bytearray(stream())
            data[6144 * 10 + offset] ^= 0x01
            self.assertIn(code, codes(analyse(bytes(data))), offset)

    def test_a_lost_frame_and_a_cut_file(self):
        frames = [dab.eti(i) for i in range(FRAMES)]
        del frames[50]
        report = analyse(b"".join(frames))
        self.assertLessEqual({"frame-count", "frame-phase", "tist-step", "sync-alternation"}, codes(report))
        self.assertIn("truncated-frame", codes(analyse(stream(3)[:-1])))
        self.assertIn("no-frames", codes(analyse(b"")))

    def test_bad_fic(self):
        broken = bytearray(dab.fic(0))
        broken[40] ^= 0xFF
        report = analyse(dab.eti(0, fic_data=bytes(broken)) + stream()[6144:])
        self.assertIn("fib-crc", codes(report))
        wrong_size = b"".join(dab.eti(i, fic_data=dab.fic(i, size=47)) for i in range(FRAMES))
        self.assertIn("sub-channel-size", codes(analyse(wrong_size)))

    def test_a_short_stream_does_not_demand_every_label(self):
        empty = dab.fib() * 3
        report = analyse(b"".join(dab.eti(i, fic_data=empty) for i in range(4)))
        self.assertEqual(report["result"], "PASS")
        long = analyse(b"".join(dab.eti(i, fic_data=empty) for i in range(FRAMES)))
        self.assertLessEqual({"no-ensemble-label", "sub-channel-not-described", "no-services"}, codes(long))

    def test_each_sub_channel_keeps_its_own_issue(self):
        issues = Issues()
        for message in ("sub-channel 1 is silent", "sub-channel 5 is silent", "sub-channel 1 is silent"):
            issues.add("info", "silent-sub-channel", message)
        self.assertEqual([entry["count"] for entry in issues.found.values()], [2, 1])

    def test_random_bytes_never_raise(self):
        import random

        rng = random.Random(7)
        for _ in range(300):
            data = bytearray(dab.eti(rng.randrange(8)))
            for _ in range(rng.randrange(1, 8)):
                data[rng.randrange(200)] = rng.randrange(256)
            analyse(bytes(data))
            body = bytes(rng.randrange(256) for _ in range(30))
            fib = body + crc16(body).to_bytes(2, "big")
            analyse(dab.eti(0, fic_data=fib * 3))

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path, out = Path(folder, "a.eti"), Path(folder, "sub.bin")
            path.write_bytes(stream())
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                self.assertEqual(eti.main([str(path), "--json", "--extract", str(dab.SUB_CHANNEL), str(out)]), 0)
            self.assertEqual(json.loads(text.getvalue())["result"], "PASS")
            self.assertEqual(out.read_bytes(), b"".join(dab.payload_data(i) for i in range(FRAMES)))
            with contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(eti.main([str(path)]), 0)
                self.assertEqual(eti.main([str(Path(folder, "missing"))]), 2)
            self.assertIn("ETI=PASS errors=0", text.getvalue())


if __name__ == "__main__":
    unittest.main()
