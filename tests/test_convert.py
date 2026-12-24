# =============================================================================
# SYNWAVE - tests/test_convert.py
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
import fig_samples
from synwave_tools import compose, convert, discover, edi, eti, reed_solomon, transport
from synwave_tools.frames import Checker
from synwave_tools.inspector import utc_of

FRAMES = 100


def eti_stream(count: int = FRAMES) -> bytes:
    return b"".join(dab.eti(i) for i in range(count))


def run(*arguments: str) -> tuple[int, str]:
    text = io.StringIO()
    with contextlib.redirect_stderr(text):
        code = convert.main(list(arguments))
    return code, text.getvalue()


def frames_of(path: Path) -> list:
    source = transport.open_source(str(path))
    try:
        return [frame for frame, _ in convert.read(source)]
    finally:
        source.close()


class Convert(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.eti = self.folder / "in.eti"
        self.eti.write_bytes(eti_stream())

    def path(self, name: str) -> Path:
        return self.folder / name

    def test_parity_makes_code_words(self):
        rng = random.Random(1)
        for k in (1, 104, 150, 207):
            data = bytes(rng.randrange(256) for _ in range(k))
            self.assertEqual(reed_solomon.parity(data), dab._parity(data))
        self.assertRaises(ValueError, reed_solomon.parity, bytes(208))

    def test_every_format_and_back(self):
        for kind in convert.FORMATS:
            out, back = self.path(kind), self.path(kind + ".back")
            code, text = run(str(self.eti), str(out), "--to", kind)
            self.assertEqual(code, 0, text)
            code, text = run(str(out), str(back), "--to", "eti")
            self.assertEqual(code, 0, text)
            self.assertEqual(back.read_bytes(), self.eti.read_bytes(), kind)
        self.assertEqual(int.from_bytes(self.path("eti-framed").read_bytes()[:4], "little"), FRAMES)
        self.assertLess(self.path("eti-streamed").stat().st_size, FRAMES * eti.FRAME_BYTES // 2)

    def test_the_edi_written_passes_the_analyzer(self):
        run(str(self.eti), str(self.path("out.edi")))
        analyzer = edi.Analyzer()
        for piece in edi.split(self.path("out.edi").read_bytes()):
            analyzer.feed(piece)
        report = analyzer.report()
        self.assertEqual((report["result"], report["warnings"], report["frames"]), ("PASS", 0, FRAMES), report["issues"])

    def test_edi_from_another_writer_becomes_the_same_eti_data(self):
        self.path("in.edi").write_bytes(b"".join(dab.af(i) for i in range(FRAMES)))
        code, text = run(str(self.path("in.edi")), str(self.path("out.eti")))
        self.assertEqual(code, 0, text)
        for ours, theirs in zip(frames_of(self.path("out.eti")), frames_of(self.eti), strict=True):
            self.assertEqual((ours.fic, [s.data for s in ours.streams], ours.count),
                             (theirs.fic, [s.data for s in theirs.streams], theirs.count))

    def test_a_tag_packet_is_passed_on_untouched(self):
        self.path("in.edi").write_bytes(b"".join(dab.af(i) for i in range(5)))
        run(str(self.path("in.edi")), str(self.path("pf.edi")), "--to", "edi-pft")
        run(str(self.path("pf.edi")), str(self.path("out.edi")))
        self.assertEqual(self.path("out.edi").read_bytes(), self.path("in.edi").read_bytes())

    def test_pft_survives_the_promised_loss(self):
        rng = random.Random(2)
        for recoverable in (1, 3, 5):
            for size in (200, 1400):
                packet = compose.af_packet(bytes(rng.randrange(256) for _ in range(3000)), 7)
                parts = compose.pft_fragments(packet, 7, recoverable, size)
                self.assertTrue(all(len(part) <= size + 16 for part in parts))
                got = {"parts": {}, "count": len(parts), "fec": True}
                for index in rng.sample(range(len(parts)), len(parts) - recoverable):
                    fragment = edi.read_fragment(parts[index])
                    got.update(k=fragment["k"], z=fragment["z"])
                    got["parts"][index] = fragment["payload"]
                self.assertEqual(edi.assemble(got), (packet, True), (recoverable, size))
        plain = compose.pft_fragments(packet, 1, 0, 1000)
        self.assertEqual(b"".join(edi.read_fragment(p)["payload"] for p in plain), packet)
        self.assertRaises(ValueError, compose.pft_fragments, packet, 1, 99)

    def test_cut_by_frames_and_seconds(self):
        code, _ = run(str(self.eti), str(self.path("cut.eti")), "--skip", "10", "--frames", "20")
        self.assertEqual(code, 0)
        self.assertEqual(self.path("cut.eti").read_bytes(), self.eti.read_bytes()[10 * 6144:30 * 6144])
        run(str(self.eti), str(self.path("sec.eti")), "--start", "0.24", "--seconds", "0.48")
        self.assertEqual(self.path("sec.eti").read_bytes(), self.path("cut.eti").read_bytes())
        self.assertEqual(run(str(self.eti), str(self.path("none.eti")), "--skip", "1000")[0], 1)

    def test_time_stamps_get_seconds(self):
        run(str(self.eti), str(self.path("out.edi")), "--time-now")
        frames = frames_of(self.path("out.edi"))
        self.assertEqual(frames[-1].seconds - frames[0].seconds, (FRAMES - 1) * 24 // 1000)
        self.assertTrue(utc_of(frames[0].seconds, frames[0].utco, 0).startswith("20"))
        run(str(self.eti), str(self.path("zero.edi")))
        self.assertEqual(frames_of(self.path("zero.edi"))[0].seconds, 0)

    def test_the_upper_part_of_the_count_comes_from_fig_0_0(self):
        # ETI that starts in the second group of 250: the first frames have no FIG 0/0, a later one says which group.
        source = b""
        for i in range(12):
            count = 3 * 250 + 57 + i
            zero = fig_samples.fig0(0, fig_samples.b16(dab.EID) + bytes([count // 250, count % 250]))
            fib = dab.fib(zero) if i == 3 else dab.fib()
            source += dab.eti(count % 250, fic_data=fib * 3)
        self.path("late.eti").write_bytes(source)
        run(str(self.path("late.eti")), str(self.path("late.edi")))
        self.assertEqual([f.count for f in frames_of(self.path("late.edi"))], [3 * 250 + 57 + i for i in range(12)])

    def test_loop_stops_at_the_number_of_frames(self):
        code, _ = run(str(self.eti), str(self.path("loop.eti")), "--loop", "--frames", "250")
        self.assertEqual(code, 0)  # the counters jumping where the file starts again is not an error of the input
        self.assertEqual(self.path("loop.eti").stat().st_size, 250 * 6144)
        self.assertEqual(self.path("loop.eti").read_bytes()[200 * 6144:], self.eti.read_bytes()[:50 * 6144])

    def test_what_cannot_be_done(self):
        self.assertEqual(run(str(self.eti), str(self.eti))[0], 2)
        self.assertEqual(run(str(self.eti), str(self.path("x.bin")))[0], 2)
        self.assertEqual(run(str(self.eti), "udp://127.0.0.1:9", "--to", "eti-framed")[0], 2)
        self.assertEqual(run("udp://127.0.0.1:0", str(self.path("x.eti")), "--loop")[0], 2)
        self.assertEqual(run(str(self.path("missing.eti")), str(self.path("x.eti")))[0], 2)
        self.assertEqual(run(str(self.eti), "ftp://x:1")[0], 2)

    def test_pacer_keeps_24_ms(self):
        now = [100.0]
        slept = []

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            now[0] += seconds

        pacer = convert.Pacer(lambda: now[0], sleep)
        for _ in range(50):
            pacer.wait()
            now[0] += 0.005  # work
        self.assertAlmostEqual(now[0] - 100.0, 49 * 0.024 + 0.005)
        now[0] += 5
        pacer.wait()
        pacer.wait()
        self.assertAlmostEqual(slept[-1], 0.024)

    def receive(self, spec: str, timeout: float = 5.0):
        """Starts reading `spec` in a thread; returns (port, result)."""
        bound, port, result = threading.Event(), [], []

        def ready(number: int) -> None:
            port.append(number)
            bound.set()

        def work() -> None:
            source = transport.open_source(spec, timeout, ready)
            checker = Checker()
            try:
                result.extend(frame for frame, _ in convert.read(source, checker))
            finally:
                source.close()

        thread = threading.Thread(target=work)
        thread.start()
        self.assertTrue(bound.wait(5))
        return port[0], result, thread

    def test_udp_with_pft(self):
        port, result, thread = self.receive("udp://127.0.0.1:0", 2.0)
        code, text = run(str(self.eti), f"udp://127.0.0.1:{port}", "--to", "edi-pft", "--frames", "40")
        thread.join(20)
        self.assertEqual(code, 0, text)
        self.assertEqual([f.count for f in result], list(range(40)))

    def test_tcp(self):
        port, result, thread = self.receive("tcp-listen://127.0.0.1:0")
        code, text = run(str(self.eti), f"tcp://127.0.0.1:{port}", "--no-realtime")
        thread.join(20)
        self.assertEqual(code, 0, text)
        self.assertEqual(len(result), FRAMES)

    def server(self, scheme: str, request: bytes = b"") -> bytes:
        """Serves the file to one client and returns what it read."""
        ready, port, got = threading.Event(), [], bytearray()
        sink = transport.open_sink(f"{scheme}://:0", ready=port.append)

        def client() -> None:
            with socket.create_connection(("127.0.0.1", port[0]), timeout=10) as sock:
                sock.sendall(request)
                ready.set()
                while block := sock.recv(65536):
                    got.extend(block)

        thread = threading.Thread(target=client)
        thread.start()
        self.assertTrue(ready.wait(5) and sink.connected.wait(5))
        writer = convert.Writer(sink, "edi")
        convert.convert(str(self.eti), writer, frames=10)
        writer.close()
        thread.join(20)
        return bytes(got)

    def test_tcp_server(self):
        self.assertEqual(len(list(edi.split(self.server("tcp-listen")))), 10)

    def test_websocket_server(self):
        got = self.server("ws-listen", b"GET / HTTP/1.1\r\nHost: x\r\nUpgrade: websocket\r\n"
                          b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\n\r\n")
        head, _, rest = got.partition(b"\r\n\r\n")
        self.assertIn(b"s3pPLMBiTxaQ9kYGzzhZRbK+xOo=", head)  # the example of RFC 6455
        messages = []
        while rest:
            self.assertEqual(rest[0], 0x82)
            size, at = rest[1], 2
            if size == 126:
                size, at = int.from_bytes(rest[2:4], "big"), 4
            messages.append(rest[at:at + size])
            rest = rest[at + size:]
        self.assertEqual((len(messages), messages[0][:2]), (10, b"AF"))

    def test_discover(self):
        data = b"".join(compose.af_packet(edi.read_af(dab.af(i))[1], i) for i in range(200))
        with socket.create_server(("127.0.0.1", 0)) as server:
            def serve() -> None:
                sock, _ = server.accept()
                with sock, contextlib.suppress(OSError):
                    sock.sendall(data)

            thread = threading.Thread(target=serve)
            thread.start()
            found = discover.discover([f"127.0.0.1:{server.getsockname()[1]}"])
            thread.join(10)
        self.assertEqual([(e["label"], e["services"][0]["label"]) for e in found], [("Test ensemble", "Test radio")])
        self.assertEqual(len(discover.targets(["192.168.1.10-12:12000,12002-12003"])), 9)
        for bad in (["8.8.8.8:1"], ["10.0.0.1:0"], ["10.0.0.9-2:5"], ["10.0.0.0-255:1-99"]):
            self.assertRaises(ValueError, discover.targets, bad)


if __name__ == "__main__":
    unittest.main()
