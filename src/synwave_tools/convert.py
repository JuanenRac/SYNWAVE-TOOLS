# =============================================================================
# SYNWAVE - src/synwave_tools/convert.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Receives, converts, cuts, records and replays multiplex streams: ETI(NI) raw, streamed and framed, EDI as AF packets
or PFT fragments, from and to files, UDP, TCP and WebSocket.

    python -m synwave_tools.convert INPUT OUTPUT [--to eti|eti-streamed|eti-framed|edi|edi-pft] [--skip N] [--frames N]

Exit code 0 when the input had no errors, 1 when it had, 2 when it cannot be done.
"""
from __future__ import annotations

import argparse
import copy
import sys
import time

from synwave_tools import compose, edi, transport
from synwave_tools.fic import FIB_BYTES, Ensemble
from synwave_tools.frames import Checker, Frame
from synwave_tools.inspector import Unframed, detect
from synwave_tools.receiver import edi_pieces, eti_frames

FRAME_SECONDS = 0.024
FORMATS = ("eti", "eti-streamed", "eti-framed", "edi", "edi-pft")
TICKS_PER_SECOND = 16_384_000
UNIX_2000 = 946_684_800
UTCO = 5  # TAI-UTC minus 32 seconds, unchanged since 2017
HELD = 8  # ETI frames kept at most until a FIG 0/0 says where the count is


class _Pieces:
    """What `edi_pieces` reads: whatever has arrived."""

    def __init__(self, source: transport.Source) -> None:
        self.source = source

    def read(self, size: int) -> bytes:
        return self.source.some()


def read(source: transport.Source, checker: Checker | None = None, counts: dict | None = None):
    """The logical frames of a source as (frame, TAG packet or None), checked by `checker` as they come.

    The kind of stream is taken from its first bytes. `counts` receives the transport counters of EDI."""
    checker = checker or Checker()
    counts = {} if counts is None else counts
    start = source.peek(2) if source.datagrams else source.peek(10)
    if not start:
        return
    kind = detect(start)
    counts["input"] = kind
    if kind == "edi":
        got: list = []
        analyzer = edi.Analyzer(checker=checker)
        analyzer.on_packet = lambda payload, frame: got.append((frame, payload))
        pieces = iter(source.some, b"") if source.datagrams else edi_pieces(_Pieces(source))
        try:
            for piece in pieces:
                analyzer.feed(piece)
                yield from got
                got.clear()
            analyzer.report()  # closes the PFT packets still waiting
            yield from got
        finally:
            counts.update(analyzer.counts)
        return
    stream = source if kind == "eti" else Unframed(source, kind == "eti-framed")
    for frame in eti_frames(stream, checker):
        yield frame, None


def cif_count(fic: bytes) -> int | None:
    """The CIF count of the FIG 0/0 of a frame, when it has one."""
    for at in range(0, len(fic), FIB_BYTES):
        ensemble = Ensemble()
        ensemble.feed(fic[at:at + FIB_BYTES])
        if ensemble.cif_count is not None:
            return ensemble.cif_count
    return None


class Times:
    """Gives the frames of ETI, which only carry the fraction of a second, a count modulo 5000 and whole seconds."""

    def __init__(self, seconds: int | None = None, utco: int = 0) -> None:
        self.seconds, self.utco = seconds or 0, utco
        self.tsta: int | None = None
        self.high = 0
        self.low: int | None = None

    def complete(self, frame: Frame) -> int:
        """Sets the seconds of the frame and returns its frame count modulo 5000."""
        if frame.tsta is not None:
            if self.tsta is not None and frame.tsta < self.tsta:
                self.seconds += 1
            self.tsta = frame.tsta
            frame.seconds, frame.utco = self.seconds, self.utco
        low = frame.count % 250
        if self.low is not None and low < self.low:
            self.high = (self.high + 1) % 20
        self.low = low
        count = cif_count(frame.fic)
        if count is not None and count % 250 == low:
            self.high = count // 250  # FIG 0/0 knows the upper part
        return self.high * 250 + low


class Writer:
    """Writes logical frames to a sink in one format."""

    def __init__(self, sink, kind: str, recoverable: int = 2, size: int = compose.FRAGMENT_BYTES,
                 times: Times | None = None) -> None:
        if kind not in FORMATS:
            raise ValueError(f"unknown format {kind}")
        self.sink, self.kind, self.recoverable, self.size = sink, kind, recoverable, size
        self.times = times or Times()
        self.frames = self.sent = 0
        self.held: list[Frame] | None = [] if kind.startswith("edi") else None
        if kind == "eti-framed":
            handle = getattr(sink, "handle", None)
            if handle is None or not handle.seekable():
                raise ValueError("a framed file starts with its number of frames: give a file as output")
            sink.write(bytes(4))

    def write(self, frame: Frame, payload: bytes | None = None) -> None:
        """`payload`, the TAG packet the frame came in, is passed on as it is to an EDI output."""
        self.frames += 1
        if not self.kind.startswith("edi"):
            data = compose.eti_frame(frame, padded=self.kind == "eti")
            self.sink.write(data if self.kind == "eti" else len(data).to_bytes(2, "little") + data)
        elif payload is not None:
            self._packet(payload)
        elif self.held is None:
            self._compose(frame)
        else:
            # ETI counts modulo 250. The upper part comes with FIG 0/0, which not every frame has: wait for one.
            self.held.append(frame)
            count = cif_count(frame.fic)
            if count is not None or len(self.held) > HELD:
                self._release(count)

    def _release(self, count: int | None) -> None:
        held, self.held = self.held or [], None
        if count is not None and count % 250 == held[-1].count % 250:
            self.times.high = (count - len(held) + 1) % 5000 // 250
        for frame in held:
            self._compose(frame)

    def _compose(self, frame: Frame) -> None:
        frame = copy.copy(frame)
        count = self.times.complete(frame)
        self._packet(compose.tag_packet(frame, count))

    def _packet(self, payload: bytes) -> None:
        packet = compose.af_packet(payload, self.sent)
        if self.kind == "edi":
            self.sink.write(packet)
        else:
            for fragment in compose.pft_fragments(packet, self.sent, self.recoverable, self.size):
                self.sink.write(fragment)
        self.sent += 1

    def close(self) -> None:
        if self.held:
            self._release(None)
        if self.kind == "eti-framed":
            self.sink.handle.seek(0)
            self.sink.handle.write(self.frames.to_bytes(4, "little"))
        self.sink.close()


class Pacer:
    """Holds the rhythm of the multiplex, one frame every 24 ms, without adding up the delays."""

    def __init__(self, clock=time.monotonic, sleep=time.sleep) -> None:
        self.clock, self.sleep = clock, sleep
        self.start: float | None = None
        self.count = 0

    def wait(self) -> None:
        now = self.clock()
        if self.start is None:
            self.start = now
        due = self.start + self.count * FRAME_SECONDS
        if due > now:
            self.sleep(due - now)
        elif now - due > 1.0:
            self.start, self.count = now, 0  # the source stopped for a while: do not rush to catch up
        self.count += 1


def convert(input_spec: str, writer: Writer, checker: Checker | None = None, skip: int = 0, frames: int | None = None,
            pacer: Pacer | None = None, loop: bool = False, timeout: float = 10.0, ready=None,
            opener=transport.open_source) -> dict:
    """Frames `skip` to `skip + frames` of the input go to `writer`. Returns the counters of the input."""
    checker = checker or Checker()
    counts: dict = {}
    seen = written = 0
    while True:
        before = written
        source = opener(input_spec, timeout, ready)
        try:
            checker.gap()
            stream = read(source, checker, counts)
            for frame, payload in stream:
                seen += 1
                if seen <= skip:
                    continue
                if frames is not None and written >= frames:
                    break
                if pacer is not None:
                    pacer.wait()
                writer.write(frame, payload)
                written += 1
                if frames is not None and written >= frames:
                    break
            stream.close()
        finally:
            source.close()
        if not loop or written == before or (frames is not None and written >= frames):
            break
    counts.update(frames_read=seen, frames_written=written)
    return counts


def _format_of(output: str) -> str:
    scheme = transport.address(output)[0]
    if scheme is not None:
        return "edi"
    if output.lower().endswith(".eti"):
        return "eti"
    if output.lower().endswith(".edi"):
        return "edi"
    raise ValueError("give the format with --to")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m synwave_tools.convert",
        description="Receive, convert, cut, record and replay ETI and EDI streams (no radio).",
        epilog="An endpoint is a file, - (standard input or output), udp://HOST:PORT, tcp://HOST:PORT, "
               "tcp-listen://[HOST]:PORT or, as output, ws-listen://[HOST]:PORT. Without a host: 127.0.0.1.")
    parser.add_argument("input")
    parser.add_argument("output")
    parser.add_argument("--to", choices=FORMATS, help="format of the output (from its name; edi over the network)")
    parser.add_argument("--skip", type=int, default=0, metavar="N", help="leave out the first N frames")
    parser.add_argument("--frames", type=int, metavar="N", help="stop after N frames")
    parser.add_argument("--start", type=float, metavar="SECONDS", help="like --skip, in seconds of the stream")
    parser.add_argument("--seconds", type=float, help="like --frames, in seconds of the stream")
    parser.add_argument("--realtime", action=argparse.BooleanOptionalAction, default=None,
                        help="one frame every 24 ms (default when a file is sent to the network)")
    parser.add_argument("--loop", action="store_true", help="start a file again at its end")
    parser.add_argument("--fec", type=int, default=2, metavar="N", help="edi-pft: fragments that may be lost (0: no FEC)")
    parser.add_argument("--fragment", type=int, default=compose.FRAGMENT_BYTES, metavar="BYTES",
                        help="edi-pft: largest payload of a fragment")
    parser.add_argument("--time-now", action="store_true",
                        help="ETI to EDI: whole seconds of the time stamps from the clock of this computer, not from 0")
    parser.add_argument("--wait-client", action="store_true", help="with a server output, wait for the first client")
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds of silence that end a network input (0: none)")
    options = parser.parse_args(arguments)
    skip = round(options.start / FRAME_SECONDS) if options.start is not None else options.skip
    frames = round(options.seconds / FRAME_SECONDS) if options.seconds is not None else options.frames
    checker = Checker()
    try:
        from_file = transport.address(options.input)[0] is None and options.input != "-"
        if options.loop and not from_file:
            raise ValueError("--loop needs a file as input")
        if from_file and options.input == options.output:
            raise ValueError("the output would overwrite the input")
        kind = options.to or _format_of(options.output)
        live = transport.address(options.output)[0] is not None
        realtime = from_file and live if options.realtime is None else options.realtime
        times = Times(int(time.time()) - UNIX_2000 + UTCO, UTCO) if options.time_now else Times()
        sink = transport.open_sink(options.output, options.timeout,
                                   ready=lambda port: print(f"listening on port {port}", file=sys.stderr, flush=True))
        writer = None
        try:
            if options.wait_client and isinstance(sink, transport.ServerSink):
                sink.connected.wait()
            writer = Writer(sink, kind, options.fec, options.fragment, times)
            try:
                counts = convert(options.input, writer, checker, skip, frames, Pacer() if realtime else None,
                                 options.loop, options.timeout)
            except KeyboardInterrupt:
                counts = {"frames_written": writer.frames}
        finally:
            (writer or sink).close()
    except (OSError, ValueError) as error:
        print(f"CONVERT=ERROR {error}", file=sys.stderr)
        return 2
    report = checker.report("convert")
    for name, value in counts.items():
        if value:
            print(f"{name.replace('_', ' ')}: {value}", file=sys.stderr)
    for issue in report["issues"]:
        if issue["severity"] != "info":
            print(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']} (x{issue['count']})", file=sys.stderr)
    empty = not counts.get("frames_written")
    print(f"CONVERT={'FAIL' if report['errors'] or empty else 'PASS'} format={kind} "
          f"frames={counts.get('frames_written', 0)} errors={report['errors']}", file=sys.stderr)
    return 1 if report["errors"] or empty else 0


if __name__ == "__main__":
    sys.exit(main())
