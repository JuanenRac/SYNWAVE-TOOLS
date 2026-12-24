# =============================================================================
# SYNWAVE - tests/test_inspector.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
import contextlib
import io
import json
import random
import socket
import tempfile
import threading
import unittest
from pathlib import Path

import dab_samples as dab
import fig_samples as samples
from synwave_tools import charset, figs, inspector
from synwave_tools.fic import UEP_TABLE


def run(data: bytes, **options) -> dict:
    fic_only = options.pop("fic_only", False)
    return inspector.inspect(io.BytesIO(data), inspector.Inspector(**options), fic_only=fic_only)


def codes(report: dict) -> set[str]:
    return {issue["code"] for issue in report["issues"]}


def every() -> bytes:
    items = samples.every_fig()
    return samples.stream(items, samples.cycle(items) * 12)


class Figs(unittest.TestCase):
    def test_every_fig_is_decoded_whole(self):
        for item in samples.every_fig():
            decoded = figs.decode(item[0] >> 5, item[1:])
            self.assertNotIn("truncated", decoded, item.hex())
            self.assertNotIn("raw", decoded, item.hex())

    def test_cut_and_random_figs_never_raise(self):
        for item in samples.every_fig():
            for size in range(len(item) - 1):
                figs.decode(item[0] >> 5, item[1:1 + size])
        rng = random.Random(3)
        for _ in range(3000):
            figs.decode(rng.randrange(8), bytes(rng.randrange(256) for _ in range(rng.randrange(30))))

    def test_character_sets(self):
        self.assertEqual(len(charset.EBU_LATIN), 256)
        self.assertEqual(charset.decode(b"Ma\x9aana\x00\x00", 0), "Mañana")
        self.assertEqual(charset.decode("Año".encode("utf-8") + b"\x00", 15), "Año")
        self.assertEqual(charset.decode("Año".encode("utf-16-be"), 6), "Año")
        self.assertEqual(charset.decode(b"ab", 9), "��")
        self.assertEqual(charset.short("Radio One", 0x0380), "One")

    def test_extended_label_with_text_control_or_character_field(self):
        sid = samples.b16(samples.SID)
        with_flags = figs.decode(2, bytes([1]) + sid + bytes([0]) + samples.b16(0x8000) + b"Ab")
        self.assertEqual((with_flags["flags"], with_flags["bytes"]), (0x8000, b"Ab".hex()))
        with_control = figs.decode(2, bytes([8 | 1]) + sid + bytes([0x05]) + b"Ab")
        self.assertEqual((with_control["text_control"], with_control["bytes"], with_control["oe"]), (5, b"Ab".hex(), 0))
        self.assertNotIn("flags", with_control)

    def test_date_and_unequal_protection_table(self):
        self.assertEqual(figs.date_of(40587), "1970-01-01")
        self.assertEqual(figs.date_of(51544), "2000-01-01")
        self.assertEqual(len(UEP_TABLE), 64)
        self.assertEqual((UEP_TABLE[0], UEP_TABLE[7], UEP_TABLE[63]), ((32, 5, 16), (48, 3, 35), (384, 1, 416)))


class Report(unittest.TestCase):
    def test_the_whole_signalling(self):
        report = run(every())
        services = {service["sid"]: service for service in report["services"]}
        radio = services[samples.SID]
        self.assertEqual((radio["label"], radio["extended_label"], radio["programme_type_name"]),
                         ("Test radio", "Extended señal", "Pop Music"))
        self.assertEqual(radio["announcements"], ["Alarm", "Road Traffic flash"])
        part = radio["components"][0]
        self.assertEqual((part["type_name"], part["label"], part["applications"][0]["name"]),
                         ("DAB+", "Test component", "MOT Slideshow"))
        data = services[samples.DATA_SID]["components"][0]
        self.assertEqual((data["service_component"], data["sub_channel"], data["packet_address"], data["type_name"]),
                         (samples.SC_ID, 5, 0x155, "MOT"))
        signalling = report["signalling"]
        self.assertEqual(signalling["0/9"][0]["ecc"], 0xE1)
        self.assertEqual((signalling["0/10"][0]["date"], signalling["0/10"][0]["utc"]), ("2025-01-01", "13:45:12.500"))
        self.assertEqual(signalling["0/21"][0]["lists"][0]["frequencies"][0]["khz"], 225648)
        self.assertEqual([f["khz"] for f in signalling["0/21"][1]["lists"][0]["frequencies"]], [88000, 99000])
        self.assertEqual(signalling["0/6"][1]["ids"], [{"ecc": 0xE2, "id": 0xD318}])
        linked = signalling["0/6"][0]
        self.assertEqual((linked["active"], linked["hard"], linked["international"], linked["linkage_set"]),
                         (True, False, False, 0x123))
        self.assertEqual((signalling["0/26"][0]["other_cluster"], len(signalling["0/10"])), (3, 1))
        self.assertEqual(part["applications"][0]["xpad_application_type"], 12)
        self.assertEqual(signalling["0/24"][0]["ensembles"], [samples.OTHER_EID])
        self.assertEqual(signalling["0/26"][0]["eid"], samples.OTHER_EID)
        self.assertEqual(report["fig_rates"]["0/1"]["count"], 12)
        self.assertEqual(report["fig_rates"]["0/1"]["max_gap_frames"], samples.cycle(samples.every_fig()))
        self.assertIn("fig-rate", codes(report))  # FIG 0/0 comes less often than every 96 ms

    def test_a_clean_stream_stays_clean(self):
        report = run(b"".join(dab.eti(i) for i in range(100)))
        self.assertEqual((report["result"], report["errors"], report["warnings"]), ("PASS", 0, 0), report["issues"])
        self.assertEqual(report["fic"], {"fibs": 300, "bad_fibs": 0})
        self.assertEqual(report["fig_rates"]["0/0"]["frames_per_fig"], 4.0)
        self.assertEqual(report["transport"]["container"], "raw")
        self.assertIn("ETI=PASS errors=0", inspector.details(report))

    def test_edi(self):
        report = run(b"".join(dab.af(i) for i in range(100)))
        self.assertEqual((report["format"], report["result"], report["frames"]), ("edi", "PASS", 100))
        self.assertEqual(report["tags"], {"*ptr": 100, "deti": 100, "est1": 100})
        self.assertEqual(report["time"]["first"]["utc"], "2000-01-01T00:16:35.000Z")
        pieces = [fragment for i in range(10) for fragment in dab.pft(dab.af(i), i)]
        self.assertEqual(run(b"".join(pieces))["transport"]["pft_packets"], 10)

    def test_streamed_and_framed_files(self):
        frames = [dab.eti(i) for i in range(8)]
        cut = [frame.rstrip(b"\x55") for frame in frames]
        streamed = b"".join(len(frame).to_bytes(2, "little") + frame for frame in cut)
        for data, name in ((streamed, "streamed"), ((8).to_bytes(4, "little") + streamed, "framed")):
            report = run(data)
            self.assertEqual((report["transport"]["container"], report["frames"], report["errors"]), (name, 8, 0),
                             report["issues"])

    def test_fib_dump(self):
        report = run(b"".join(dab.fic(i) for i in range(100)), fic_only=True)
        self.assertEqual((report["format"], report["result"], report["services"][0]["label"]),
                         ("fic", "PASS", "Test radio"), report["issues"])

    def test_damaged_frames_on_request(self):
        data = bytearray(b"".join(dab.eti(i) for i in range(10)))
        data[1] ^= 0xFF
        self.assertEqual(run(bytes(data))["frames"], 9)
        report = run(bytes(data), ignore_errors=True)
        self.assertEqual(report["frames"], 10)
        self.assertIn("frame-sync", codes(report))

    def test_a_bad_fib_is_counted_and_read_only_on_request(self):
        fib = bytearray(dab.fic(0))
        fib[64 + 8] ^= 0x20  # in the service label
        data = dab.eti(0, fic_data=bytes(fib))
        report = run(data)
        self.assertEqual(report["fic"]["bad_fibs"], 1)
        self.assertNotIn("1/1", report["fig_rates"])
        self.assertIn("1/1", run(data, ignore_errors=True)["fig_rates"])

    def test_random_bytes_never_raise(self):
        rng = random.Random(11)
        for _ in range(200):
            body = bytes(rng.randrange(256) for _ in range(30))
            from synwave_tools.crc import crc16
            fib = body + crc16(body).to_bytes(2, "big")
            inspector.details(run(dab.eti(0, fic_data=fib * 3), listing=True))
            run(bytes(rng.randrange(256) for _ in range(200)))

    def test_command_line(self):
        with tempfile.TemporaryDirectory() as folder:
            path, out = Path(folder, "a.eti"), Path(folder, "sub.bin")
            path.write_bytes(every())
            with contextlib.redirect_stdout(io.StringIO()) as text:
                inspector.main([str(path), "--json", "--fig", "0/9", "--extract", str(dab.SUB_CHANNEL), str(out)])
            report = json.loads(text.getvalue())
            self.assertEqual({item["fig"] for item in report["figs"]}, {"0/9"})
            self.assertTrue(out.read_bytes())
            with contextlib.redirect_stdout(io.StringIO()) as text:
                inspector.main([str(path), "--carousel", "--frames", "2"])
            self.assertIn("frame 1: FIB0[", text.getvalue())
            self.assertNotIn("frame 2: ", text.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(inspector.main([str(Path(folder, "missing"))]), 2)

    def test_edi_over_tcp(self):
        data = b"".join(dab.af(i) for i in range(20))
        with socket.create_server(("127.0.0.1", 0)) as server:
            def serve():
                connection, _ = server.accept()
                with connection:
                    connection.sendall(data)

            thread = threading.Thread(target=serve)
            thread.start()
            with contextlib.redirect_stdout(io.StringIO()) as text:
                status = inspector.main(["--connect", f"127.0.0.1:{server.getsockname()[1]}", "--json"])
            thread.join()
        self.assertEqual((status, json.loads(text.getvalue())["frames"]), (0, 20))


if __name__ == "__main__":
    unittest.main()
