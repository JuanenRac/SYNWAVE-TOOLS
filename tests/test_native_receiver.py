# =============================================================================
# SYNWAVE - tests/test_native_receiver.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The native receiver (src/native/rx) on the invented streams of the tests, beside the receiver written in Python.
Simulated data, no radio. Skipped where there is no C compiler."""
import io
import json
import math
import os
import random
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path
from unittest import mock

import dab_samples as dab
import dabplus_samples as plus
import mp2_samples
from synwave_tools import mp2, player
from test_receiver import LABEL, dab_fic, dab_plus_audio, dab_plus_eti, mp2_eti

SOURCES = Path(__file__).resolve().parent.parent / "src" / "native" / "rx"
COMPILER = os.environ.get("CC") or shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")

#: Stands for libfaad2: every access unit gives 20 ms of a constant level (simulated, no audio).
FAKE_FAAD = r"""
#include <stddef.h>
static struct { unsigned char type; unsigned long rate; unsigned char format, down, adts, up; } setting;
static short sound[1920];
struct info { unsigned long consumed, samples; unsigned char channels, error; unsigned long rate; };
void *NeAACDecOpen(void) { return &setting; }
void NeAACDecClose(void *handle) { (void)handle; }
void *NeAACDecGetCurrentConfiguration(void *handle) { (void)handle; return &setting; }
unsigned char NeAACDecSetConfiguration(void *handle, void *c) { (void)handle; (void)c; return 1; }
char NeAACDecInit2(void *handle, unsigned char *asc, unsigned long size, unsigned long *rate, unsigned char *channels)
{ (void)handle; if (size != 2 || asc[0] != 0x11 || asc[1] != 0x94) return -1; *rate = 48000; *channels = 2; return 0; }
void *NeAACDecDecode(void *handle, struct info *info, unsigned char *data, unsigned long size)
{
    (void)handle; (void)data; (void)size;
    for (int i = 0; i < 1920; i++) sound[i] = 1000;
    info->samples = 1920; info->channels = 2; info->rate = 48000; info->error = 0;
    return sound;
}
"""


@unittest.skipUnless(COMPILER and sys.platform.startswith("linux"), "needs a C compiler on Linux")
class NativeReceiverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.build = Path(folder.name)
        cls.program = cls.build / "synwave-rx"
        extra = os.environ.get("SYNWAVE_RX_CFLAGS", "").split()  # CI adds the sanitizers
        flags = [COMPILER, "-std=c11", "-O2", "-Wall", "-Wextra", "-Werror", *extra]
        subprocess.run([*flags, *sorted(map(str, SOURCES.glob("*.c"))), "-o", str(cls.program), "-ldl", "-lm"], check=True)
        (cls.build / "fake.c").write_text(FAKE_FAAD, encoding="utf-8")
        cls.faad = cls.build / "fake_faad.so"
        subprocess.run([*flags, "-shared", "-fPIC", str(cls.build / "fake.c"), "-o", str(cls.faad)], check=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def save(self, name: str, data: bytes) -> str:
        path = self.folder / name
        path.write_bytes(data)
        return str(path)

    def run_it(self, *arguments, faad=None, data: bytes | None = None):
        env = {**os.environ, "SYNWAVE_FAAD": str(faad or self.faad)}
        done = subprocess.run([str(self.program), *map(str, arguments)], input=data, capture_output=True, env=env,
                              timeout=60, cwd=self.folder)
        return done.returncode, done.stdout, done.stderr.decode(errors="replace")

    def report(self, *arguments, **options):
        code, out, err = self.run_it(*arguments, "--json", **options)
        text = out.decode()
        self.assertIn('{"result"', text, text + err)
        return code, json.loads(text[text.index('{"result"'):]), text

    def test_list_of_services(self):
        code, out, _ = self.run_it(self.save("a.eti", dab_plus_eti(200)), "--list", "--json")
        listed = json.loads(out)
        self.assertEqual((code, listed["eid"], listed["label"]), (0, 0x4FFF, "Test ensemble"))
        self.assertEqual(listed["services"], [{"sid": 0x4001, "label": "Test radio",
                                               "components": [{"sub_channel": 3, "codec": "dab+"}]}])

    def test_layer_two_gives_the_samples_of_the_python_decoder(self):
        random.seed(3)
        tone = [0.4 * math.sin(2 * math.pi * 997 * n / 48000) + random.uniform(-0.2, 0.2) for n in range(1152 * 25)]
        other = [random.uniform(-0.6, 0.6) for _ in range(1152 * 25)]
        for rate, bitrate, channels, mode in ((48000, 64, [tone], 3), (48000, 192, [tone, other], 0),
                                              (48000, 128, [tone, other], 1), (48000, 64, [tone, other], 0),
                                              (24000, 64, [tone, other], 0), (48000, 384, [tone, other], 2)):
            with self.subTest(rate=rate, bitrate=bitrate, mode=mode):
                stream = mp2_samples.encode(channels, rate, bitrate, mode)
                size = 3 * bitrate
                frames = len(stream) // size
                with mock.patch.object(dab, "BITRATE", bitrate):
                    eti = b"".join(dab.eti(n, fic_data=dab_fic(n), data=stream[n * size:(n + 1) * size])
                                   for n in range(frames))
                code, out, err = self.run_it(self.save("a.eti", eti), "--subchannel", "3", "--pcm", "a.pcm")
                self.assertEqual(code, 0, out.decode() + err)
                wanted = bytes(mp2.decode(stream[:frames * size], bitrate).pcm)
                got = (self.folder / "a.pcm").read_bytes()
                self.assertEqual(len(got), len(wanted))
                worst = max(abs(a - b) for a, b in zip(struct.unpack(f"<{len(got) // 2}h", got),
                                                       struct.unpack(f"<{len(wanted) // 2}h", wanted)))
                self.assertLessEqual(worst, 1)

    def test_dab_plus_sound_label_and_wav(self):
        code, report, text = self.report(self.save("a.eti", dab_plus_eti()), "--service", "test RADIO", "--wav", "a.wav",
                                         "--out", ".", "--meter", "1")
        self.assertEqual((code, report["codec"], report["sub_channel"], report["labels"]), (0, "dab+", 3, 1), text)
        self.assertIn(f"label: {LABEL}", text)
        self.assertEqual(text.count("level "), 2)
        with wave.open(str(self.folder / "a.wav")) as sound:
            self.assertEqual((sound.getframerate(), sound.getnchannels(), sound.getnframes()), (48000, 2, 24 * 6 * 960))
        self.assertEqual((self.folder / "dls.txt").read_text(encoding="utf-8").strip(), LABEL)

    def test_reed_solomon_repairs_wrong_bytes(self):
        audio = bytearray(dab_plus_audio(4))
        rows = 8
        for at in (rows * 2 + 1, rows * 40 + 1, rows * 77 + 1, rows * 90 + 1, rows * 111 + 1, 3, rows * 9 + 6):
            audio[at] ^= 0x5A
        eti = b"".join(dab.eti(n, data=bytes(audio[n * 192:(n + 1) * 192])) for n in range(20))
        code, report, text = self.report(self.save("a.eti", eti), "--first", "--pcm", "a.pcm")
        self.assertEqual(code, 0, text)
        self.assertEqual([(i["code"], i["count"]) for i in report["issues"]], [("reed-solomon-corrected", 7)])
        self.assertEqual((self.folder / "a.pcm").stat().st_size, 4 * 6 * 960 * 4)

    def test_slideshow_and_label_of_the_programme_data(self):
        picture = b"\x89PNG" + bytes(range(256))
        pads = plus.mot_fields(plus.mot_groups("chain.png", picture))
        pads += [part for group in plus.label_groups("Caf\u00e9 {simulated}") for part in plus.group_fields(2, 3, group)]
        audio = plus.stream(pads)
        frames = len(audio) // 192
        eti = b"".join(dab.eti(n, data=audio[n * 192:(n + 1) * 192]) for n in range(frames))
        code, report, text = self.report(self.save("a.eti", eti), "--first", "--out", "received/here")
        self.assertEqual((code, report["pictures"], report["labels"]), (0, 1, 1), text)
        self.assertEqual(next((self.folder / "received" / "here").glob("slide-001-*.png")).read_bytes(), picture)
        self.assertIn("Caf\u00e9 {simulated}", text)

    def test_edi_af_and_pft_from_a_pipe(self):
        audio = dab_plus_audio(20)
        with mock.patch.object(dab, "payload_data", lambda n: audio[n * 192:(n + 1) * 192]):
            plain = b"".join(dab.af(n) for n in range(100))
            pieces = b"".join(part for n in range(100) for part in dab.pft(dab.af(n), n))
        for name, stream in (("AF", plain), ("PFT", pieces)):
            with self.subTest(name):
                code, out, err = self.run_it("-", "--service", "4001", "--pcm", "-", data=stream)
                self.assertEqual(code, 0, err)
                self.assertEqual(len(out), 20 * 6 * 960 * 4)

    def fragments(self, frames: int = 100) -> list:
        audio = dab_plus_audio(frames // 5)
        with mock.patch.object(dab, "payload_data", lambda n: audio[n * 192:(n + 1) * 192]):
            return [dab.pft(dab.af(n), n) for n in range(frames)]

    def test_lost_fragments_are_restored(self):
        packets = self.fragments()
        random.seed(7)
        whole = [part for packet in packets for part in packet]
        lossy = []
        for n, packet in enumerate(packets):
            kept = [part for index, part in enumerate(packet) if index != n % 6]
            random.shuffle(kept)
            lossy += kept
        sounds = []
        for name, stream in (("whole", whole), ("lossy", lossy)):
            code, report, text = self.report(self.save(name, b"".join(stream)), "--first", "--pcm", name + ".pcm")
            self.assertEqual(code, 0, text)
            sounds.append((self.folder / (name + ".pcm")).read_bytes())
        self.assertEqual(len(sounds[1]), 20 * 6 * 960 * 4)
        self.assertEqual(sounds[0], sounds[1])
        self.assertEqual([(i["code"], i["count"]) for i in report["issues"]], [("pft-repaired", 100)])

    def test_a_packet_beyond_repair_is_said_and_keeps_the_time(self):
        packets = self.fragments()
        for n in (40, 41, 99):
            packets[n] = packets[n][3:]
        stream = b"".join(part for packet in packets for part in packet)
        code, report, text = self.report(self.save("a.edi", stream), "--first", "--pcm", "a.pcm")
        found = {i["code"]: i["count"] for i in report["issues"]}
        self.assertEqual((code, found["pft-unrecoverable"], found["frames-missing"]), (1, 3, 2), text)
        self.assertNotIn("pft-repaired", found)

    def test_dl_plus_tags(self):
        label = "C\u00e9line - \u00c9t\u00e9"
        groups = plus.label_groups(label) + [plus.tags_group([(4, 0, 5), (1, 9, 2)]), plus.tags_group([(1, 9, 90)])]
        pads = [part for group in groups for part in plus.group_fields(2, 3, group)]
        audio = plus.stream(pads, 12)
        eti = b"".join(dab.eti(n, data=audio[n * 192:(n + 1) * 192]) for n in range(len(audio) // 192))
        code, report, text = self.report(self.save("a.eti", eti), "--first")
        self.assertEqual((code, report["labels"], report["tags"]), (0, 1, 2), text)
        self.assertIn("tag: ITEM.ARTIST = C\u00e9line\ntag: ITEM.TITLE = \u00c9t\u00e9\n", text)
        self.assertEqual(text.count("tag: "), 2)
        self.assertIn("dl-plus-range", [i["code"] for i in report["issues"]])

    def test_edi_over_udp(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        packets = self.fragments()  # made before: the silence that ends the input must not run while they are made
        process = subprocess.Popen([str(self.program), f"udp://:{port}", "--timeout", "2", "--first", "--pcm", "a.pcm"],
                                   env={**os.environ, "SYNWAVE_FAAD": str(self.faad)}, cwd=self.folder,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            self.assertIn(b"listening on", process.stderr.readline())
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                for n, packet in enumerate(packets):
                    for index, part in enumerate(packet):
                        if index != n % 6:  # one datagram of every packet is lost
                            sender.sendto(part, ("127.0.0.1", port))
                    time.sleep(0.002)
            out, err = process.communicate(timeout=60)
        finally:
            process.kill()
            process.wait()
            process.stdout.close()
            process.stderr.close()
        self.assertEqual(process.returncode, 0, out.decode() + err.decode())
        self.assertEqual((self.folder / "a.pcm").stat().st_size, 20 * 6 * 960 * 4)

    def test_udp_address_that_cannot_be_used(self):
        for spec in ("udp://nowhere", "udp://example:12000", "udp://:99999"):
            with self.subTest(spec):
                self.assertEqual(self.run_it(spec, "--first")[0], 2)

    def test_missing_frames_keep_the_time(self):
        stream = mp2_eti()
        self.run_it(self.save("a.eti", stream[:6144 * 40] + stream[6144 * 50:]), "--wav", "a.wav")
        with wave.open(str(self.folder / "a.wav")) as sound:
            self.assertEqual(sound.getnframes(), 1152 * 100)

    def test_without_an_aac_decoder(self):
        code, report, text = self.report(self.save("a.eti", dab_plus_eti()), faad="/nowhere/libfaad.so")
        self.assertEqual((code, report["seconds"]), (0, 0.0), text)
        self.assertEqual([i["code"] for i in report["issues"]], ["no-aac-decoder"])
        self.assertIn(f"label: {LABEL}", text)

    def test_damaged_and_hostile_input(self):
        good = dab_plus_eti()
        random.seed(5)
        noise = bytes(random.getrandbits(8) for _ in range(20000))
        for name, data in (("empty", b""), ("noise", noise), ("cut", good[:6144 * 3 + 100]), ("edi noise", b"AF" + noise),
                           ("pft noise", b"PF" + noise)):
            with self.subTest(name):
                code, _, _ = self.run_it("-", "--first", data=data)
                self.assertIn(code, (0, 1, 2))
        for seed in range(40):
            random.seed(seed)
            broken = bytearray(good)
            for _ in range(200):
                broken[random.randrange(len(broken))] ^= 1 << random.randrange(8)
            code, _, err = self.run_it("-", "--first", data=bytes(broken))
            self.assertIn(code, (0, 1, 2), f"seed {seed}: {err}")
        fragments = b"".join(part for packet in self.fragments(40) for part in packet)
        for seed in range(40):
            random.seed(seed)
            broken = bytearray(fragments)
            for _ in range(60):
                broken[random.randrange(len(broken))] ^= 1 << random.randrange(8)
            code, _, err = self.run_it("-", "--first", data=bytes(broken))
            self.assertIn(code, (0, 1, 2), f"seed {seed}: {err}")

    # The web player with synwave-rx as its decoder --------------------------------------------

    def served(self, source: str):
        patchers = [mock.patch.object(player, "LEAD_SECONDS", 3600.0),  # without waiting for the clock
                    mock.patch.dict(os.environ, {"SYNWAVE_FAAD": str(self.faad)})]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)
        heard = player.Player(source, object(), str(self.program))
        server = player.serve(heard, ":0")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return heard, f"http://127.0.0.1:{server.server_address[1]}"

    def fetch(self, url: str):
        try:
            with urllib.request.urlopen(url, timeout=60) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, b""

    def test_player_gives_the_sound_of_synwave_rx(self):
        source = self.save("a.eti", mp2_eti())
        self.run_it(source, "--wav", "direct.wav")
        heard, url = self.served(source)
        code, sound = self.fetch(url + "/audio.wav?service=4001")
        self.assertEqual(code, 200)
        self.assertEqual(sound[:4] + sound[8:12], b"RIFFWAVE")
        with wave.open(str(self.folder / "direct.wav")) as direct:
            self.assertEqual(sound[44:], direct.readframes(direct.getnframes()))
        now = heard.now()
        self.assertEqual((now["sid"], now["error"]), ("4001", None))
        self.assertIsNotNone(now["peak_dbfs"])

    def test_player_label_and_picture_of_synwave_rx(self):
        picture = b"\x89PNG\r\n\x1a\n" + bytes(range(256))
        pads = plus.mot_fields(plus.mot_groups("chain.png", picture))
        pads += [part for group in plus.label_groups("Simulated label") for part in plus.group_fields(2, 3, group)]
        audio = plus.stream(pads)
        eti = b"".join(dab.eti(n, data=audio[n * 192:(n + 1) * 192]) for n in range(len(audio) // 192))
        heard, url = self.served(self.save("a.eti", eti))
        code, sound = self.fetch(url + "/audio.wav?service=4001")
        self.assertEqual(code, 200)
        self.assertGreater(len(sound), 44)
        now = heard.now()
        self.assertEqual((now["label"], now["pictures"]), ("Simulated label", 1))
        self.assertEqual(self.fetch(url + "/slide")[1], picture)

    def test_player_receives_live_edi_with_lost_fragments_through_synwave_rx(self):
        packets = self.fragments(1000)
        stream = b"".join(part for n, packet in enumerate(packets) for index, part in enumerate(packet) if index != n % 6)
        pipe = io.BytesIO(stream)
        patcher = mock.patch("sys.stdin", mock.Mock(buffer=pipe))
        patcher.start()
        self.addCleanup(patcher.stop)
        heard, url = self.served("-")
        found = json.loads(self.fetch(url + "/services.json")[1])
        self.assertEqual([s["sid"] for s in found["services"]], ["4001"])
        listed_up_to = pipe.tell()
        code, sound = self.fetch(url + "/audio.wav?service=4001")
        self.assertEqual(code, 200)
        self.assertEqual(heard.kind, "edi")
        self.assertGreater(len(sound), 44 + 48000 * 4)  # more than a second of what was left
        self.assertGreater(pipe.tell(), listed_up_to)
        self.assertFalse(pipe.closed)

    def test_player_receives_live_eti_through_synwave_rx(self):
        pipe = io.BytesIO(mp2_eti(700))
        patcher = mock.patch("sys.stdin", mock.Mock(buffer=pipe))
        patcher.start()
        self.addCleanup(patcher.stop)
        _, url = self.served("-")
        self.assertEqual(self.fetch(url + "/services.json")[0], 200)
        code, sound = self.fetch(url + "/audio.wav?service=4001")
        self.assertEqual(code, 200)
        self.assertGreater(len(sound), 44 + 48000)

    def test_player_refuses_a_service_that_synwave_rx_does_not_find(self):
        heard, url = self.served(self.save("a.eti", mp2_eti()))
        self.assertEqual(self.fetch(url + "/audio.wav?service=9999")[0], 404)
        self.assertEqual(heard.now()["error"], "failed")

    def test_labels_are_escaped_in_json(self):
        with mock.patch.object(dab, "label", lambda extension, ident, text, flags=0xF800: dab.fig(1, bytes([extension])
                               + ident.to_bytes(2, "big") + b'a"bc'.ljust(16, b"\x00") + flags.to_bytes(2, "big"))):
            source = self.save("a.eti", dab_plus_eti(200))
        listed = json.loads(self.run_it(source, "--list", "--json")[1])
        self.assertEqual((listed["label"], listed["services"][0]["label"]), ('a"bc', 'a"bc'))

    def test_unknown_service_and_usage(self):
        source = self.save("a.eti", dab_plus_eti())
        code, _, err = self.run_it(source, "--service", "No such")
        self.assertEqual(code, 2)
        self.assertIn("Test radio", err)
        self.assertEqual(self.run_it(source, "--unknown")[0], 2)
        self.assertEqual(self.run_it("missing.eti")[0], 2)


if __name__ == "__main__":
    unittest.main()
