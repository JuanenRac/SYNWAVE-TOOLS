# =============================================================================
# SYNWAVE - tests/test_formats.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""ETI(NA, G.704), ETI and EDI in transport streams and the password of the servers. Invented data, loopback only."""
import base64
import contextlib
import io
import random
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import dab_samples as dab
from synwave_tools import compose, convert, mpegts, na, transport
from synwave_tools.eti import FRAME_BYTES, read_frame

FRAMES = 40


def eti_stream(count: int = FRAMES) -> bytes:
    return b"".join(dab.eti(i) for i in range(count))


def content(ni: bytes) -> tuple:
    frame = read_frame(ni)[0]
    return frame.stat, frame.count, frame.fic, [(s.scid, s.sad, s.data) for s in frame.streams]


def decode_all(data: bytes, piece: int = 1000) -> tuple[list, "na.Decoder"]:
    decoder = na.Decoder()
    out = []
    for at in range(0, len(data), piece):
        out += decoder.feed(data[at:at + piece])
    out += decoder.finish()
    return out, decoder


class Na(unittest.TestCase):
    def setUp(self) -> None:
        self.frames = [dab.eti(i) for i in range(12)]

    def line(self, variant: str) -> bytes:
        return b"".join(na.encode(frame, variant) for frame in self.frames)

    def same(self, got: list) -> None:
        self.assertEqual([content(ni) for ni, _ in got], [content(frame) for frame in self.frames])

    def test_layout_of_a_multiframe(self):
        self.assertEqual((na.capacity("5592"), na.capacity("5376")), (5592, 5376))
        multiframe = na.encode(self.frames[0], "5376")
        self.assertEqual(len(multiframe), 6144)
        self.assertEqual({multiframe[at] for at in range(0, 6144, 64)}, {0x9B})
        self.assertEqual({multiframe[at] for at in range(32, 6144, 64)}, {0xDF})
        for number in range(24):  # block and superblock counters of the management bytes
            self.assertEqual(multiframe[1 + 256 * number] >> 3, (number % 8) << 2 | number // 8)

    def test_both_variants_come_back(self):
        for variant in na.VARIANTS:
            got, decoder = decode_all(self.line(variant))
            self.same(got)
            self.assertEqual({(i["variant"], i["corrected"], i["uncorrected"]) for _, i in got}, {(variant, 0, 0)})
            self.assertEqual(decoder.lost, 0)

    def test_a_line_that_starts_anywhere_or_inverted(self):
        rng = random.Random(3)
        noise = bytes(rng.randrange(256) for _ in range(1234))
        for shift, invert in ((0, True), (3, False), (5, True)):
            data = noise + self.line("5592")
            if shift:
                data = (int.from_bytes(data, "big") << (8 - shift)).to_bytes(len(data) + 1, "big")
            got, decoder = decode_all(na.shifted(data, 0, invert))
            self.same(got)
            self.assertEqual(decoder.mode, (shift, invert))

    def test_wrong_bytes_are_corrected(self):
        rng = random.Random(4)
        for variant, burst in (("5592", 16), ("5376", 56)):  # 8 rows interleaved times 2 or 7 bytes each
            multiframe = bytearray(na.encode(self.frames[0], variant))
            multiframe[2100:2100 + burst] = bytes(rng.randrange(256) for _ in range(burst))
            ni, information = na.decode(bytes(multiframe))
            self.assertEqual(content(ni), content(self.frames[0]))
            self.assertEqual(information["uncorrected"], 0)
            self.assertGreater(information["corrected"], 0)

    def test_more_than_the_code_corrects_is_said(self):
        multiframe = bytearray(na.encode(self.frames[0], "5592"))
        multiframe[100:600] = bytes(500)
        self.assertGreater(na.decode(bytes(multiframe))[1]["uncorrected"], 0)

    def test_repair_of_one_code_word(self):
        rng = random.Random(5)
        for check in (5, 14):
            for _ in range(30):
                data = bytes(rng.randrange(256) for _ in range(240 - check))
                word = bytearray(data + na.parity(data, check))
                good = bytes(word)
                for at in rng.sample(range(240), check // 2):
                    word[at] ^= rng.randrange(1, 256)
                self.assertEqual(na.repair(word, check), check // 2)
                self.assertEqual(word, good)

    def test_what_does_not_fit_is_refused(self):
        self.assertRaises(ValueError, na.encode, bytes(6144), "5592")
        self.assertRaises(ValueError, na.encode, b"", "5376")


class Transport(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.eti = self.folder / "in.eti"
        self.eti.write_bytes(eti_stream())

    def run_convert(self, *arguments) -> tuple[int, str]:
        text = io.StringIO()
        with contextlib.redirect_stderr(text):
            code = convert.main([str(a) for a in arguments])
        return code, text.getvalue()

    def test_to_each_new_format_and_back(self):
        for kind in ("eti-na", "eti-na-5376", "ts-na", "ts-edi"):
            out, back = self.folder / kind, self.folder / (kind + ".eti")
            code, text = self.run_convert(self.eti, out, "--to", kind)
            self.assertEqual(code, 0, text)
            code, text = self.run_convert(out, back)
            self.assertEqual(code, 0, text)
            self.assertEqual(back.read_bytes(), self.eti.read_bytes(), kind)
        self.assertEqual((self.folder / "ts-edi").stat().st_size % mpegts.PACKET, 0)

    def test_transport_stream_among_other_things(self):
        self.run_convert(self.eti, self.folder / "out.ts", "--to", "ts-edi", "--pid", "0x123", "--address", "232.1.2.3:5000")
        data = (self.folder / "out.ts").read_bytes()
        other = mpegts.packet_header(0x20, False, 0) + bytes(184)
        null = mpegts.packet_header(0x1FFF, False, 0) + bytes(184)
        mixed = bytearray()
        for number, at in enumerate(range(0, len(data), 188)):
            mixed += data[at:at + 188] + (null if number % 3 else other)
        demux = mpegts.Demux()
        items = list(demux.feed(bytes(mixed))) + list(demux.finish())
        self.assertEqual((demux.chosen, demux.target), (0x123, ("232.1.2.3", 5000)))
        self.assertEqual(len(items), demux.counts["udp_datagrams"])
        self.assertEqual(demux.counts["mpe_crc_errors"], 0)
        self.assertEqual(list(mpegts.Demux(address="232.9.9.9:5000").feed(bytes(mixed))), [])

    def test_a_damaged_section_is_counted_and_left_out(self):
        self.run_convert(self.eti, self.folder / "out.ts", "--to", "ts-edi")
        data = bytearray((self.folder / "out.ts").read_bytes())
        data[100] ^= 0xFF
        demux = mpegts.Demux()
        list(demux.feed(bytes(data)))
        self.assertEqual(demux.counts["mpe_crc_errors"], 1)

    def test_a_stream_with_nothing_of_ours_fails(self):
        out = self.folder / "empty.ts"
        out.write_bytes(b"".join(mpegts.packet_header(0x30, False, n) + bytes(184) for n in range(50)))
        code, text = self.run_convert(out, self.folder / "x.eti")
        self.assertEqual(code, 1, text)
        self.assertIn("no-stream", text)

    def test_checksums(self):
        self.assertEqual(mpegts.crc32(b"123456789"), 0x0376E6E7)  # the check value of CRC-32/MPEG-2
        packet = mpegts.udp_packet(b"abc", "239.0.0.1", 12000)
        self.assertEqual(mpegts.checksum(packet[:20]), 0)
        self.assertEqual(mpegts.read_udp(packet), ("239.0.0.1", 12000, b"abc"))


class ZeroMq(unittest.TestCase):
    def test_messages_of_four_frames(self):
        frames = [compose.eti_frame(read_frame(dab.eti(i))[0], padded=False) for i in range(6)]
        message = convert.zmq_message(frames[:4])
        self.assertEqual(len(message), 12 + sum(map(len, frames[:4])))
        self.assertEqual([content(f) for f in convert.zmq_frames(message)], [content(dab.eti(i)) for i in range(4)])
        self.assertEqual(len(convert.zmq_frames(convert.zmq_message(frames[4:]))), 2)
        for wrong in (b"", message[:100], b"\x02" + message[1:]):
            self.assertRaises(ValueError, convert.zmq_frames, wrong)

    def test_published_and_subscribed(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "in.eti").write_bytes(eti_stream(41))  # not a multiple of four
            sink = transport.open_sink("zmq-listen://127.0.0.1:0")
            result: list = []

            def take() -> None:
                with contextlib.redirect_stderr(io.StringIO()):
                    result.append(convert.main([f"zmq://127.0.0.1:{sink.port}", str(folder / "out.eti"), "--timeout", "10"]))

            thread = threading.Thread(target=take, daemon=True)
            thread.start()
            self.assertTrue(sink.connected.wait(10))
            writer = convert.Writer(sink, "zmq")
            for number in range(41):
                writer.write(read_frame(dab.eti(number))[0])
            writer.close()
            thread.join(20)
            self.assertEqual(result, [0])
            self.assertEqual((folder / "out.eti").read_bytes(), (folder / "in.eti").read_bytes())


class Listening(unittest.TestCase):
    def test_without_a_host_only_this_computer(self):
        for spec in ("tcp-listen://:0", "ws-listen://:0", "zmq-listen://:0"):
            sink = transport.open_sink(spec)
            self.addCleanup(sink.close)
            self.assertEqual(sink.server.getsockname()[0], "127.0.0.1", spec)
        ports: list[int] = []
        source = transport.open_source("udp://:0", 0.1, ready=ports.append)
        self.addCleanup(source.close)
        self.assertEqual(transport.address("udp://:0")[1], "127.0.0.1")

    def test_a_multicast_group_is_bound_to_itself_not_to_every_address(self):
        sock = mock.MagicMock()
        with mock.patch.object(transport.sys, "platform", "linux"):
            transport._join(sock, "239.1.2.3", 5000)
        sock.bind.assert_called_once_with(("239.1.2.3", 5000))


class Password(unittest.TestCase):
    def setUp(self) -> None:
        patch = mock.patch.object(transport, "REFUSAL_SECONDS", 0.01)
        patch.start()
        self.addCleanup(patch.stop)

    def server(self, spec: str, password: bytes | None):
        sink = transport.open_sink(spec, password=password)
        self.addCleanup(sink.close)
        return sink

    def read_all(self, sock: socket.socket, size: int) -> bytes:
        got = b""
        sock.settimeout(5)
        while len(got) < size:
            block = sock.recv(size - len(got))
            if not block:
                break
            got += block
        return got

    def test_tcp_gives_the_stream_only_with_the_password(self):
        sink = self.server("tcp-listen://127.0.0.1:0", b"open sesame")
        for first in (b"AUTH wrong\n", b"open sesame\n", b"x" * 600):
            with socket.create_connection(("127.0.0.1", sink.port)) as sock:
                sock.sendall(first)
                sock.settimeout(5)
                try:
                    self.assertEqual(sock.recv(10), b"")
                except ConnectionResetError:
                    pass
        self.assertFalse(sink.connected.is_set())
        source = transport.open_source(f"tcp://127.0.0.1:{sink.port}", 5, password=b"open sesame")
        self.addCleanup(source.close)
        self.assertTrue(sink.connected.wait(5))
        sink.write(b"stream")
        self.assertEqual(source.read(6), b"stream")

    def test_without_a_password_nothing_is_asked(self):
        sink = self.server("tcp-listen://127.0.0.1:0", None)
        with socket.create_connection(("127.0.0.1", sink.port)) as sock:
            self.assertTrue(sink.connected.wait(5))
            sink.write(b"stream")
            self.assertEqual(self.read_all(sock, 6), b"stream")

    def upgrade(self, port: int, authorization: str | None) -> bytes:
        lines = ["GET / HTTP/1.1", f"Host: 127.0.0.1:{port}", "Upgrade: websocket", "Connection: Upgrade",
                 "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==", "Sec-WebSocket-Version: 13"]
        if authorization:
            lines.append(f"Authorization: {authorization}")
        with socket.create_connection(("127.0.0.1", port)) as sock:
            sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode("ascii"))
            sock.settimeout(5)
            return sock.recv(200).split(b"\r\n")[0]

    def test_websocket_asks_for_basic_authentication(self):
        sink = self.server("ws-listen://127.0.0.1:0", b"pass:word")
        right = "Basic " + base64.b64encode(b"anyone:pass:word").decode()
        for wrong in (None, "Basic " + base64.b64encode(b"anyone:nope").decode(), "Basic !!!", "Bearer x"):
            self.assertIn(b"401", self.upgrade(sink.port, wrong), wrong)
        self.assertIn(b"101", self.upgrade(sink.port, right))

    def test_where_a_password_cannot_be_asked(self):
        for spec in ("udp://127.0.0.1:9", "-", "zmq-listen://127.0.0.1:0", "tcp://127.0.0.1:9"):
            self.assertRaises(ValueError, transport.open_sink, spec, password=b"x")
        self.assertRaises(ValueError, transport.open_source, "udp://127.0.0.1:0", password=b"x")

    def test_converter_with_the_password_in_files(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "in.eti").write_bytes(eti_stream(20))
            (folder / "secret").write_bytes(b"from a file\r\n")
            self.assertEqual(transport.read_password(str(folder / "secret")), b"from a file")
            (folder / "empty").write_bytes(b"\n")
            self.assertRaises(ValueError, transport.read_password, str(folder / "empty"))
            ready = threading.Event()
            port: list[int] = []
            text = io.StringIO()

            class Lines(io.StringIO):
                def write(self, value: str) -> int:
                    text.write(value)
                    if value.startswith("listening on port "):
                        port.append(int(value.split()[-1]))
                        ready.set()
                    return len(value)

            def serve() -> None:
                with contextlib.redirect_stderr(Lines()):
                    convert.main([str(folder / "in.eti"), "tcp-listen://127.0.0.1:0", "--to", "eti", "--wait-client",
                                  "--password-file", str(folder / "secret"), "--no-realtime"])

            thread = threading.Thread(target=serve, daemon=True)
            thread.start()
            self.assertTrue(ready.wait(10), text.getvalue())
            source = transport.open_source(f"tcp://127.0.0.1:{port[0]}", 10, password=b"from a file")
            self.addCleanup(source.close)
            self.assertEqual(source.read(20 * FRAME_BYTES), (folder / "in.eti").read_bytes())
            thread.join(10)


if __name__ == "__main__":
    unittest.main()
