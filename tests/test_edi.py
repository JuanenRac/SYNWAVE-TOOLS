# =============================================================================
# SYNWAVE - tests/test_edi.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import random
import socket
import tempfile
import threading
import unittest
from pathlib import Path

import dab_samples as dab
from synwave_tools import edi, reed_solomon

FRAMES = 100


def analyse(pieces) -> dict:
    analyzer = edi.Analyzer()
    for piece in pieces:
        analyzer.feed(piece)
    return analyzer.report()


def codes(report: dict) -> set[str]:
    return {issue["code"] for issue in report["issues"]}


class Edi(unittest.TestCase):
    def test_clean_af(self):
        report = analyse(dab.af(i) for i in range(FRAMES))
        self.assertEqual((report["result"], report["warnings"]), ("PASS", 0), report["issues"])
        self.assertEqual(report["frames"], FRAMES)
        self.assertEqual(report["services"][0]["label"], "Test radio")
        self.assertEqual(report["time"]["first"], {"tsta": 0, "seconds_since_2000": 1000, "tai_utc": 37})

    def test_losses_duplicates_order_and_damage(self):
        packets = [dab.af(i) for i in range(FRAMES)]
        report = analyse(packets[:10] + packets[12:])
        self.assertEqual(report["transport"]["af_packets_lost"], 2)
        self.assertEqual(codes(report), {"af-loss"})
        self.assertIn("af-duplicate", codes(analyse(packets[:5] + packets[4:])))
        self.assertIn("af-order", codes(analyse(packets[:5] + [packets[2]] + packets[5:])))
        damaged = bytearray(packets[3])
        damaged[40] ^= 1
        self.assertIn("af-crc", codes(analyse(packets[:3] + [bytes(damaged)] + packets[4:])))

    def test_reed_solomon(self):
        rng = random.Random(3)
        data = bytes(rng.randrange(256) for _ in range(150))
        whole = bytearray(data + dab._parity(data))
        self.assertFalse(any(reed_solomon.syndromes(data + bytes(207 - 150) + whole[150:])))
        lost = rng.sample(range(198), 48)
        holed = bytearray(whole)
        for at in lost:
            holed[at] = 0
        self.assertTrue(reed_solomon.repair(holed, 150, lost))
        self.assertEqual(holed, whole)
        whole[0] ^= 1
        self.assertFalse(reed_solomon.repair(whole, 150, []))

    def test_pft_with_lost_and_shuffled_fragments(self):
        rng = random.Random(5)
        pieces = []
        for count in range(12):
            fragments = dab.pft(dab.af(count), count, fragments=12)
            if count % 3 == 1:
                del fragments[rng.randrange(len(fragments))]
            rng.shuffle(fragments)
            pieces += fragments
        report = analyse(pieces)
        self.assertEqual((report["result"], report["frames"]), ("PASS", 12), report["issues"])
        self.assertEqual(report["transport"]["pft_rebuilt_with_fec"], 4)
        self.assertEqual(report["transport"]["pft_packets_lost"], 0)

    def test_pft_beyond_repair(self):
        pieces = []
        for count in range(6):
            fragments = dab.pft(dab.af(count), count, fragments=12)
            pieces += fragments[6:] if count == 2 else fragments
        report = analyse(pieces)
        self.assertLessEqual({"pft-unrecoverable", "af-loss"}, codes(report))
        self.assertEqual(report["frames"], 5)

    def test_file_with_damage_between_packets(self):
        packets = [dab.af(i) for i in range(5)]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "a.edi")
            path.write_bytes(b"".join(packets))
            with contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(edi.main([str(path), "--strict"]), 0, text.getvalue())
            path.write_bytes(packets[0] + b"garbage" + packets[1] + packets[2][:30])
            with contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(edi.main([str(path)]), 1)
            self.assertIn("af-sync", text.getvalue())

    def test_udp_on_the_loopback(self):
        analyzer = edi.Analyzer()
        ready, port = threading.Event(), []
        thread = threading.Thread(target=edi.listen, args=(analyzer, "127.0.0.1:0", 5, 5.0,
                                                           lambda p: (port.append(p), ready.set())))
        thread.start()
        self.assertTrue(ready.wait(5))
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for count in range(5):
                sock.sendto(dab.af(count), ("127.0.0.1", port[0]))
        thread.join(10)
        self.assertEqual(analyzer.report()["frames"], 5)

    def test_random_bytes_never_raise(self):
        rng = random.Random(11)
        base = dab.af(0)
        fragment = dab.pft(base, 1)[0]
        for _ in range(200):
            for original in (base, fragment):
                data = bytearray(original)
                for _ in range(rng.randrange(1, 6)):
                    data[rng.randrange(len(data))] = rng.randrange(256)
                analyse([bytes(data[:rng.randrange(1, len(data) + 1)]), bytes(data)])
                list(edi.split(bytes(data)))
        # a valid wrapper around a random TAG packet
        from synwave_tools.crc import crc16

        for _ in range(300):
            body = base[10:-2]
            damaged = bytearray(body)
            for _ in range(rng.randrange(1, 6)):
                damaged[rng.randrange(60)] = rng.randrange(256)
            head = base[:10] + bytes(damaged)
            analyse([head + crc16(head).to_bytes(2, "big")])


if __name__ == "__main__":
    unittest.main()
