# =============================================================================
# SYNWAVE - tests/test_receiver.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import dab_samples as dab
import dabplus_samples as plus
import mp2_samples
from synwave_tools import aac, decoder, loas, mp2, receiver
from synwave_tools.pad import PadDecoder

LABEL = "Simulated artist - Simulated title"


class FakeAac:
    """Stands for libfaad2: every access unit gives 20 ms of a constant level (simulated, no audio)."""

    def __init__(self, library, dac_rate_hz, sbr, stereo):
        self.settings = (dac_rate_hz, sbr, stereo)

    def decode(self, unit):
        return struct.pack("<h", 1000) * 2 * 960, 48000, 2

    def close(self):
        pass


def dab_plus_audio(superframes: int = 24) -> bytes:
    pads = [part for group in plus.label_groups(LABEL) for part in plus.group_fields(2, 3, group)]
    return plus.stream(pads, superframes=superframes)


def dab_plus_eti(frames: int = 120) -> bytes:
    audio, size = dab_plus_audio(frames // 5), 3 * dab.BITRATE
    return b"".join(dab.eti(n, data=audio[n * size:(n + 1) * size]) for n in range(frames))


def dab_fic(count: int) -> bytes:
    """The FIC of dab_samples with a DAB (layer II) audio component in place of the DAB+ one."""
    fibs = dab.fic(count)
    head = bytes([2, dab.SID >> 8, dab.SID & 0xFF, 1])
    body = fibs[:30].replace(head + bytes([63]), head + bytes([0]))
    return body + dab.crc16(body).to_bytes(2, "big") + fibs[32:]


def mp2_eti(frames: int = 100) -> bytes:
    tone = [0.5 * math.sin(2 * math.pi * 1000 * n / 48000) for n in range(1152 * frames + 1152)]
    audio = mp2_samples.encode([tone], bitrate=dab.BITRATE, mode=3)
    size = 3 * dab.BITRATE
    return b"".join(dab.eti(n, fic_data=dab_fic(n), data=audio[n * size:(n + 1) * size]) for n in range(frames))


def run(arguments: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = receiver.main(arguments)
    return code, out.getvalue(), err.getvalue()


def fake_library():
    return mock.patch.multiple(aac, Decoder=FakeAac, load=lambda: object())


class ReceiverTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def save(self, name: str, data: bytes) -> str:
        path = self.folder / name
        path.write_bytes(data)
        return str(path)

    def test_list_of_services(self):
        code, out, _ = run([self.save("a.eti", dab_plus_eti(200)), "--list", "--json"])
        self.assertEqual(code, 0)
        listed = json.loads(out)
        self.assertEqual(listed["ensemble"], {"eid": 0x4FFF, "label": "Test ensemble"})
        self.assertEqual(listed["services"][0]["label"], "Test radio")
        self.assertEqual(listed["services"][0]["components"],
                         [{"sub_channel": 3, "primary": True, "codec": "dab+", "bitrate_kbps": 64}])

    def test_dab_sound_levels_and_untouched_frames(self):
        stream = mp2_eti()
        target, kept = self.folder / "a.wav", self.folder / "a.mp2"
        code, out, _ = run([self.save("a.eti", stream), "--service", "test RADIO", "--wav", str(target),
                            "--untouched", str(kept), "--meter", "0.5", "--json"])
        report = json.loads(out[out.index("\n{") + 1:])
        self.assertEqual((code, report["codec"], report["service"]["sid"]), (0, "dab", 0x4001), out)
        self.assertEqual(out.count("level "), 4)
        with wave.open(str(target)) as sound:
            self.assertEqual((sound.getframerate(), sound.getnchannels(), sound.getnframes()), (48000, 1, 1152 * 100))
            written = sound.readframes(sound.getnframes())
        values = struct.unpack(f"<{len(written) // 2}h", written)
        peak = 20 * math.log10(max(map(abs, values)) / 32768)
        rms = 20 * math.log10(math.sqrt(sum(v * v for v in values) / len(values)) / 32768)
        self.assertEqual(report["audio"]["peak_dbfs"], [round(peak, 1)])
        self.assertEqual(report["audio"]["rms_dbfs"], [round(rms, 1)])
        self.assertGreater(peak, -30)
        # The same sound and bytes as the reader of one sub-channel, which takes it all at once.
        data, bitrate, _ = decoder.subchannel_of_eti(io.BytesIO(stream), 3)
        self.assertEqual(written, bytes(mp2.decode(data, bitrate).pcm))
        self.assertEqual(kept.read_bytes(), data)

    def test_dab_plus_through_the_decoder_library(self):
        source = self.save("a.eti", dab_plus_eti())
        target, kept = self.folder / "a.pcm", self.folder / "a.loas"
        with fake_library():
            code, out, _ = run([source, "--subchannel", "3", "--pcm", str(target), "--untouched", str(kept),
                                "--out", str(self.folder / "out")])
        self.assertEqual(code, 0, out)
        self.assertIn(f"label: {LABEL}", out)
        self.assertEqual(target.stat().st_size, 24 * 6 * 960 * 4)  # 24 super frames of six access units
        self.assertEqual((self.folder / "out" / "dls.txt").read_text(encoding="utf-8").strip(), LABEL)
        units = decoder.decode(dab_plus_audio(), 64)[1]
        self.assertEqual(kept.read_bytes(), loas.stream(units, 48000, False, True, False))

    def test_first_service_and_a_component_that_is_not_there(self):
        source = self.save("a.eti", mp2_eti())
        self.assertIn("playing Test radio", run([source, "--first"])[1])
        code, _, err = run([source, "--service", "4001", "--component", "1"])
        self.assertEqual(code, 2)
        self.assertIn("Test radio", err)

    def test_missing_frames_keep_the_time(self):
        stream = mp2_eti()
        target = self.folder / "a.wav"
        run([self.save("a.eti", stream[:6144 * 40] + stream[6144 * 50:]), "--wav", str(target)])
        with wave.open(str(target)) as sound:
            self.assertEqual(sound.getnframes(), 1152 * 100)

    def test_without_an_aac_decoder(self):
        source = self.save("a.eti", dab_plus_eti())
        with mock.patch.object(aac, "load", lambda: None):
            code, out, _ = run([source])
            self.assertEqual(code, 0)
            self.assertIn("no-aac-decoder", out)
            self.assertIn(f"label: {LABEL}", out)
            code, _, err = run([source, "--wav", str(self.folder / "a.wav")])
        self.assertEqual(code, 2)
        self.assertIn("libfaad2", err)

    def test_edi_and_sound_to_standard_output(self):
        audio = dab_plus_audio(20)
        with mock.patch.object(dab, "payload_data", lambda n: audio[n * 192:(n + 1) * 192]):
            source = self.save("a.edi", b"".join(dab.af(n) for n in range(100)))
        buffer, err = io.BytesIO(), io.StringIO()
        with fake_library(), mock.patch("sys.stdout", mock.Mock(buffer=buffer)), contextlib.redirect_stderr(err):
            code = receiver.main([source, "--service", "4001", "--wav", "-"])
        self.assertEqual(code, 0, err.getvalue())
        self.assertEqual(buffer.getvalue()[:4], b"RIFF")
        self.assertEqual(len(buffer.getvalue()), 44 + 20 * 6 * 960 * 4)
        self.assertIn("playing Test radio", err.getvalue())

    def test_label_in_ebu_latin(self):
        text = b"Caf\x82"  # 0x82 is e with an acute accent in EBU Latin, not in ASCII or Latin-1
        group = plus.with_crc(bytes([0x60 | len(text) - 1, 0]) + text)
        pads = PadDecoder()
        for field in plus.group_fields(2, 3, group):
            pads.feed(field)
        self.assertEqual(pads.labels[0]["text"], "Caf\u00e9")

    def test_meter_of_a_known_signal(self):
        meter = receiver.Meter()
        meter.add(struct.pack("<4h", 16384, -3277, -16384, 3277), 48000, 2)
        self.assertEqual(meter.levels(), {"peak_dbfs": [-6.0, -20.0], "rms_dbfs": [-6.0, -20.0]})

    def test_edi_that_arrives_in_small_pieces(self):
        packets = [dab.af(n) for n in range(5)]
        data = b"".join(packets[:2]) + b"junk" + b"".join(packets[2:])

        class Trickle(io.BytesIO):
            def read(self, size=-1):
                return super().read(min(size, 7))

        pieces = list(receiver.edi_pieces(Trickle(data)))
        self.assertEqual([p for p in pieces if p.startswith(b"AF")], packets)

    def test_unknown_service(self):
        code, _, err = run([self.save("a.eti", dab_plus_eti()), "--service", "No such"])
        self.assertEqual(code, 2)
        self.assertIn("Test radio", err)

    def test_settings_for_a_decoder_library(self):
        # AAC LC (2), 48 kHz (3), stereo, frames of 960: 00010 0011 0010 1 0 0
        self.assertEqual(loas.audio_specific_config(48000, False, True), bytes([0x11, 0x94]))
        # SBR (5), core 24 kHz (6), stereo, 48 kHz (3), AAC LC (2): 00101 0110 0010 0011 00010 1 0 0
        self.assertEqual(loas.audio_specific_config(48000, True, True), bytes([0x2B, 0x11, 0x8A, 0x00]))


if __name__ == "__main__":
    unittest.main()
