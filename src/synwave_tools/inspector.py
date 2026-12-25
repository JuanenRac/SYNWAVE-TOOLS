# =============================================================================
# SYNWAVE - src/synwave_tools/inspector.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Inspector of DAB ETI(NI) and EDI streams: everything the Fast Information Channel says, how often it says it, and the
checks of the two analyzers.

    python -m synwave_tools.inspector stream [--json] [--strict] [--figs] [--carousel] [--fig 0/1] [--frames N]
                                             [--ignore-errors] [--fic] [--extract SUBCHANNEL FILE]
    python -m synwave_tools.inspector --listen 127.0.0.1:12000 [--datagrams 500] [--timeout 5]
    python -m synwave_tools.inspector --connect 127.0.0.1:12000 [--bytes 1000000] [--timeout 5]

The kind of stream is taken from its first bytes: EDI (AF packets or PFT fragments) or ETI(NI) as frames of 6144 bytes,
with a length before each frame ("streamed") or with the number of frames first ("framed"). `--fic` reads FIBs alone.
Exit code 0 without errors, 1 with errors (with --strict also with warnings), 2 when the input cannot be read.
"""
from __future__ import annotations

import datetime
import io
import json
import sys
from contextlib import nullcontext

from synwave_tools import charset, edi, eti, figs
from synwave_tools.crc import crc16
from synwave_tools.fic import FIB_BYTES, UEP_TABLE
from synwave_tools.frames import TICKS_PER_SECOND, Checker, Frame, printable, text_report

MAX_ENTRIES = 2048      # different entries kept of one kind of FIG
MAX_LISTED = 200_000    # FIGs kept for --figs and --carousel
SECOND_FRAMES = 1000 / 24
FIG00_PERIOD = 4        # frames between two FIG 0/0 in transmission mode I
MAX_CACHED = 4096       # different FIGs whose decoding is kept: the carousel sends the same ones over and over


def fig_blocks(fib: bytes):
    """(type, data field) of the FIGs of one FIB; (None, rest) for a FIG that runs past its end."""
    at = 0
    while at < 30 and fib[at] != 0xFF:
        kind, length = fib[at] >> 5, fib[at] & 0x1F
        if length == 0 or at + 1 + length > 30:
            yield None, fib[at:30]
            return
        yield kind, fib[at + 1:at + 1 + length]
        at += 1 + length


class Inspector(Checker):
    """The checks of `Checker`, plus everything the FIC carries."""

    def __init__(self, listing: bool = False, only: set | None = None, ignore_errors: bool = False) -> None:
        super().__init__()
        self.listing = listing
        self.only = only or set()
        self.ignore_errors = ignore_errors
        self.entries: dict[str, dict[str, dict]] = {}
        self.labels: dict[tuple, dict] = {}
        self.segments: dict[tuple, dict] = {}
        self.rates: dict[str, dict] = {}
        self.listed: list[dict] = []
        self.fibs = self.bad_fibs = 0
        self._decoded: dict[tuple, dict] = {}
        self.mnsc_frames = 0

    # ----- reading -----
    def _fic(self, frame: Frame, number: int) -> None:
        super()._fic(frame, number)
        if frame.mnsc not in (None, 0xFFFF):
            self.mnsc_frames += 1
        for index in range(len(frame.fic) // FIB_BYTES):
            fib = frame.fic[index * FIB_BYTES:(index + 1) * FIB_BYTES]
            self.fibs += 1
            good = crc16(fib[:30]) == int.from_bytes(fib[30:], "big")
            if not good:
                self.bad_fibs += 1
                if not self.ignore_errors:
                    continue
            for kind, data in fig_blocks(fib):
                if kind is not None:
                    self._fig(kind, data, number, index)

    def _fig(self, kind: int, data: bytes, frame: int, fib: int) -> None:
        key = (kind, bytes(data))
        decoded = self._decoded.get(key)
        repeated = decoded is not None  # already decoded and remembered; the report never changes a decoded FIG
        if not repeated:
            decoded = figs.decode(kind, key[1])
            if len(self._decoded) < MAX_CACHED:
                self._decoded[key] = decoded
        name = decoded["fig"]
        rate = self.rates.get(name)
        if rate is None:
            rate = self.rates[name] = {"count": 0, "first": frame, "last": frame, "max_gap": 0}
        rate["max_gap"] = max(rate["max_gap"], frame - rate["last"])
        rate["last"] = frame
        rate["count"] += 1
        if self.listing and len(self.listed) < MAX_LISTED and (not self.only or name in self.only):
            self.listed.append({"frame": frame, "fib": fib, **decoded, "data": bytes(data).hex()})
        if decoded.get("truncated"):
            self.issues.add("error", "fig-truncated", f"a FIG {name} is cut short", frame)
        if kind == 1:
            self._label(decoded)
        elif kind == 2:
            self._segment(decoded)
        elif not repeated or name == "0/10":  # of the time, the first and the last are kept
            self._remember(name, decoded)

    def _remember(self, name: str, decoded: dict) -> None:
        table = self.entries.setdefault(name, {})
        flags = {key: decoded[key] for key in ("cn", "oe", "pd") if decoded.get(key)}
        for entry in decoded.get("entries", [{"raw": decoded["raw"]}] if "raw" in decoded else []):
            entry = {**entry, **flags}
            if name == "0/0":  # the CIF count changes in every FIG; it is checked frame by frame
                entry = {key: value for key, value in entry.items() if not key.startswith("cif_")}
            key = json.dumps(entry, sort_keys=True)
            if name == "0/10" and table:  # the time goes on: the first and the last one are kept
                first = next(iter(table))
                table = self.entries[name] = {first: table[first]}
            if key not in table and len(table) < MAX_ENTRIES:
                table[key] = entry

    def _label(self, decoded: dict) -> None:
        if "label" not in decoded or len(self.labels) >= MAX_ENTRIES:
            return
        key = tuple(decoded.get(part) for part in ("fig", "oe", "eid", "sid", "scids", "xpad_application"))
        self.labels[key] = {name: value for name, value in decoded.items() if name != "flags"}

    def _segment(self, decoded: dict) -> None:
        if "segment" not in decoded or decoded.get("truncated") or len(self.segments) >= MAX_ENTRIES:
            return
        who = {name: decoded[name] for name in ("eid", "sid", "scids", "xpad_application") if name in decoded}
        key = (decoded["fig"], *who.values())
        held = self.segments.get(key)
        if held is None or held["toggle"] != decoded["toggle"]:
            held = self.segments[key] = {"fig": decoded["fig"], "who": who, "toggle": decoded["toggle"], "parts": {},
                                         "label": held["label"] if held else None}
        held["parts"][decoded["segment"]] = bytes.fromhex(decoded["bytes"])
        if decoded["segment"] == 0:
            held.update(segments=decoded["segments"], encoding=decoded["encoding"], flags=decoded.get("flags"))
        if "segments" in held and all(number in held["parts"] for number in range(held["segments"])):
            raw = b"".join(held["parts"][number] for number in range(held["segments"]))
            held["label"] = charset.decode(raw, 6 if held["encoding"] else 15)
            held["short_label"] = None if held["flags"] is None else charset.short(held["label"], held["flags"])

    # ----- report -----
    def _list(self, name: str) -> list[dict]:
        return list(self.entries.get(name, {}).values())

    def _label_of(self, fig: str, **who) -> dict | None:
        for label in self.labels.values():
            if label["fig"] == fig and not label["oe"] and all(label.get(key) == value for key, value in who.items()):
                return label
        return None

    def _extended(self, fig: str, **who) -> str | None:
        for held in self.segments.values():
            if held["fig"] == fig and all(held["who"].get(key) == value for key, value in who.items()):
                return held["label"]
        return None

    def _services(self, sub_channels: list[dict]) -> list[dict]:
        own = lambda name: [e for e in self._list(name) if not e.get("cn") and not e.get("oe")]
        by_id = {row["id"]: row for row in sub_channels}
        packets = {e["service_component"]: e for e in own("0/3")}
        scids = {(e["sid"], e.get("sub_channel"), e.get("service_component")): e["scids"] for e in own("0/8")}
        services: dict[int, dict] = {}
        for entry in own("0/2"):
            service = services.setdefault(entry["sid"], {"sid": entry["sid"], "components": []})
            service.update(local=entry["local"], ca_id=entry["ca_id"])
            for part in entry["components"]:
                part = dict(part)
                packet = packets.get(part.get("service_component"))
                if packet:
                    part.update({key: packet[key] for key in ("sub_channel", "packet_address", "data_groups", "type",
                                                              "type_name")})
                key = (entry["sid"], None, part["service_component"]) if part["transport"] == 3 else (
                    entry["sid"], part["sub_channel"], None)
                if key in scids:
                    part["scids"] = scids[key]
                if part.get("sub_channel") in by_id:
                    part["bitrate_kbps"] = by_id[part["sub_channel"]].get("bitrate_kbps")
                if part not in service["components"]:
                    service["components"].append(part)
        for sid, service in services.items():
            label = self._label_of("1/1", sid=sid) or self._label_of("1/5", sid=sid)
            if label:
                service.update(label=label["label"], short_label=label["short_label"])
            extended = self._extended("2/1", sid=sid) or self._extended("2/5", sid=sid)
            if extended:
                service["extended_label"] = extended
            for part in service["components"]:
                if "scids" in part:
                    label = self._label_of("1/4", sid=sid, scids=part["scids"])
                    if label:
                        part["label"] = label["label"]
                    applications = [a for e in own("0/13") if e["sid"] == sid and e["scids"] == part["scids"]
                                    for a in e["applications"]]
                    if applications:
                        part["applications"] = [_with_xpad(a, part["transport"]) for a in applications]
            for e in own("0/17"):
                if e["sid"] == sid:
                    service.update(programme_type=e["programme_type"], programme_type_name=e["programme_type_name"],
                                   programme_type_dynamic=e["dynamic"])
            for e in own("0/18"):
                if e["sid"] == sid:
                    service.update(announcements=e["types"], clusters=e["clusters"])
        return [services[sid] for sid in sorted(services)]

    def _checks(self) -> None:
        add = self.issues.add
        rate = self.rates.get("0/0")
        if rate and self.previous is not None and self.previous.mode_id == 1 and rate["max_gap"] > FIG00_PERIOD:
            add("warning", "fig-rate", "FIG 0/0 is not sent in every transmission frame (each 96 ms)")
        for name, rate in sorted(self.rates.items()):
            if name.startswith("1/") and rate["max_gap"] > 2 * SECOND_FRAMES:
                add("info", "label-rate", f"more than two seconds between two FIG {name}")
        described = {e["sub_channel"] for e in self._list("0/1")}
        for packet in self._list("0/3"):
            if described and packet["sub_channel"] not in described:
                add("warning", "packet-without-sub-channel",
                    f"packet component {packet['service_component']} uses an unknown sub-channel")
        known = {e["sid"] for e in self._list("0/2")}
        for name in ("0/8", "0/13", "0/17", "0/18"):
            for entry in self._list(name):
                if known and not entry.get("oe") and entry["sid"] not in known:
                    add("warning", "unknown-service", f"FIG {name} names service {entry['sid']:04X}, not in FIG 0/2")
        for name, entries in sorted(self.entries.items()):
            if any("raw" in entry for entry in entries.values()):
                add("info", "fig-not-decoded", f"FIG {name} is present and not decoded here")

    def inspection(self, kind: str, extra: dict | None = None) -> dict:
        if self.frames:
            self._checks()
        report = self.report(kind, extra)
        services = self._services(report["sub_channels"])
        ensemble = report["ensemble"]
        extended = self._extended("2/0")
        if extended:
            ensemble["extended_label"] = extended
        for row in report["sub_channels"]:
            info = row.get("fig", {})
            if info.get("form") == "short" and not info["table_switch"]:
                bitrate, level, size = UEP_TABLE[info["table_index"]]
                row["protection"] = f"UEP level {level}, {size} CU"
            elif info.get("form") == "long":
                row["protection"] = f"EEP {info['level']}-{'AB'[info['option']] if info['option'] < 2 else '?'}, {info['size']} CU"
        report["services"] = services or report["services"]
        report["fic"] = {"fibs": self.fibs, "bad_fibs": self.bad_fibs}
        report["fig_rates"] = {
            name: {"count": rate["count"], "per_second": round(rate["count"] / (self.frames * 0.024), 3),
                   "frames_per_fig": round(self.frames / rate["count"], 3), "max_gap_frames": rate["max_gap"]}
            for name, rate in sorted(self.rates.items(), key=lambda item: _order(item[0]))}
        report["labels"] = list(self.labels.values()) + [
            {"fig": held["fig"], **held["who"], "label": held["label"], "short_label": held.get("short_label")}
            for held in self.segments.values() if held["label"] is not None]
        report["signalling"] = {name: list(self.entries[name].values()) for name in sorted(self.entries, key=_order)}
        if self.mnsc_frames:
            report["mnsc_frames"] = self.mnsc_frames
        for point in (report["time"].get("first"), report["time"].get("last")):
            if point and "seconds_since_2000" in point:
                point["utc"] = utc_of(point["seconds_since_2000"], point["tai_utc"] - 32, point["tsta"])
        if self.listing:
            report["figs"] = self.listed
        return report


def _with_xpad(application: dict, transport: int) -> dict:
    """In the X-PAD of an audio component the first two bytes of the data say how the application is carried."""
    data = bytes.fromhex(application["data"])
    if transport != 0 or len(data) < 2:
        return application
    return {**application, "xpad_application_type": data[0] & 0x1F, "data_groups": not data[1] & 0x80,
            "data_service_type": data[1] & 0x3F}


def _order(name: str) -> tuple:
    return tuple(int(part) for part in name.split("/"))


def utc_of(seconds: int, utco: int, tsta: int) -> str:
    """UTC of an EDI time stamp: seconds since 2000 minus the offset, plus the fraction of the TIST."""
    moment = datetime.datetime(2000, 1, 1) + datetime.timedelta(seconds=seconds - utco,
                                                                 microseconds=tsta * 1_000_000 // TICKS_PER_SECOND)
    return moment.isoformat(timespec="milliseconds") + "Z"


class EdiInspector(edi.Analyzer):
    """The EDI analyzer feeding an `Inspector`; it also counts the TAG items."""

    def __init__(self, checker: Inspector, extract: int | None = None, out=None) -> None:
        super().__init__(extract, out, checker)
        self.tags: dict[str, int] = {}

    def _af(self, packet: bytes) -> None:
        try:
            for name, _ in edi.read_tags(edi.read_af(packet)[1]):
                shown = printable(name.decode("latin-1")) if name[:3] != b"est" else f"est{name[3]}"
                if shown in self.tags or len(self.tags) < MAX_ENTRIES:
                    self.tags[shown] = self.tags.get(shown, 0) + 1
        except edi.PacketError:
            pass  # reported by the analyzer itself
        super()._af(packet)


class Unframed:
    """Gives the frames of a "streamed" or "framed" ETI file as blocks of 6144 bytes."""

    def __init__(self, source, framed: bool) -> None:
        self.source = source
        if framed:
            source.read(4)  # number of frames

    def read(self, size: int) -> bytes:
        head = self.source.read(2)
        if len(head) < 2:
            return head
        length = int.from_bytes(head, "little")
        frame = self.source.read(length)
        if len(frame) < length or length > size:
            return frame[:size - 1]
        return frame.ljust(size, b"\x55")


def _synchronised(data: bytes, at: int) -> bool:
    return int.from_bytes(data[at + 1:at + 4], "big") in eti.FSYNC


def detect(data: bytes) -> str:
    """edi, eti, eti-streamed or eti-framed, from the first bytes of a stream."""
    if data[:2] in (b"AF", b"PF"):
        return "edi"
    if _synchronised(data, 0):
        return "eti"
    if _synchronised(data, 2):
        return "eti-streamed"
    if _synchronised(data, 6):
        return "eti-framed"
    return "eti"  # a damaged start: the frame errors will say so


def inspect_fic(data: bytes, inspector: Inspector) -> dict:
    """FIBs one after another, three per frame as in transmission mode I."""
    for number, at in enumerate(range(0, len(data) - len(data) % (3 * FIB_BYTES), 3 * FIB_BYTES)):
        inspector.frames += 1
        frame = Frame(count=number % 250, count_modulus=250, frame_phase=number % 8, mode_id=1, stat=0xFF,
                      fic=data[at:at + 3 * FIB_BYTES])
        # Only the FIC is there: the checks of sub-channel data do not apply.
        inspector._fic(frame, number)
    report = inspector.inspection("fic")
    keep = [issue for issue in report["issues"] if issue["code"] not in
            ("sub-channel-without-data", "cif-count-mismatch")]
    errors = sum(issue["severity"] == "error" for issue in keep)
    report.update(issues=keep, errors=errors, warnings=sum(issue["severity"] == "warning" for issue in keep),
                  result="FAIL" if errors else "PASS")
    return report


def inspect(data_source, inspector: Inspector, extract: int | None = None, out=None, limit: int | None = None,
            fic_only: bool = False) -> dict:
    """Report of a binary stream of any of the kinds of `detect`."""
    if fic_only:
        return inspect_fic(data_source.read(), inspector)
    source = data_source if data_source.seekable() else io.BytesIO(data_source.read())
    start = source.tell()
    kind = detect(source.read(16))
    source.seek(start)
    if kind == "edi":
        analyzer = EdiInspector(inspector, extract, out)
        for piece in edi.split_file(source):
            analyzer.feed(piece)
            if limit is not None and inspector.frames >= limit:
                break
        return _edi_report(analyzer)
    frames = source if kind == "eti" else Unframed(source, kind == "eti-framed")
    eti.run(frames, inspector, extract, out, limit, inspector.ignore_errors)
    return inspector.inspection("eti", {"transport": {
        "container": {"eti": "raw", "eti-streamed": "streamed", "eti-framed": "framed"}[kind],
        "frames_in_file": inspector.read_count, "frames_rejected": inspector.read_count - inspector.frames}})


def _edi_report(analyzer: EdiInspector) -> dict:
    for pseq in list(analyzer.pending):
        analyzer._close(pseq)
    return analyzer.checker.inspection("edi", {"transport": dict(analyzer.counts),
                                              "tags": dict(sorted(analyzer.tags.items()))})


def connect(analyzer: EdiInspector, address: str, limit: int, timeout: float) -> None:
    """Reads EDI from a TCP server until it closes, `limit` bytes have arrived or nothing comes for `timeout` seconds."""
    import socket  # only here: files do not pay for it

    host, _, port = address.rpartition(":")
    data = bytearray()
    with socket.create_connection((host or "127.0.0.1", int(port)), timeout=timeout) as sock:
        try:
            while len(data) < limit:
                block = sock.recv(65536)
                if not block:
                    break
                data += block
        except TimeoutError:
            pass
    pieces = list(edi.split(bytes(data)))
    if pieces and len(data) >= limit:
        pieces.pop()  # the last one may be cut
    for piece in pieces:
        analyzer.feed(piece)


def details(report: dict) -> str:
    """The text report: that of the analyzers, then what only the inspector reads."""
    head = text_report({**report, "services": [{**s, "components": [
        {**p, "sub_channel": p.get("sub_channel", p.get("service_component"))} for p in s.get("components", [])]}
        for s in report["services"]]}).split("\n")
    tail = head[-2:]
    lines = head[:-2] + ["", "service details:"]
    for service in report["services"]:
        lines.append(f"  {service['sid']:04X}  {printable(service.get('label', '(no label)'))}"
                     + (f" [{printable(service['short_label'])}]" if service.get("short_label") else "")
                     + (f" / {printable(service['extended_label'])}" if service.get("extended_label") else ""))
        for key in ("programme_type_name", "announcements", "clusters"):
            if key in service:
                lines.append(f"        {key.replace('_', ' ')}: {service[key]}")
        for part in service.get("components", []):
            where = f"sub-channel {part.get('sub_channel', '?')}"
            if "service_component" in part:
                where += f", packet component {part['service_component']}, address {part.get('packet_address', '?')}"
            names = ", ".join(a["name"] for a in part.get("applications", []))
            lines.append(f"        {'primary' if part.get('primary') else 'secondary'}: {part.get('type_name', '?')}, "
                         f"{where}" + (f", {names}" if names else ""))
    lines.append("protection:")
    for row in report["sub_channels"]:
        lines.append(f"  {row['id']:2}  {row.get('protection', 'not described')}")
    lines.append("FIG repetition:    count   per second   frames per FIG   longest gap")
    for name, rate in report["fig_rates"].items():
        lines.append(f"  {name:6} {rate['count']:14} {rate['per_second']:12} {rate['frames_per_fig']:16} "
                     f"{rate['max_gap_frames']:13}")
    lines.append("other signalling:")
    for name, entries in report["signalling"].items():
        if name not in ("0/0", "0/1", "0/2"):
            for entry in entries:
                lines.append(f"  FIG {name}: {printable(json.dumps(entry, ensure_ascii=False))}")
    for point in ("first", "last"):
        if "utc" in report["time"].get(point, {}):
            lines.append(f"{point} time stamp: {report['time'][point]['utc']}")
    if "tags" in report:
        lines.append("TAG items: " + ", ".join(f"{name} x{count}" for name, count in report["tags"].items()))
    lines.append(f"FIBs: {report['fic']['fibs']}, with a wrong CRC: {report['fic']['bad_fibs']}")
    return "\n".join(lines + [""] + tail)


def listing(report: dict, carousel: bool) -> str:
    listed = report.get("figs", [])
    if not carousel:
        return "\n".join(printable(f"frame {item['frame']} FIB {item['fib']} FIG {item['fig']} "
                                   + json.dumps({k: v for k, v in item.items() if k not in ("frame", "fib", "fig")},
                                                ensure_ascii=False)) for item in listed)
    frames: dict[int, dict[int, list[str]]] = {}
    for item in listed:
        frames.setdefault(item["frame"], {}).setdefault(item["fib"], []).append(item["fig"])
    return "\n".join(f"frame {number}: " + "  ".join(f"FIB{fib}[{' '.join(names)}]" for fib, names in fibs.items())
                     for number, fibs in frames.items())


class _Plain:
    """The options of the command with only a file: argparse and what it loads are then left out."""

    listen = connect = fig = frames = extract = None
    json = strict = figs = carousel = ignore_errors = fic = False
    datagrams, bytes, timeout = 500, 1_000_000, 5.0

    def __init__(self, stream: str) -> None:
        self.stream = stream


def _options(arguments: list[str]):
    if len(arguments) == 1 and arguments[0] and not arguments[0].startswith("-"):
        return _Plain(arguments[0])
    import argparse

    parser = argparse.ArgumentParser(prog="python -m synwave_tools.inspector",
                                     description="Inspect a DAB ETI(NI) or EDI stream.")
    parser.add_argument("stream", nargs="?", help="file of the stream, or - for standard input")
    parser.add_argument("--listen", metavar="ADDRESS:PORT", help="take EDI over UDP instead of a file; without ADDRESS, 127.0.0.1 (0.0.0.0: every interface)")
    parser.add_argument("--connect", metavar="ADDRESS:PORT", help="take EDI from a TCP server instead of a file")
    parser.add_argument("--datagrams", type=int, default=500, help="datagrams to take with --listen")
    parser.add_argument("--bytes", type=int, default=1_000_000, help="bytes to take with --connect")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds of silence that end --listen or --connect")
    parser.add_argument("--json", action="store_true", help="machine readable report")
    parser.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    parser.add_argument("--figs", action="store_true", help="also every FIG, decoded, in the order it came")
    parser.add_argument("--carousel", action="store_true", help="also which FIGs each FIB of each frame carried")
    parser.add_argument("--fig", action="append", metavar="TYPE/EXTENSION", help="list only these FIGs (implies --figs)")
    parser.add_argument("--frames", type=int, help="stop after this many frames")
    parser.add_argument("--ignore-errors", action="store_true",
                        help="read frames with a wrong synchronisation word or header CRC and FIBs with a wrong CRC")
    parser.add_argument("--fic", action="store_true", help="the file holds FIBs of 32 bytes only")
    parser.add_argument("--extract", nargs=2, metavar=("SUBCHANNEL", "FILE"), help="write the bytes of one sub-channel")
    options = parser.parse_args(arguments)
    if [options.stream, options.listen, options.connect].count(None) != 2:
        parser.error("give a file, --listen or --connect")
    return options


def main(arguments: list[str] | None = None) -> int:
    options = _options(sys.argv[1:] if arguments is None else list(arguments))
    try:
        ident = int(options.extract[0]) if options.extract else None
        inspector = Inspector(listing=options.figs or options.carousel or bool(options.fig),
                              only=set(options.fig or ()), ignore_errors=options.ignore_errors)
        with open(options.extract[1], "wb") if options.extract else nullcontext() as out:
            if options.stream is None:
                analyzer = EdiInspector(inspector, ident, out)
                if options.listen:
                    edi.listen(analyzer, options.listen, options.datagrams, options.timeout)
                else:
                    connect(analyzer, options.connect, options.bytes, options.timeout)
                report = _edi_report(analyzer)
            else:
                with nullcontext(sys.stdin.buffer) if options.stream == "-" else open(options.stream, "rb") as source:
                    report = inspect(source, inspector, ident, out, options.frames, options.fic)
    except (OSError, ValueError) as error:
        print(f"INSPECT=ERROR {error}")
        return 2
    if options.json:
        print(json.dumps(report, indent=2))
    else:
        if inspector.listing:
            print(listing(report, options.carousel))
        print(details(report))
    return 1 if report["errors"] or (options.strict and report["warnings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
