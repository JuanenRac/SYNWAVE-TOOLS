# =============================================================================
# SYNWAVE - tests/test_decoder.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path

import dab_samples as dab
import dabplus_samples as plus
from synwave_tools import decoder, edi, superframe
from synwave_tools.pad import PadDecoder

LABEL = "Simulated artist - Simulated title"
TAGS = [(4, 0, 15), (1, 19, 14)]
PICTURE = b"\x89PNG\r\n\x1a\n" + bytes(range(200)) * 2


def programme() -> list[bytes]:
    groups = plus.label_groups(LABEL) + [plus.tags_group(TAGS)]
    pads = [part for group in groups for part in plus.group_fields(2, 3, group)]
    return pads + plus.mot_fields(plus.mot_groups("../slide one.png", PICTURE))


def codes(report: dict) -> set[str]:
    return {issue["code"] for issue in report["issues"]}


class Superframe(unittest.TestCase):
    def test_reed_solomon_corrects_five_bytes_and_no_more(self):
        rng = random.Random(3)
        for _ in range(100):
            data = bytes(rng.randrange(256) for _ in range(110))
            clean = data + plus.parity(data)
            for errors in range(6):
                word = bytearray(clean)
                for at in rng.sample(range(120), errors):
                    word[at] ^= rng.randrange(1, 256)
                self.assertEqual(superframe.correct(word), errors)
                self.assertEqual(word, clean)
        word = bytearray(clean)
        for at in range(0, 60, 10):
            word[at] ^= 0x55
        damaged = bytes(word)
        if superframe.correct(word) is None:
            self.assertEqual(bytes(word), damaged)
        else:  # beyond the reach of the code it may find another word, never the original one
            self.assertNotEqual(bytes(word), clean)

    def test_programme_and_its_data(self):
        pads = programme()
        data = plus.stream(pads, superframes=30)
        report, units, received = decoder.decode(data, plus.BITRATE)
        self.assertEqual((report["result"], report["errors"], report["warnings"]), ("PASS", 0, 0), report["issues"])
        self.assertEqual(report["counts"]["superframes"], 30)
        self.assertEqual(report["counts"]["access_units"], 180)
        self.assertEqual(units[:6], plus.units_with(pads[:6]))
        self.assertEqual((report["audio"]["dac_rate_hz"], report["audio"]["sbr"], report["audio"]["decoded"]),
                         (48000, False, False))
        label = report["pad"]["labels"][0]
        self.assertEqual((len(report["pad"]["labels"]), label["text"], label["item_running"]), (1, LABEL, True))
        self.assertEqual([(t["name"], t["text"]) for t in label["tags"]],
                         [("ITEM.ARTIST", "Simulated artist"), ("ITEM.TITLE", "Simulated title")])
        self.assertEqual(len(report["pad"]["slides"]), 1, "a repeated picture is kept once")
        self.assertEqual(received.slides[0]["data"], PICTURE)
        self.assertEqual(received.slides[0]["file"], "slide-001-slide_one.png")

    def test_damage(self):
        data = bytearray(plus.stream(programme(), superframes=10))
        for at in (5, 100, 700):
            data[960 * 2 + at] ^= 0xFF
        report = decoder.decode(bytes(data), plus.BITRATE)[0]
        self.assertEqual((report["errors"], report["counts"]["superframes"]), (0, 10))
        self.assertEqual(report["counts"]["bytes_corrected"], 3)
        self.assertEqual(codes(report), {"reed-solomon-corrected"})
        data[960 * 4:960 * 4 + 200] = bytes(200)
        report = decoder.decode(bytes(data), plus.BITRATE)[0]
        self.assertIn("superframe-lost", codes(report))
        self.assertEqual((report["result"], report["counts"]["superframes"]), ("FAIL", 9))

    def test_a_wrong_access_unit_crc_and_bad_parameters(self):
        units = plus.units_with([])
        block = bytearray(plus.build(units))
        block[11 + 20] ^= 1  # inside the first access unit, with the parity made again
        for row in range(8):
            block[880 + row::8] = plus.parity(bytes(block[row:880:8]))
        report = decoder.decode(bytes(block), plus.BITRATE)[0]
        self.assertIn("access-unit-crc", codes(report))
        odd = decoder.decode(plus.build(units, flags=0x58), plus.BITRATE)[0]  # PS without SBR
        self.assertIn("audio-parameters", codes(odd))

    def test_synchronisation_and_what_is_not_dabplus(self):
        data = plus.stream([], superframes=3)
        report = decoder.decode(data[192 * 2:], plus.BITRATE)[0]
        self.assertEqual((report["errors"], report["counts"]["superframes"]), (0, 2))
        self.assertIn("late-synchronisation", codes(report))
        for other in (bytes(960 * 3), data[:100], b""):
            self.assertIn("no-superframe", codes(decoder.decode(other, plus.BITRATE)[0]))
        with self.assertRaises(ValueError):
            decoder.decode(data, 7)

    def test_random_input_never_raises(self):
        rng = random.Random(11)
        for _ in range(3000):
            reader = PadDecoder()
            for _ in range(rng.randrange(1, 30)):
                pad = bytearray(rng.randrange(256) for _ in range(rng.randrange(0, 60)))
                if len(pad) >= 2 and rng.random() < 0.8:
                    pad[-2], pad[-1] = rng.choice((0x10, 0x20)), rng.choice((0, 2))
                reader.feed(bytes(pad))
        for _ in range(200):  # groups with a right CRC and random content
            body = bytes(rng.randrange(256) for _ in range(rng.randrange(1, 60)))
            reader = PadDecoder()
            for pad in plus.mot_fields([plus.with_crc(bytes([0x73 + rng.randrange(2)]) + body)]):
                reader.feed(pad)
            for pad in plus.group_fields(2, 3, plus.with_crc(bytes([rng.randrange(256)]) + body[:17])):
                reader.feed(pad)
            head = plus.mot_groups("a.png", PICTURE[:20], segment=64)
            raw = bytearray(head[0][:-2])
            raw[rng.randrange(2, len(raw))] ^= rng.randrange(1, 256)
            for pad in plus.mot_fields([plus.with_crc(bytes(raw)), head[1]]):
                reader.feed(pad)
        for _ in range(50):
            decoder.decode(bytes(rng.randrange(256) for _ in range(960 * 2)), plus.BITRATE)

    def test_short_xpad_clear_display_and_missing_length(self):
        reader = PadDecoder()
        group = plus.label_groups("Short")[0]
        reader.feed(plus.field(bytes([2]) + group[:3], indicator=1))
        for at in range(3, len(group), 4):
            reader.feed(plus.field(group[at:at + 4].ljust(4, b"\x00"), indicator=1, contents=False))
        reader.feed(plus.sub_field(2, plus.with_crc(bytes([0x71, 0]))))
        reader.feed(plus.sub_field(12, b"abc"))
        self.assertEqual([label["text"] for label in reader.labels], ["Short"])
        self.assertEqual((reader.cleared, reader.errors), (1, {"mot-without-length": 1}))

    def test_a_field_without_contents_indicators_is_as_long_as_the_one_before(self):
        # As ODR-PadEnc writes a long picture: one field with its indicators, then fields that are all data.
        reader = PadDecoder()
        for group in plus.mot_groups("a.png", PICTURE, segment=200):
            reader.feed(plus.sub_field(1, plus.with_crc(len(group).to_bytes(2, "big")), 4))
            reader.feed(plus.sub_field(12, group[:16]))
            for at in range(16, len(group), 18):  # 16 of data, one indicator and the end marker
                reader.feed(plus.field(group[at:at + 18].ljust(18, b"\x00"), contents=False))
        self.assertEqual(reader.errors, {})
        self.assertEqual([slide["data"] for slide in reader.slides], [PICTURE])

    def test_command_line_from_eti_and_edi(self):
        data = plus.stream(programme(), superframes=20)
        frames = [data[at:at + 192] for at in range(0, len(data), 192)]
        with tempfile.TemporaryDirectory() as folder:
            eti_file, raw, out = Path(folder, "a.eti"), Path(folder, "sub.bin"), Path(folder, "out")
            eti_file.write_bytes(b"".join(dab.eti(i, data=frame) for i, frame in enumerate(frames)))
            text = io.StringIO()
            with contextlib.redirect_stdout(text):
                status = decoder.main([str(eti_file), "--subchannel", str(dab.SUB_CHANNEL), "--out", str(out), "--json"])
            report = json.loads(text.getvalue())
            self.assertEqual((status, report["result"], report["eti"]["result"]), (0, "PASS", "PASS"), report["issues"])
            self.assertEqual((out / "slide-001-slide_one.png").read_bytes(), PICTURE)
            self.assertIn("ITEM.TITLE: Simulated title", (out / "dls.txt").read_text(encoding="utf-8"))
            units = (out / "access_units.bin").read_bytes()
            self.assertEqual(int.from_bytes(units[:2], "big"), len(plus.units_with([])[0]))
            raw.write_bytes(data)
            with contextlib.redirect_stdout(io.StringIO()) as text:
                self.assertEqual(decoder.main([str(raw), "--bitrate", "64"]), 0)
                self.assertEqual(decoder.main([str(eti_file), "--subchannel", "9"]), 2)
                self.assertEqual(decoder.main([str(Path(folder, "missing")), "--bitrate", "64"]), 2)
            self.assertIn("label: " + LABEL, text.getvalue())
            edi_file = Path(folder, "a.edi")
            edi_file.write_bytes(b"".join(dab.af(i) for i in range(10)))
            with contextlib.redirect_stdout(io.StringIO()):
                edi.main([str(edi_file), "--extract", str(dab.SUB_CHANNEL), str(raw)])
            self.assertEqual(raw.read_bytes(), b"".join(dab.payload_data(i) for i in range(10)))


if __name__ == "__main__":
    unittest.main()
