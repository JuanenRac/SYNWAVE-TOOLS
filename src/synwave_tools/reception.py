# =============================================================================
# SYNWAVE - src/synwave_tools/reception.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Receives a multiplex stream (EDI, or ETI(NI)) and keeps receiving: a web page that shows the reception and one
multicast group for each service that is switched on. No radio, nothing transmits.

    python -m synwave_tools.reception udp://:12000 --web
    python -m synwave_tools.reception udp://239.1.2.3:12000 --multicast --send "Radio One" --announce --sdp DIR
    python -m synwave_tools.reception stream.edi --multicast --all --format pcm

The page (--web) and the sending (--multicast) are both off unless asked for. Without --multicast nothing is sent.
Exit code 0, or 2 when it cannot be done.
"""
from __future__ import annotations

import argparse
import io
import sys
import threading
import time
from pathlib import Path

from synwave_tools import aac, edi, eti, loas, mp2, multicast, transport, webpage
from synwave_tools.decoder import DabPlusReader
from synwave_tools.frames import LABEL_FRAMES, Checker, Frame, printable
from synwave_tools.receiver import MAX_SILENCE, edi_pieces, eti_frames, services, sid_text

FRAME_SECONDS = 0.024
SILENT_AFTER = 2.0   # seconds without a logical frame after which the reception says so
KEEP_LABELS, KEEP_SLIDES = 5, 2


class Programme:
    """One audio service being read: its reader and, when it is sent, its RTP stream."""

    def __init__(self, station: "Station", key: str, codec: str, sub_channel: int, size: int) -> None:
        self.station, self.key, self.codec, self.sub_channel, self.size = station, key, codec, sub_channel, size
        bitrate = size * 8 // 24
        self.reader = mp2.Reader(bitrate) if codec == "dab" else DabPlusReader(bitrate)
        if codec == "dab":
            self.reader.on_frame = self._layer_two
        self.stream: multicast.Stream | None = None
        self.decoder = None
        self.problem: str | None = None
        self.rate, self.channels = 48000, 2  # of the sound, known from the first piece of it

    @property
    def pads(self):
        return self.reader.out.pads if self.codec == "dab" else self.reader.pads

    def feed(self, data: bytes) -> None:
        if self.codec == "dab":
            self.reader.feed(data)
            out = self.reader.out
            if out.pcm:
                if self.stream is not None and self.station.settings["format"] == "pcm":
                    self.stream.pcm(bytes(out.pcm), self.rate, self.channels)
                out.pcm.clear()
        else:
            for unit, seconds in self.reader.feed(data):
                self._unit(unit, seconds)
        pads = self.pads
        del pads.labels[:-KEEP_LABELS]
        del pads.slides[:-KEEP_SLIDES]

    def missing(self, frames: int) -> None:
        if self.codec == "dab+":
            for _ in range(frames):  # zeros in the place of the frames keep the super frames in step
                self.feed(bytes(self.size))
            return
        self.pads.gap()
        if self.stream is not None:
            seconds = FRAME_SECONDS * frames
            if self.station.settings["format"] == "pcm":
                self.stream.pcm(bytes(2 * self.channels * round(seconds * self.rate)), self.rate, self.channels)
            else:
                self.stream.skip(seconds, multicast.MPA_CLOCK)

    def _layer_two(self, frame: bytes) -> None:
        header = mp2.read_header(frame)
        if header is None:
            return
        self.rate, self.channels = header.sample_rate_hz, header.channels
        if self.stream is not None and self.station.settings["format"] == "coded":
            self.stream.mpa(frame, FRAME_SECONDS * 48000 / header.sample_rate_hz)

    def _unit(self, unit: bytes | None, seconds: float) -> None:
        found = self.reader.parameters
        if found is None:
            return
        self.rate = found["dac_rate_hz"]
        self.channels = 2 if found["stereo"] or found["ps"] else 1
        stream = self.stream
        if stream is None:
            return
        if self.station.settings["format"] == "coded":
            if unit is None:
                stream.skip(seconds, self.rate)
            else:  # an AudioMuxElement is a LOAS frame without its three bytes of synchronisation
                element = loas.stream([unit], self.rate, found["sbr"], found["stereo"], found["ps"])[3:]
                stream.latm(element, seconds, self.rate)
            return
        sound = None
        if unit is not None:
            settings = self.rate, found["sbr"], found["stereo"]
            if self.decoder is None or self.decoder.settings != settings:
                self.close()
                self.decoder = aac.Decoder(self.station.library, *settings)
            try:
                decoded = self.decoder.decode(unit)
            except aac.AacError:
                decoded = None
            if decoded is not None:
                sound, rate, channels = decoded
                self.rate, self.channels = rate, channels
        stream.pcm(sound if sound is not None else bytes(2 * self.channels * round(seconds * self.rate)),
                   self.rate, self.channels)

    def close(self) -> None:
        if self.decoder is not None:
            self.decoder.close()
            self.decoder = None


class Station:
    """The state of a reception: the analyzer, the programmes being read and the multicast streams. `lock` guards it
    against the web page, which reads the state and changes the switches from another thread."""

    def __init__(self, settings: dict, settings_path: str | None = None, say=print, pacer=None, announcer=None,
                 library=None, origin: str = "127.0.0.1", sdp_folder: str | None = None, send_all: bool = False,
                 wanted: tuple[str, ...] = ()) -> None:
        self.settings, self.settings_path, self.say = settings, settings_path, say
        self.pacer, self.announcer, self.library, self.origin = pacer, announcer, library, origin
        self.sdp_folder = Path(sdp_folder) if sdp_folder else None
        self.send_all, self.wanted = send_all, tuple(w.strip().casefold() for w in wanted)
        self.lock = threading.RLock()
        self.kind = "edi"
        self.analyzer = edi.Analyzer(on_frame=self.frame)
        self.checker = self.analyzer.checker
        self.programmes: dict[str, Programme] = {}
        self.places: dict[str, int] = {}   # place of a service in the list of groups, kept once given
        self.streams: dict[str, multicast.Stream] = {}
        self.descriptions: dict[str, str] = {}
        self.count: tuple[int, int] | None = None
        self.last_frame: float | None = None

    def use_eti(self) -> None:
        self.kind, self.checker = "eti", Checker()
        self.analyzer = None

    # Input ------------------------------------------------------------------------------------

    def piece(self, data: bytes) -> None:
        """An AF packet or PFT fragment of EDI."""
        with self.lock:
            self.analyzer.feed(data)

    def frame(self, frame: Frame) -> None:
        with self.lock:
            self.last_frame = time.monotonic()
            number, modulus = frame.count, frame.count_modulus
            missing = 0
            if self.count is not None:
                missing = (number - self.count[0] - 1) % modulus
            self.count = number, modulus
            if self.checker.frames >= LABEL_FRAMES:
                if self.checker.frames == LABEL_FRAMES or self.checker.frames % 42 == 0:
                    self.refresh()
                data = {s.scid: s.data for s in frame.streams}
                for programme in list(self.programmes.values()):
                    if 0 < missing <= MAX_SILENCE:
                        programme.missing(missing)
                    if programme.sub_channel in data:
                        programme.feed(data[programme.sub_channel])
            if self.announcer is not None:
                self._announce()

    # Choice -----------------------------------------------------------------------------------

    def table(self) -> list[dict]:
        return services(self.checker.ensemble, self.checker.streams)

    def selected(self, service: dict) -> bool:
        key = sid_text(service["sid"])
        entry = self.settings["services"].get(key, {})
        if "send" in entry:
            return entry["send"]
        names = {key.casefold(), (service["label"] or "").casefold(), (service["short_label"] or "").casefold()}
        return self.send_all or bool(names.intersection(self.wanted))

    def refresh(self) -> None:
        """Makes the programmes and the streams what the multiplex and the switches ask for."""
        table = [s for s in self.table() if any(p["codec"] for p in s["components"])]
        present = {}
        for service in table:
            key = sid_text(service["sid"])
            part = min((p for p in service["components"] if p["codec"]), key=lambda p: not p["primary"])
            found = self.checker.streams.get(part["sub_channel"])
            if found is None:
                continue
            present[key] = service
            self.places.setdefault(key, len(self.places))
            sending = self.settings["multicast"] and self.pacer is not None and self.selected(service)
            programme = self.programmes.get(key)
            shape = part["codec"], part["sub_channel"], found["shape"][2]
            if programme is not None and (programme.codec, programme.sub_channel, programme.size) != shape:
                self._drop(key)
                programme = None
            if not sending and not self.settings["read_labels"]:
                self._drop(key)
                continue
            if programme is None:
                try:
                    programme = self.programmes[key] = Programme(self, key, *shape)
                except ValueError as error:
                    self.say(f"{key}: {error}")
                    continue
            programme.problem = None
            if sending and programme.codec == "dab+" and self.settings["format"] == "pcm" and self.library is None:
                programme.problem, sending = "no-aac-decoder", False
            target = multicast.address_of(self.settings, key, self.places[key])
            if not sending:
                programme.stream = None
                self.streams.pop(key, None)
            else:
                stream = self.streams.get(key)
                if stream is None or stream.target != target:
                    stream = self.streams[key] = multicast.Stream(self.pacer, target)
                    self.say(f"sending {printable(service['label'] or key)} to {target[0]}:{target[1]}")
                programme.stream = stream
        for key in [k for k in self.programmes if k not in present]:
            self._drop(key)
        self._describe(present)

    def _drop(self, key: str) -> None:
        programme = self.programmes.pop(key, None)
        if programme is not None:
            programme.close()
        self.streams.pop(key, None)

    def _describe(self, present: dict) -> None:
        described = {}
        for key, stream in self.streams.items():
            programme = self.programmes[key]
            described[key] = multicast.description(
                present[key]["label"] or key, *stream.target, self.settings["ttl"], self.origin,
                self.settings["format"], programme.codec, programme.rate, programme.channels)
        if self.sdp_folder is not None and described != self.descriptions:
            self.sdp_folder.mkdir(parents=True, exist_ok=True)
            for key in self.descriptions:
                if key not in described:
                    (self.sdp_folder / f"{key}.sdp").unlink(missing_ok=True)
            for key, text in described.items():
                (self.sdp_folder / f"{key}.sdp").write_bytes(text.encode("utf-8"))
        self.descriptions = described

    def _announce(self) -> None:
        self.announcer.update(self.descriptions if self.settings["announce"] else {})

    # Switches and state -----------------------------------------------------------------------

    def switch(self, name: str, value, key: str | None = None) -> None:
        """A switch of the page: multicast, announce, read_labels, format, or send of one service."""
        with self.lock:
            changed = {**self.settings, "services": {k: dict(v) for k, v in self.settings["services"].items()}}
            if key is not None:
                if name != "send":
                    raise ValueError("a service has the switch send only")
                if key not in {sid_text(s["sid"]) for s in self.table()}:
                    raise ValueError("no such service")
                changed["services"].setdefault(key, {})["send"] = value
            elif name in ("multicast", "announce", "read_labels", "format"):
                changed[name] = value
            else:
                raise ValueError("no such switch")
            if name == "format" and value != self.settings["format"]:
                self.streams.clear()  # another payload type: a new stream
            self.settings = multicast.check_settings(changed)
            if self.settings_path:
                multicast.save_settings(self.settings_path, self.settings)
            if self.checker.frames >= LABEL_FRAMES:
                self.refresh()
            if self.announcer is not None:
                self._announce()

    def slide(self, key: str) -> bytes | None:
        with self.lock:
            programme = self.programmes.get(key)
            if programme is None or not programme.pads.slides:
                return None
            return programme.pads.slides[-1]["data"]

    def state(self) -> dict:
        """Everything the page shows. Labels come from the stream: show them as text only."""
        with self.lock:
            age = None if self.last_frame is None else round(time.monotonic() - self.last_frame, 1)
            rows = []
            for service in self.table():
                key = sid_text(service["sid"])
                programme, stream = self.programmes.get(key), self.streams.get(key)
                part = min((p for p in service["components"] if p["codec"]), key=lambda p: not p["primary"],
                           default=None)
                labels = programme.pads.labels if programme else []
                target = (multicast.address_of(self.settings, key, self.places[key]) if key in self.places else None)
                rows.append({"sid": key, "label": service["label"], "codec": part["codec"] if part else None,
                             "bitrate_kbps": part["bitrate_kbps"] if part else None,
                             "selected": self.selected(service), "sending": stream is not None,
                             "address": f"{target[0]}:{target[1]}" if target else None,
                             "packets": stream.packets if stream else 0,
                             "text": labels[-1]["text"] if labels else None,
                             "picture": bool(programme and programme.pads.slides),
                             "problem": programme.problem if programme else None})
            issues = [{k: e[k] for k in ("severity", "code", "message", "count")}
                      for e in self.checker.issues.found.values()]
            return {"input": self.kind, "status": "waiting" if age is None else
                    "silent" if age > SILENT_AFTER else "receiving", "seconds_since_frame": age,
                    "frames": self.checker.frames, "counts": dict(self.analyzer.counts) if self.analyzer else {},
                    "ensemble": {"eid": self.checker.ensemble.eid, "label": self.checker.ensemble.label},
                    "services": rows, "issues": issues,
                    "switches": {k: self.settings[k] for k in ("multicast", "announce", "read_labels", "format")},
                    "send_errors": self.pacer.errors + self.pacer.dropped if self.pacer else 0}

    def close(self) -> None:
        with self.lock:
            if self.announcer is not None:
                self.announcer.close()
            for key in list(self.programmes):
                self._drop(key)
            self._describe({})


# Running ------------------------------------------------------------------------------------------

def receive(station: Station, source: transport.Source, realtime: bool = False, stop=None) -> None:
    """Gives the station everything the source has, until it ends."""
    if source.datagrams:
        while not (stop and stop.is_set()) and (data := source.some()):
            station.piece(data)
        return
    first = source.peek(2)
    started, frames = time.monotonic(), 0

    def wait() -> None:
        nonlocal frames
        frames += 1
        if realtime and (left := started + frames * FRAME_SECONDS - time.monotonic()) > 0:
            time.sleep(left)

    if first in (b"AF", b"PF"):
        class Blocks:  # edi_pieces reads blocks: give it what is there, not after a full block
            def read(self, _size):
                return source.some()

        for piece in edi_pieces(Blocks()):
            if stop and stop.is_set():
                return
            before = station.checker.frames
            station.piece(piece)
            if station.checker.frames > before:
                wait()
        with station.lock:
            station.analyzer.report()  # closes the PFT packets still waiting
    else:
        station.use_eti()
        while not (stop and stop.is_set()) and (data := source.read(eti.FRAME_BYTES)):
            with station.lock:  # the page reads the checker too
                for frame in eti_frames(io.BytesIO(data), station.checker):
                    station.frame(frame)
            wait()


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synwave_tools.reception",
                                     description="Receive a multiplex stream: web page and one multicast group for each service.")
    parser.add_argument("input", help="file, -, udp://[HOST]:PORT, tcp://HOST:PORT or tcp-listen://[HOST]:PORT")
    parser.add_argument("--settings", metavar="FILE", help="JSON of the switches and groups; the page saves it")
    parser.add_argument("--multicast", action="store_true", help="send the services that are chosen (off by default)")
    parser.add_argument("--send", action="append", default=[], metavar="NAME|SID", help="a service to send (repeat)")
    parser.add_argument("--all", action="store_true", help="send every audio service")
    parser.add_argument("--format", choices=multicast.FORMATS, help="coded (as received, default) or pcm (L16)")
    parser.add_argument("--group", help="multicast group of the first service (default 239.69.10.1)")
    parser.add_argument("--port", type=int, help="UDP port of the groups (default 5004)")
    parser.add_argument("--ttl", type=int, help="hops of the packets (default 1: the local network)")
    parser.add_argument("--interface", help="address of the network interface that sends")
    parser.add_argument("--announce", action="store_true", help="announce the groups with SAP (off by default)")
    parser.add_argument("--sdp", metavar="DIR", help="write an SDP file for each service being sent")
    parser.add_argument("--web", nargs="?", const="127.0.0.1:8080", metavar="ADDRESS:PORT",
                        help="serve the reception page (off by default; without ADDRESS, 127.0.0.1)")
    parser.add_argument("--web-control", action="store_true", help="let the page change the switches (off by default)")
    parser.add_argument("--password-file", metavar="FILE", help="the page asks for this password (any user name)")
    parser.add_argument("--labels", action="store_true", help="read the label and picture of every service, also unsent")
    parser.add_argument("--no-realtime", action="store_true", help="a file as fast as it can be read")
    parser.add_argument("--timeout", type=float, default=0.0, help="seconds of silence that end a network input")
    options = parser.parse_args(arguments)

    def say(text: str) -> None:
        print(text, flush=True)

    sock = pacer = station = server = source = None
    try:
        settings = multicast.load_settings(options.settings)
        written = {name: getattr(options, name) for name in ("format", "group", "port", "ttl", "interface")
                   if getattr(options, name) is not None}
        for name, flag in (("multicast", options.multicast), ("announce", options.announce),
                           ("read_labels", options.labels)):
            if flag:
                written[name] = True
        settings = multicast.check_settings({**settings, **written})
        is_file = options.input != "-" and "://" not in options.input
        announcer = None
        origin = multicast.origin_address(settings["interface"])
        if settings["multicast"] or options.web_control:
            sock = multicast.open_socket(settings["ttl"], settings["interface"])
            pacer = multicast.Pacer(sock, paced=not (is_file and options.no_realtime))
            announcer = multicast.Announcer(sock, origin)
        station = Station(settings, options.settings, say, pacer, announcer, aac.load(), origin, options.sdp,
                          options.all, tuple(options.send))
        if options.web:
            password = transport.read_password(options.password_file) if options.password_file else None
            server = webpage.serve(station, options.web, password, options.web_control)
            say(f"page at http://{options.web.rpartition(':')[0] or '127.0.0.1'}:{server.server_address[1]}/")
        source = transport.open_source(options.input, options.timeout)
        receive(station, source, realtime=is_file and not options.no_realtime)
        if options.web and is_file:
            say("the input has ended; the page stays until Ctrl+C")
            threading.Event().wait()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(f"RECEPTION=ERROR {error}", file=sys.stderr)
        return 2
    finally:
        if station is not None:
            station.close()
        if pacer is not None:
            pacer.close()
        if sock is not None:
            sock.close()
        if server is not None:
            server.shutdown()
            server.server_close()
        if source is not None and options.input != "-":
            source.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
