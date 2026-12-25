# =============================================================================
# SYNWAVE - src/synwave_tools/receiver.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A software receiver for ETI(NI) and EDI streams (no radio): the services, one of them chosen, its sound, its dynamic
label and slideshow and a level meter.

    python -m synwave_tools.receiver stream.eti --list
    python -m synwave_tools.receiver stream.edi --service "Radio One" --wav out.wav [--out DIR] [--meter]
    some-source | python -m synwave_tools.receiver - --service 4001 --pcm - | some-player
    python -m synwave_tools.receiver --listen 127.0.0.1:12000 --service 4001 --wav - > out.wav

The input is read as it arrives. DAB (MPEG layer II) is decoded here; the AAC sound of DAB+ by libfaad2 when the system
has it. When the sound goes to standard output, everything else goes to standard error. Exit code 0 without errors, 1
with errors (with --strict also with warnings), 2 when there is nothing to do.
"""
from __future__ import annotations

import argparse
import json
import math
import socket
import struct
import sys
import wave
from array import array
from operator import mul
from pathlib import Path

from synwave_tools import aac, edi, eti, loas, mp2
from synwave_tools.decoder import DabPlusReader, _write_common, label_lines, pad_report
from synwave_tools.frames import LABEL_FRAMES, Checker, Frame, printable

SELECT_FRAMES = 500   # twelve seconds: how long the choice of a service is waited for
MAX_SILENCE = 250     # logical frames of silence put in for frames that are missing
CODECS = {0: "dab", 63: "dab+"}  # audio component type of FIG 0/2
FLOOR_DB = -120.0


# Services -----------------------------------------------------------------------------------------

def services(ensemble, streams: dict) -> list[dict]:
    """The services of the ensemble with their audio components."""
    out = []
    for sid, service in sorted(ensemble.services.items()):
        components = []
        for part in service.get("components", []):
            ident = part.get("sub_channel")
            stream = streams.get(ident)
            components.append({"sub_channel": ident, "primary": part["primary"],
                               "codec": CODECS.get(part.get("type")) if part["transport"] == 0 else None,
                               "bitrate_kbps": stream["shape"][2] * 8 // 24 if stream else None})
        out.append({"sid": sid, "label": service.get("label"), "short_label": service.get("short_label"),
                    "components": components})
    return out


def sid_text(sid: int) -> str:
    return f"{sid:04X}" if sid <= 0xFFFF else f"{sid:08X}"


def service_lines(ensemble, table: list[dict]) -> str:
    eid = "unknown" if ensemble.eid is None else f"{ensemble.eid:04X}"
    lines = [f"ensemble {eid} {printable(ensemble.label or '(no label)')}"]
    for service in table:
        parts = []
        for part in service["components"]:
            if part["codec"] is None:
                parts.append("data (not played)")
            else:
                name = "DAB" if part["codec"] == "dab" else "DAB+"
                parts.append(f"sub-channel {part['sub_channel']}, {name}, {part['bitrate_kbps'] or '?'} kbit/s")
        lines.append(f"  {sid_text(service['sid'])}  {printable(service['label'] or '(no label)'):16}  {'; '.join(parts) or '-'}")
    return "\n".join(lines)


def find(table: list[dict], wanted: str | None, component: int = 0, first: bool = False) -> tuple[dict, dict] | None:
    """(service, audio component) of the service asked for by identifier or name, or of the only one there is (with
    `first`, of the first). Component 0 is the primary one, the others follow in the order of the stream."""
    def audio(service):
        parts = [p for p in service["components"] if p["codec"]]
        parts.sort(key=lambda p: not p["primary"])
        return parts[component] if 0 <= component < len(parts) else None

    if wanted is None:
        found = [s for s in table if audio(s)]
        return (found[0], audio(found[0])) if found and (first or len(found) == 1) else None
    name = wanted.strip().casefold()
    try:
        number = int(name, 16)
    except ValueError:
        number = None
    named = [s for s in table if name in {(s["label"] or "").casefold(), (s["short_label"] or "").casefold()}]
    for service in named or [s for s in table if s["sid"] == number]:
        if audio(service):
            return service, audio(service)
    return None


# Level meter --------------------------------------------------------------------------------------

def decibels(value: float) -> float:
    return round(20 * math.log10(value / 32768), 1) if value > 0 else FLOOR_DB


class Meter:
    """Peak and RMS of each channel, over the whole sound and over windows of `every` seconds."""

    def __init__(self, every: float | None = None, say=None) -> None:
        self.every, self.say = every, say
        self.total: list[list] = []  # [peak, sum of squares, samples] per channel
        self.window: list[list] = []
        self.seconds = 0.0
        self.in_window = 0.0

    def add(self, pcm: bytes, rate: int, channels: int) -> None:
        if mp2.np is None:
            values = array("h", pcm)
            if sys.byteorder == "big":
                values.byteswap()
        else:
            values = mp2.np.frombuffer(pcm, "<i2")
        if len(self.total) != channels:
            self.total = [[0, 0, 0] for _ in range(channels)]
            self.window = [[0, 0, 0] for _ in range(channels)]
        for channel in range(channels):
            samples = values[channel::channels]
            if not len(samples):
                continue
            if mp2.np is None:
                peak, squares = max(map(abs, samples)), sum(map(mul, samples, samples))
            else:  # the same whole numbers, added in C
                wide = samples.astype(mp2.np.int64)
                peak, squares = int(mp2.np.abs(wide).max()), int(wide @ wide)
            for entry in (self.total[channel], self.window[channel]):
                entry[0] = max(entry[0], peak)
                entry[1] += squares
                entry[2] += len(samples)
        length = len(values) / channels / rate
        self.seconds += length
        self.in_window += length
        if self.every and self.in_window >= self.every - 1e-9:
            self.show()

    def show(self) -> None:
        parts = []
        for name, (peak, squares, count) in zip(("L", "R") if len(self.window) == 2 else ("M",), self.window):
            rms = decibels(math.sqrt(squares / count)) if count else FLOOR_DB
            bar = max(0, min(20, round((rms + 60) / 3)))
            parts.append(f"{name} {rms:6.1f} dBFS rms {decibels(peak):6.1f} peak [{'#' * bar}{'-' * (20 - bar)}]")
        self.say(f"level {self.seconds:8.1f} s  " + "  ".join(parts))
        self.window = [[0, 0, 0] for _ in self.window]
        self.in_window = 0.0

    def levels(self) -> dict:
        return {"peak_dbfs": [decibels(peak) for peak, _, _ in self.total],
                "rms_dbfs": [decibels(math.sqrt(squares / count)) if count else FLOOR_DB
                             for _, squares, count in self.total]}


# Sound out ----------------------------------------------------------------------------------------

def wav_header(rate: int, channels: int) -> bytes:
    """The header of a WAV of 16 bit samples whose length is not known in advance: the largest one, as programs that write
    WAV to a pipe do."""
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", 0xFFFFFFFF, b"WAVE", b"fmt ", 16, 1, channels, rate,
                       rate * channels * 2, channels * 2, 16, b"data", 0xFFFFFFFF)


class Sound:
    """Writes the samples to a WAV file, to standard output as WAV, or as raw samples. It keeps the rate and channels
    it started with."""

    def __init__(self, wav: str | None, pcm: str | None, say) -> None:
        self.wav, self.pcm, self.say = wav, pcm, say
        self.form: tuple[int, int] | None = None
        self.samples = 0  # per channel
        self.wave = self.stream = self.raw = None

    def write(self, data: bytes, rate: int, channels: int) -> None:
        if self.form is None:
            self.form = rate, channels
            self._open(rate, channels)
        if channels != self.form[1]:
            values = array("h", data)
            if self.form[1] == 2 and channels == 1:
                data = array("h", (v for value in values for v in (value, value))).tobytes()
            else:
                data = values[0::channels].tobytes()
        if rate != self.form[0]:
            raise ValueError("the sample rate changes within the stream")
        self.samples += len(data) // (2 * self.form[1])
        if self.wave is not None:
            self.wave.writeframesraw(data)
        for target in (self.stream, self.raw):
            if target is not None:
                target.write(data)
                target.flush()

    def silence(self, seconds: float) -> None:
        if self.form is not None:
            rate, channels = self.form
            self.write(bytes(2 * channels * round(seconds * rate)), rate, channels)

    def _open(self, rate: int, channels: int) -> None:
        if self.wav == "-":
            self.stream = sys.stdout.buffer
            self.stream.write(wav_header(rate, channels))
        elif self.wav:
            self.wave = wave.open(self.wav, "wb")
            self.wave.setnchannels(channels)
            self.wave.setsampwidth(2)
            self.wave.setframerate(rate)
        if self.pcm:
            self.raw = sys.stdout.buffer if self.pcm == "-" else open(self.pcm, "wb")
            self.say(f"raw samples: signed 16 bit little endian, {rate} Hz, {channels} channels")

    def close(self) -> None:
        if self.wave is not None:
            self.wave.close()
        if self.raw is not None and self.pcm != "-":
            self.raw.close()


# The receiver -------------------------------------------------------------------------------------

class Receiver:
    """Takes the logical frames in order. Choose with a service (identifier or name) or a sub-channel."""

    def __init__(self, checker: Checker, sound: Sound, meter: Meter, say, service: str | None = None,
                 subchannel: int | None = None, library=None, component: int = 0, first: bool = False,
                 untouched=None) -> None:
        self.checker, self.sound, self.meter, self.say = checker, sound, meter, say
        self.component, self.first, self.untouched = component, first, untouched
        self.wanted, self.subchannel, self.library = service, subchannel, library
        self.chosen: dict | None = None
        self.waiting: list[Frame] = []
        self.reader = None
        self.decoder: aac.Decoder | None = None
        self.codec: str | None = None
        self.size = 0  # bytes of the sub-channel in a logical frame
        self.count: tuple[int, int] | None = None
        self.labels_said = 0
        self.decode_errors = 0
        self.no_aac: str | None = None

    def frame(self, frame: Frame) -> None:
        if self.chosen is None:
            self.waiting.append(frame)
            self._choose(len(self.waiting) >= SELECT_FRAMES)
        else:
            self._play(frame)

    def finish(self) -> None:
        if self.chosen is None:
            self._choose(True)
        if self.codec == "dab":
            self.reader.finish()
            self._take_dab()
        self._say_labels()
        if self.decoder is not None:
            self.decoder.close()

    def _choose(self, final: bool) -> None:
        ensemble, streams = self.checker.ensemble, self.checker.streams
        table = services(ensemble, streams)
        # Without a choice, the only service can only be known once all the information has had time to arrive.
        complete = final or len(self.waiting) >= LABEL_FRAMES
        if self.subchannel is not None:
            ident = self.subchannel
            match = next(((s, p) for s in table for p in s["components"] if p["sub_channel"] == ident and p["codec"]), None)
            if match is None and not complete:
                return
            service, part = match or (None, {"sub_channel": ident, "codec": None})
        else:
            match = (find(table, self.wanted, self.component, self.first)
                     if self.wanted is not None or complete else None)
            if match is None:
                if final:
                    what = f"there is no audio service {self.wanted!r}" if self.wanted else "choose a service with --service"
                    raise ValueError(f"{what}\n{service_lines(ensemble, table)}")
                return
            service, part = match
        ident = part["sub_channel"]
        if ident not in streams:
            if final:
                raise ValueError(f"the stream has no sub-channel {ident}")
            return
        self.size = streams[ident]["shape"][2]
        bitrate = self.size * 8 // 24
        codec = part["codec"]
        if codec is None:
            data = b"".join(s.data for f in self.waiting for s in f.streams if s.scid == ident)
            codec = "dab" if mp2.looks_like_layer_two(data, bitrate) else "dab+"
        self.codec = codec
        self.chosen = {"sub_channel": ident, "codec": codec, "bitrate_kbps": bitrate,
                       "sid": service["sid"] if service else None, "label": service["label"] if service else None}
        self.reader = mp2.Reader(bitrate) if codec == "dab" else DabPlusReader(bitrate)
        if codec == "dab" and self.untouched is not None:
            self.reader.on_frame = self._as_received
        name = printable(self.chosen["label"] or f"sub-channel {ident}")
        self.say(f"playing {name}: sub-channel {ident}, {'DAB' if codec == 'dab' else 'DAB+'}, {bitrate} kbit/s")
        waiting, self.waiting = self.waiting, []
        for frame in waiting:
            self._play(frame)

    def _play(self, frame: Frame) -> None:
        number, modulus = frame.count, frame.count_modulus
        if self.count is not None:
            missing = (number - self.count[0] - 1) % modulus
            if 0 < missing <= MAX_SILENCE:
                self._missing(missing)
        self.count = number, modulus
        for stream in frame.streams:
            if stream.scid == self.chosen["sub_channel"]:
                self._bytes(stream.data)
                break

    def _missing(self, frames: int) -> None:
        """Logical frames that did not arrive: the sound keeps its time."""
        if self.codec == "dab":
            self.reader.out.pads.gap()
            self.sound.silence(0.024 * frames)
        else:  # zeros in the place of the frames: the super frames they spoil become silence
            for _ in range(frames):
                self._bytes(bytes(self.size))

    def _bytes(self, data: bytes) -> None:
        if self.codec == "dab":
            self.reader.feed(data)
            self._take_dab()
        else:
            for unit, seconds in self.reader.feed(data):
                self._unit(unit, seconds)
        self._say_labels()

    def _as_received(self, data: bytes) -> None:
        self.untouched.write(data)
        self.untouched.flush()

    def _take_dab(self) -> None:
        out = self.reader.out
        if out.pcm:
            self._sound(bytes(out.pcm), out.header.sample_rate_hz, out.header.channels)
            out.pcm.clear()

    def _unit(self, unit: bytes | None, seconds: float) -> None:
        if unit is not None and self.untouched is not None:
            found = self.reader.parameters
            self._as_received(loas.stream([unit], found["dac_rate_hz"], found["sbr"], found["stereo"], found["ps"]))
        if self.library is None:
            self.no_aac = "there is no AAC decoder here: install libfaad2"
            return
        if unit is None:
            self.sound.silence(seconds)
            return
        parameters = self.reader.parameters
        settings = parameters["dac_rate_hz"], parameters["sbr"], parameters["stereo"]
        if self.decoder is None or self.decoder.settings != settings:
            if self.decoder is not None:
                self.decoder.close()
            self.decoder = aac.Decoder(self.library, *settings)
        try:
            decoded = self.decoder.decode(unit)
        except aac.AacError:
            self.decode_errors += 1
            self.sound.silence(seconds)
            return
        if decoded is not None:
            self._sound(*decoded)

    def _sound(self, data: bytes, rate: int, channels: int) -> None:
        self.sound.write(data, rate, channels)
        self.meter.add(data, rate, channels)

    def _say_labels(self) -> None:
        if self.reader is None:
            return
        labels = (self.reader.out.pads if self.codec == "dab" else self.reader.pads).labels
        for label in labels[self.labels_said:]:
            self.say(f"label: {printable(label['text'])}")
        self.labels_said = len(labels)

    def report(self, kind: str) -> tuple[dict, object]:
        """(report, what the programme associated data carried)."""
        transport = self.checker.report(kind)
        if self.codec == "dab":
            result = self.reader.out
            found = [{"severity": s, "code": c, "message": m, "count": n, "first_frame": f}
                     for (s, c, m), (n, f) in result.problems.items()]
            pads, counts = result.pads, result.counts
        else:
            found = self.reader.finish()
            pads, counts = self.reader.pads, self.reader.counts
        if self.decode_errors:
            found.append({"severity": "error", "code": "aac-decode", "count": self.decode_errors, "first_frame": None,
                          "message": "libfaad2 could not decode an access unit"})
        if self.no_aac:
            found.append({"severity": "warning", "code": "no-aac-decoder", "count": 1, "first_frame": None,
                          "message": self.no_aac})
        if transport["errors"]:
            found.append({"severity": "error", "code": f"{kind}-errors", "count": transport["errors"], "first_frame": None,
                          "message": f"the {kind.upper()} stream has errors: see the {kind.upper()} analyzer"})
        errors = sum(1 for issue in found if issue["severity"] == "error")
        warnings = sum(1 for issue in found if issue["severity"] == "warning")
        audio = {"decoded": bool(self.meter.total)}
        if self.meter.total:
            audio.update(seconds=round(self.meter.seconds, 3), channels=len(self.meter.total),
                         decoder="layer II of this repository" if self.codec == "dab" else "libfaad2",
                         **self.meter.levels())
        report = {"result": "FAIL" if errors else "PASS", "errors": errors, "warnings": warnings, "issues": found,
                  "ensemble": {"eid": self.checker.ensemble.eid, "label": self.checker.ensemble.label},
                  "service": self.chosen, "codec": self.codec, "audio": audio, "counts": counts,
                  "pad": pad_report(pads), kind: {k: transport[k] for k in ("result", "errors", "warnings", "frames")}}
        return report, pads


def text_report(report: dict) -> str:
    audio, pad, service = report["audio"], report["pad"], report["service"]
    lines = [f"RECEIVER={report['result']} errors={report['errors']} warnings={report['warnings']}"]
    if audio.get("seconds"):
        lines.append(f"audio: {audio['seconds']} s, {audio['channels']} channels, decoded by {audio['decoder']}; "
                     f"rms {audio['rms_dbfs']} dBFS, peak {audio['peak_dbfs']} dBFS")
    else:
        lines.append(f"audio: none of sub-channel {service['sub_channel']}")
    lines.append(f"labels: {len(pad['labels'])}, pictures: {len(pad['slides'])}")
    lines += [f"label: {line}" if not line.startswith(" ") else line for line in label_lines(pad["labels"])]
    lines += [f"picture: {slide['file']} ({slide['bytes']} bytes)" for slide in pad["slides"]]
    lines += [f"{i['severity'].upper()} {i['code']} x{i['count']}: {i['message']}" for i in report["issues"]]
    return "\n".join(lines)


# Input --------------------------------------------------------------------------------------------

def edi_pieces(source, first: bytes = b""):
    """The AF packets and PFT fragments of a stream as they arrive."""
    buffer = bytearray(first)
    while True:
        while len(buffer) >= 14:
            size = 0
            if buffer[:2] == b"AF":
                length = int.from_bytes(buffer[2:6], "big")
                size = 12 + length if length <= edi.MAX_AF_PAYLOAD else 0
            elif buffer[:2] == b"PF":
                flags = buffer[10] << 8 | buffer[11]
                size = 14 + (2 if flags & 0x8000 else 0) + (4 if flags & 0x4000 else 0) + (flags & 0x3FFF)
            if not size:  # not the start of a piece: drop it up to the next mark
                marks = [at for at in (buffer.find(b"AF", 1), buffer.find(b"PF", 1)) if at > 0]
                size = min(marks) if marks else len(buffer) - 1
            elif len(buffer) < size:
                break
            yield bytes(buffer[:size])
            del buffer[:size]
        chunk = source.read(4096)
        if not chunk:
            break
        buffer += chunk
    yield from edi.split(bytes(buffer))


def eti_frames(source, checker: Checker, first: bytes = b""):
    """The frames of an ETI(NI) stream as they arrive; damaged ones are reported and left out."""
    number = 0
    while True:
        data = first + source.read(eti.FRAME_BYTES - len(first))
        first = b""
        if not data:
            return
        try:
            frame, notes = eti.read_frame(data)
        except eti.FrameError as error:
            checker.issues.add("error", error.code, str(error), number)
            checker.gap()
        else:
            for severity, code, message in notes:
                checker.issues.add(severity, code, message, number)
            checker.feed(frame)
            yield frame
        number += 1


def datagrams(address: str, limit: int, timeout: float, ready=None):
    host, _, port = address.rpartition(":")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
        sock.bind((host or "127.0.0.1", int(port)))
        sock.settimeout(timeout)
        if ready is not None:
            ready(sock.getsockname()[1])
        for _ in range(limit):
            try:
                yield sock.recv(65536)
            except TimeoutError:
                return


def run(options, say) -> int:
    holder: dict = {}
    sound = Sound(options.wav, options.pcm, say)
    meter = Meter(options.meter, say)
    listing = options.list
    untouched = None

    def make(checker: Checker) -> Receiver:
        holder["receiver"] = Receiver(checker, sound, meter, say, options.service, options.subchannel,
                                      None if listing else aac.load(), options.component, options.first, untouched)
        return holder["receiver"]

    def listed(checker: Checker) -> bool:
        """True when everything the list needs has arrived."""
        table = services(checker.ensemble, checker.streams)
        return (checker.frames >= 2 * LABEL_FRAMES and checker.ensemble.label is not None and bool(table)
                and all(s["label"] and s["components"] for s in table))

    source = None
    try:
        if options.untouched and not listing:
            untouched = sys.stdout.buffer if options.untouched == "-" else open(options.untouched, "wb")
        if options.listen is None:
            source = sys.stdin.buffer if options.input == "-" else open(options.input, "rb")
            first = source.read(2)
        kind = "edi" if options.listen is not None or first in (b"AF", b"PF") else "eti"
        if kind == "eti":
            checker = Checker()
            receiver = make(checker)
            for frame in eti_frames(source, checker, first):
                if listing:
                    if listed(checker):
                        break
                else:
                    receiver.frame(frame)
        else:
            analyzer = edi.Analyzer(on_frame=None if listing else lambda frame: holder["receiver"].frame(frame))
            checker = analyzer.checker
            receiver = make(checker)
            pieces = (datagrams(options.listen, options.datagrams, options.timeout) if options.listen is not None
                      else edi_pieces(source, first))
            for piece in pieces:
                analyzer.feed(piece)
                if listing and listed(checker):
                    break
            if not listing:
                analyzer.report()  # closes the PFT packets still waiting
        if listing:
            table = services(checker.ensemble, checker.streams)
            if options.json:
                say(json.dumps({"ensemble": {"eid": checker.ensemble.eid, "label": checker.ensemble.label},
                                "services": table}, indent=2))
            else:
                say(service_lines(checker.ensemble, table))
            return 0 if table else 2
        receiver.finish()
        if receiver.no_aac and (options.wav or options.pcm):
            raise ValueError(receiver.no_aac)
        report, pads = receiver.report(kind)
        if options.out:
            folder = Path(options.out)
            folder.mkdir(parents=True, exist_ok=True)
            _write_common(folder, report, pads)
    finally:
        sound.close()
        if untouched is not None and options.untouched != "-":
            untouched.close()
        if source is not None and options.input != "-":
            source.close()
    say(json.dumps(report, indent=2) if options.json else text_report(report))
    return 1 if report["errors"] or (options.strict and report["warnings"]) else 0


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synwave_tools.receiver",
                                     description="Receive a programme of an ETI(NI) or EDI stream (no radio).")
    parser.add_argument("input", nargs="?", help="ETI(NI) or EDI file, or - for standard input")
    parser.add_argument("--listen", metavar="ADDRESS:PORT", help="take EDI over UDP instead; without ADDRESS, 127.0.0.1 (0.0.0.0: every interface)")
    parser.add_argument("--datagrams", type=int, default=1_000_000, help="datagrams to take with --listen")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds of silence that end --listen")
    parser.add_argument("--list", action="store_true", help="show the services and stop")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--service", metavar="NAME|SID", help="label or hexadecimal identifier of the service")
    which.add_argument("--subchannel", type=int, help="or the number of its sub-channel")
    parser.add_argument("--first", action="store_true", help="without --service, play the first audio service")
    parser.add_argument("--component", type=int, default=0, metavar="N",
                        help="which audio component of the service: 0 is the primary one")
    parser.add_argument("--untouched", metavar="FILE",
                        help="write the audio as received, not decoded: MP2 frames, or LOAS for DAB+ (- for standard output)")
    parser.add_argument("--wav", metavar="FILE", help="write the sound as WAV (- for standard output)")
    parser.add_argument("--pcm", metavar="FILE", help="write raw 16 bit samples (- for standard output)")
    parser.add_argument("--out", metavar="DIR", help="write labels (dls.txt), pictures and report.json there")
    parser.add_argument("--meter", nargs="?", type=float, const=1.0, metavar="SECONDS",
                        help="show the level of the sound every so many seconds of it")
    parser.add_argument("--json", action="store_true", help="machine readable report")
    parser.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    options = parser.parse_args(arguments)
    if (options.input is None) == (options.listen is None):
        parser.error("give a file (or -) or --listen")
    piped = [options.wav, options.pcm, options.untouched].count("-")
    if piped > 1:
        parser.error("only one of --wav, --pcm and --untouched can use standard output")
    out = sys.stderr if piped else sys.stdout

    def say(text: str) -> None:
        print(text, file=out, flush=True)

    try:
        return run(options, say)
    except (OSError, ValueError) as error:
        print(f"RECEIVER=ERROR {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
