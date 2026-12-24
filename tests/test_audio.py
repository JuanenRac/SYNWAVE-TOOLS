# =============================================================================
# SYNWAVE - tests/test_audio.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""DAB (Layer II) sound and PAD, the LOAS framing of DAB+ and the external AAC command. Simulated data."""
from __future__ import annotations

import io
import json
import math
import random
import struct
import sys
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import dabplus_samples
import mp2_samples
from synwave_tools import decoder, loas, mp2

DELAY = 481  # samples of the two filter banks together


def tone(hz: float, samples: int, rate: int, level: float = 0.4) -> list[float]:
    return [level * math.sin(2 * math.pi * hz * i / rate) for i in range(samples)]


def channels_of(pcm: bytes, count: int) -> list[list[float]]:
    values = [v / 32768 for v in struct.unpack(f"<{len(pcm) // 2}h", pcm)]
    return [values[i::count] for i in range(count)]


def snr(sent: list[float], got: list[float]) -> float:
    pairs = [(sent[i], got[i + DELAY]) for i in range(1000, min(len(sent), len(got) - DELAY))]
    noise = sum((a - b) ** 2 for a, b in pairs) or 1e-30
    return 10 * math.log10(sum(a * a for a, _ in pairs) / noise)


def cli(arguments: list[str]) -> tuple[int, str]:
    out = io.StringIO()
    with redirect_stdout(out):
        code = decoder.main(arguments)
    return code, out.getvalue()


class LayerTwo(unittest.TestCase):
    def check_sound(self, rate: int, bitrate: int, mode: int, at_least: float, tones=(200, 500), wanted=15) -> None:
        count = 1 if mode == 3 else 2
        samples = 1152 * 4
        sent = [tone(hz, samples, rate) for hz in tones[:count]]
        stream = mp2_samples.encode(sent, rate, bitrate, mode, wanted)
        result = mp2.decode(stream, bitrate)
        self.assertEqual({key: value for key, value in result.problems.items() if key[0] != "info"}, {})
        self.assertEqual(result.counts["frames"], 4)
        got = channels_of(bytes(result.pcm), count)
        self.assertEqual(len(got[0]), samples)
        for original, decoded in zip(sent, got):
            self.assertGreater(snr(original, decoded), at_least, (rate, bitrate, mode))

    def test_sound_at_48_khz(self) -> None:
        self.check_sound(48000, 192, 0, 60)
        self.check_sound(48000, 160, 1, 30, (3400, 3400), 8)  # joint stereo: subband 4 shares its samples
        self.check_sound(48000, 192, 2, 60)

    def test_sound_of_the_small_table_and_at_24_khz(self) -> None:
        self.check_sound(48000, 48, 3, 40, (300,), 10)
        self.check_sound(24000, 64, 3, 40, (200,), 10)

    def test_samples_that_travel_three_in_one_code(self) -> None:
        for wanted in (1, 2, 4):
            stream = mp2_samples.encode([tone(300, 2304, 48000)], 48000, 96, 3, wanted)
            result = mp2.decode(stream, 96)
            self.assertEqual(result.problems, {})
            self.assertGreater(max(channels_of(bytes(result.pcm), 1)[0]), 0.2)

    def test_damaged_frame_is_silence_and_reported(self) -> None:
        stream = bytearray(mp2_samples.encode([tone(997, 1152 * 3, 48000)], 48000, 96, 3))
        stream[288 + 7] ^= 0xFF  # bit allocation of the second frame: under the CRC
        report, result = decoder.decode_dab(bytes(stream), 96)
        self.assertEqual((report["result"], result.counts["frames"], result.counts["frames_muted"]), ("FAIL", 3, 1))
        self.assertEqual(len(result.pcm), 3 * 1152 * 2)
        self.assertEqual(set(channels_of(bytes(result.pcm), 1)[0][1152 + 600:2304]), {0.0})

    def test_lost_bytes_and_a_late_start(self) -> None:
        stream = mp2_samples.encode([tone(997, 1152 * 5, 48000)], 48000, 96, 3)
        report, result = decoder.decode_dab(stream[100:], 96)
        self.assertEqual((report["result"], result.counts["frames"]), ("PASS", 4))
        report, result = decoder.decode_dab(stream[:600] + stream[700:], 96)
        self.assertEqual((report["result"], result.counts["losses_of_synchronisation"]), ("FAIL", 1))

    def test_random_input_does_not_stop_it(self) -> None:
        random.seed(5)
        for _ in range(30):
            data = bytes([0xFF, 0xFC, 0x64, 0xC0]) + bytes(random.getrandbits(8) for _ in range(600))
            decoder.decode_dab(data, 96)
        report, _ = decoder.decode_dab(bytes(1000), 96)
        self.assertEqual(report["result"], "FAIL")

    def test_label_and_slideshow_in_the_frames(self) -> None:
        image = b"\x89PNG\r\n\x1a\n" + bytes(range(200))
        groups = dabplus_samples.label_groups("Simulated label")
        fields = [dabplus_samples.group_fields(2, 3, group) for group in groups]
        fields = [one for some in fields for one in some]
        fields += dabplus_samples.mot_fields(dabplus_samples.mot_groups("sim.png", image))
        for bitrate, mode in ((48, 3), (192, 0)):  # two and four bytes of scale factor CRC
            sound = [tone(997, 1152 * len(fields), 48000)] * (1 if mode == 3 else 2)
            stream = mp2_samples.with_pad(mp2_samples.encode(sound, 48000, bitrate, mode, 3), fields)
            report, result = decoder.decode_dab(stream, bitrate)
            self.assertEqual([label["text"] for label in report["pad"]["labels"]], ["Simulated label"])
            self.assertEqual([slide["data"] for slide in result.pads.slides], [image])
            self.assertEqual(report["warnings"], 0, report["issues"])


@unittest.skipUnless(mp2.np is not None, "NumPy is not installed")
class ArrayFilter(unittest.TestCase):
    def test_the_same_samples_as_plain_python(self) -> None:
        random.seed(11)
        for rate, bitrate, mode in ((48000, 128, 0), (48000, 192, 1), (48000, 48, 3), (24000, 64, 3)):
            sound = [[random.uniform(-1, 1) for _ in range(1152 * 6)] for _ in range(1 if mode == 3 else 2)]
            stream = bytearray(mp2_samples.encode(sound, rate, bitrate, mode))
            stream[3 * rate // 48000 * bitrate + 7] ^= 0xFF  # one damaged frame: silence, and the filter goes on
            fast = mp2.decode(bytes(stream), bitrate)
            with mock.patch.object(mp2, "np", None):
                plain = mp2.decode(bytes(stream), bitrate)
            self.assertGreater(len(fast.pcm), 1152 * 4)
            self.assertEqual(bytes(fast.pcm), bytes(plain.pcm), (rate, bitrate, mode))
            self.assertEqual((fast.counts, fast.problems), (plain.counts, plain.problems))


class CommandLine(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.at = Path(self.folder.name)

    def test_dab_to_wav(self) -> None:
        source = self.at / "sub.mp2"
        source.write_bytes(mp2_samples.encode([tone(997, 2304, 48000)] * 2, 48000, 192, 0))
        code, text = cli([str(source), "--bitrate", "192", "--out", str(self.at / "out")])
        self.assertEqual(code, 0, text)
        self.assertIn("DAB=PASS", text)
        with wave.open(str(self.at / "out" / "audio.wav"), "rb") as sound:
            self.assertEqual((sound.getnchannels(), sound.getframerate(), sound.getnframes()), (2, 48000, 2304))
        report = json.loads((self.at / "out" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual((report["codec"], report["audio"]["decoded"]), ("dab", True))

    def test_dab_plus_goes_to_an_external_decoder(self) -> None:
        source = self.at / "sub.dabp"
        source.write_bytes(dabplus_samples.stream([], 2))
        stand_in = self.at / "stand in.py"  # not a decoder: it copies, to see what it is given
        stand_in.write_text("import shutil, sys\nshutil.copyfile(sys.argv[1], sys.argv[2])\n", encoding="utf-8")
        command = f'"{Path(sys.executable).as_posix()}" "{stand_in.as_posix()}" {{input}} {{output}}'
        out = self.at / "out"
        code, text = cli([str(source), "--bitrate", "64", "--out", str(out), "--aac-command", command])
        self.assertEqual(code, 0, text)
        self.assertEqual((out / "audio.wav").read_bytes(), (out / "audio.loas").read_bytes())
        self.assertIn('"decoded": true', (out / "report.json").read_text(encoding="utf-8"))
        code, text = cli([str(source), "--bitrate", "64", "--out", str(out), "--aac-command", command + " "])
        self.assertEqual(code, 0, text)
        code, text = cli([str(source), "--bitrate", "64", "--out", str(out), "--aac-command", "nothing {input}"])
        self.assertEqual(code, 2, text)

    def test_loas_holds_the_access_units(self) -> None:
        units = [bytes([1, 2, 3]), bytes(600), bytes([9]) * 255]
        data = loas.stream(units, 48000, False, True, False)
        at, got = 0, []
        for unit in units:
            head = int.from_bytes(data[at:at + 3], "big")
            self.assertEqual(head >> 13, 0x2B7)
            element = data[at + 3:at + 3 + (head & 0x1FFF)]
            bits = "".join(f"{byte:08b}" for byte in element)
            # not the same settings again, version 0, one stream, AAC LC, 48 kHz, stereo, 960 samples, variable rate
            settings = "0" "0" "1" "000000" "0000" "000" "00010" "0011" "0010" "1" "0" "0" "000" "11111111" "0" "0"
            self.assertTrue(bits.startswith(settings), bits[:60])
            rest, length = bits[len(settings):], 0
            while True:
                part, rest = int(rest[:8], 2), rest[8:]
                length += part
                if part < 255:
                    break
            got.append(bytes(int(rest[i:i + 8], 2) for i in range(0, 8 * length, 8)))
            at += 3 + len(element)
        self.assertEqual((got, at), (units, len(data)))
        he = "".join(f"{byte:08b}" for byte in loas.stream([b"x"], 48000, True, False, True)[3:])
        # PS, core 24 kHz, mono core, output 48 kHz, AAC LC underneath, 960 samples
        self.assertTrue(he[16:].startswith("11101" "0110" "0001" "0011" "00010" "1"), he[:50])


if __name__ == "__main__":
    unittest.main()
