# =============================================================================
# SYNWAVE - src/synwave_tools/edi.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Analyzer of EDI streams: AF packets and PFT fragments (ETSI TS 102 821) with DETI items (ETSI TS 102 693).

    python -m synwave_tools.edi stream.edi [--json] [--strict] [--extract SUBCHANNEL FILE]
    python -m synwave_tools.edi --listen 127.0.0.1:12000 --datagrams 500 [--timeout 5]

A file holds AF packets and PFT fragments one after another. With --listen the datagrams of a UDP sender are taken.
Exit code 0 without errors, 1 with errors (with --strict also with warnings), 2 when the input cannot be read.
"""
from __future__ import annotations

import re
import sys
from contextlib import nullcontext

from synwave_tools import reed_solomon
from synwave_tools.crc import crc16
from synwave_tools.eti import finish
from synwave_tools.frames import Checker, Frame, Stream

MAX_AF_PAYLOAD = 1 << 20
MAX_FRAGMENTS = 4096
WINDOW = 16  # PFT packets kept waiting for their missing fragments
MAX_CHUNKS = 512  # Reed-Solomon chunks of one PFT packet: an AF packet of about 100 KB, far more than DAB needs
# With more than one chunk the standard cuts into pieces of more than half of 207 bytes (TS 102 821 clause 7.3).
MIN_SHARED_K = reed_solomon.DATA // 2 + 1
_MARK = re.compile(rb"AF|PF")


class PacketError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def read_af(packet: bytes) -> tuple[int, bytes]:
    """(sequence number, TAG packet) of a whole AF packet."""
    if len(packet) < 12 or packet[:2] != b"AF":
        raise PacketError("af-sync", "not an AF packet")
    length = int.from_bytes(packet[2:6], "big")
    if len(packet) != 10 + length + 2:
        raise PacketError("af-length", "the length of an AF packet is wrong")
    if packet[8] & 0x80:
        if crc16(packet[:10 + length]) != int.from_bytes(packet[10 + length:], "big"):
            raise PacketError("af-crc", "the CRC of an AF packet is wrong")
    if (packet[8] >> 4) & 0x07 != 1 or packet[9:10] != b"T":
        raise PacketError("af-version", "unsupported AF version or payload type")
    return int.from_bytes(packet[6:8], "big"), packet[10:10 + length]


def read_tags(payload: bytes) -> list[tuple[bytes, bytes]]:
    items, at = [], 0
    while len(payload) - at >= 8:
        name, bits = payload[at:at + 4], int.from_bytes(payload[at + 4:at + 8], "big")
        size = (bits + 7) // 8
        if size > len(payload) - at - 8:
            raise PacketError("tag-length", "a TAG item runs past the end of its packet")
        items.append((name, payload[at + 8:at + 8 + size]))
        at += 8 + size
    if any(payload[at:]):
        raise PacketError("tag-length", "there are stray bytes after the last TAG item")
    return items


def read_frame(payload: bytes) -> Frame | None:
    """The logical frame of a TAG packet; None when it carries no DETI item."""
    items = read_tags(payload)
    pointer = [value for name, value in items if name == b"*ptr"]
    if len(pointer) != 1 or len(pointer[0]) != 8 or pointer[0][:4] != b"DETI":
        raise PacketError("protocol-tag", "the packet does not declare the DETI protocol")
    deti = [value for name, value in items if name == b"deti"]
    if not deti:
        return None
    value = deti[0]
    if len(deti) > 1 or len(value) < 6:
        raise PacketError("deti", "the DETI item is repeated or too short")
    flags = value[0] << 8 | value[1]
    stamped, has_fic, has_rfu = bool(flags & 0x8000), bool(flags & 0x4000), bool(flags & 0x2000)
    high, low, mode_id = (flags >> 8) & 0x1F, flags & 0xFF, value[3] >> 6
    fic_size = (128 if mode_id == 3 else 96) if has_fic else 0
    if high >= 20 or low >= 250 or len(value) != 6 + (8 if stamped else 0) + fic_size + (3 if has_rfu else 0):
        raise PacketError("deti", "the DETI item has a wrong count or length")
    frame = Frame(count=high * 250 + low, count_modulus=5000, frame_phase=(value[3] >> 3) & 0x07, mode_id=mode_id,
                  stat=value[2], fic=b"")
    frame.mnsc = value[4] << 8 | value[5]
    at = 6
    if stamped:
        frame.utco = value[at]
        frame.seconds = int.from_bytes(value[at + 1:at + 5], "big")
        frame.tsta = int.from_bytes(value[at + 5:at + 8], "big")
        at += 8
    frame.fic = bytes(value[at:at + fic_size])
    for name, item in items:
        if name[:3] == b"est":
            if not 1 <= name[3] <= 64 or len(item) < 4:
                raise PacketError("est", "a sub-channel item has a wrong number or length")
            frame.streams.append(Stream(item[0] >> 2, (item[0] & 0x03) << 8 | item[1], item[2] >> 2, bytes(item[3:])))
    return frame


def read_fragment(data: bytes) -> dict:
    """The fields of one PFT fragment."""
    if len(data) < 14 or data[:2] != b"PF":
        raise PacketError("pft-sync", "not a PFT fragment")
    flags = data[10] << 8 | data[11]
    fec, addressed, length = bool(flags & 0x8000), bool(flags & 0x4000), flags & 0x3FFF
    header = 14 + (2 if fec else 0) + (4 if addressed else 0)
    if len(data) != header + length or length == 0:
        raise PacketError("pft-length", "the length of a PFT fragment is wrong")
    if crc16(data[:header - 2]) != int.from_bytes(data[header - 2:header], "big"):
        raise PacketError("pft-header-crc", "the header CRC of a PFT fragment is wrong")
    out = {"pseq": data[2] << 8 | data[3], "index": int.from_bytes(data[4:7], "big"),
           "count": int.from_bytes(data[7:10], "big"), "fec": fec, "payload": bytes(data[header:]),
           "k": data[12] if fec else 0, "z": data[13] if fec else 0}
    if not 0 <= out["index"] < out["count"] <= MAX_FRAGMENTS or (fec and not 1 <= out["k"] <= reed_solomon.DATA):
        raise PacketError("pft-field", "a PFT fragment has an impossible field")
    return out


def assemble(packet: dict) -> tuple[bytes, bool] | None:
    """(AF packet, whether bytes were restored) from the fragments of one PFT sequence; None when it cannot be built."""
    parts, count = packet["parts"], packet["count"]
    if not packet["fec"]:
        if len(parts) != count:
            return None
        return b"".join(parts[i] for i in range(count)), False
    size = max(len(p) for p in parts.values())
    k = packet["k"]
    word = k + reed_solomon.PARITY
    chunks = count * size // word
    length = chunks * k - packet["z"]
    if not chunks or chunks > MAX_CHUNKS or (chunks > 1 and k < MIN_SHARED_K) or length < 12 or any(len(p) != size for p in parts.values()):
        return None
    out = bytearray()
    restored = False
    for number in range(chunks):
        chunk, lost = bytearray(word), []
        for i in range(word):
            at = number * word + i
            part = parts.get(at % count)
            if part is None:
                lost.append(i)
            else:
                chunk[i] = part[at // count]
        if not reed_solomon.repair(chunk, k, lost):
            return None
        restored = restored or bool(lost)
        out += chunk[:k]
    return bytes(out[:length]), restored


class Analyzer:
    """Takes packets and fragments in the order they arrive; `report()` at the end."""

    def __init__(self, extract: int | None = None, out=None, checker: Checker | None = None, on_frame=None) -> None:
        """The bytes of one sub-channel go to `out` when `extract` names it. `on_frame` gets every logical frame."""
        self.extract, self.out, self.on_frame = extract, out, on_frame
        self.on_packet = None  # set it to get the TAG packet of every logical frame, with the frame
        self.checker = checker or Checker()
        self.issues = self.checker.issues
        self.pending: dict[int, dict] = {}
        self.done: list[int] = []
        self.sequence: int | None = None
        self.counts = {"af_packets": 0, "pft_fragments": 0, "pft_packets": 0, "pft_rebuilt_with_fec": 0,
                       "pft_packets_lost": 0, "duplicated_fragments": 0, "af_packets_lost": 0, "af_packets_late": 0}

    def feed(self, data: bytes) -> None:
        try:
            if data[:2] == b"PF":
                self._fragment(read_fragment(data))
            else:
                self._af(data)
        except PacketError as error:
            self.issues.add("error", error.code, str(error), self.checker.frames)

    def _af(self, packet: bytes) -> None:
        sequence, payload = read_af(packet)
        self.counts["af_packets"] += 1
        if self.sequence is not None:
            step = (sequence - self.sequence) % 65536
            if step == 0:
                self.issues.add("warning", "af-duplicate", "an AF packet arrived twice", self.checker.frames)
                return
            if step >= 32768:
                self.counts["af_packets_late"] += 1
                self.issues.add("warning", "af-order", "an AF packet arrived out of order", self.checker.frames)
                return
            if step > 1:
                self.counts["af_packets_lost"] += step - 1
                self.issues.add("error", "af-loss", "AF packets are missing", self.checker.frames, step - 1)
                self.checker.gap()
        self.sequence = sequence
        frame = read_frame(payload)
        if frame is not None and self.on_packet is not None:
            self.on_packet(payload, frame)
        if frame is not None:
            self.checker.feed(frame)
            if self.on_frame is not None:
                self.on_frame(frame)
            if self.out is not None:
                for stream in frame.streams:
                    if stream.scid == self.extract:
                        self.out.write(stream.data)

    def _fragment(self, fragment: dict) -> None:
        self.counts["pft_fragments"] += 1
        pseq = fragment["pseq"]
        if pseq in self.done:
            return  # more fragments than were needed
        packet = self.pending.get(pseq)
        if packet is None:
            while len(self.pending) >= WINDOW:
                self._close(next(iter(self.pending)))
            packet = self.pending[pseq] = {key: fragment[key] for key in ("count", "fec", "k", "z")}
            packet["parts"] = {}
        if any(packet[key] != fragment[key] for key in ("count", "fec", "k", "z")):
            self.issues.add("error", "pft-inconsistent", "fragments of one packet disagree", self.checker.frames)
            return
        if fragment["index"] in packet["parts"]:
            self.counts["duplicated_fragments"] += 1
            return
        packet["parts"][fragment["index"]] = fragment["payload"]
        if len(packet["parts"]) == packet["count"]:
            # Complete: deliver it and every older one that can still be built, in order.
            for older in list(self.pending):
                self._close(older)
                if older == pseq:
                    break

    def _close(self, pseq: int) -> None:
        packet = self.pending.pop(pseq)
        self.done = (self.done + [pseq])[-4 * WINDOW:]
        built = assemble(packet)
        if built is None:
            self.counts["pft_packets_lost"] += 1
            self.issues.add("error", "pft-unrecoverable", "a PFT packet cannot be put together", self.checker.frames)
            return
        af, restored = built
        self.counts["pft_packets"] += 1
        if restored:
            self.counts["pft_rebuilt_with_fec"] += 1
            self.issues.add("warning", "pft-repaired", "fragments were lost and restored by the FEC", self.checker.frames)
        try:
            self._af(af)
        except PacketError as error:
            self.issues.add("error", error.code, str(error), self.checker.frames)

    def report(self) -> dict:
        for pseq in list(self.pending):
            self._close(pseq)
        return self.checker.report("edi", {"transport": dict(self.counts)})


def split(data: bytes):
    """The AF packets and PFT fragments of a file, one after another. A damaged piece is skipped up to the next mark."""
    at = 0
    while at < len(data):
        size = 0
        if data[at:at + 2] == b"AF" and len(data) - at >= 6:
            length = int.from_bytes(data[at + 2:at + 6], "big")
            size = 12 + length if length <= MAX_AF_PAYLOAD else 0
        elif data[at:at + 2] == b"PF" and len(data) - at >= 14:
            flags = data[at + 10] << 8 | data[at + 11]
            size = 14 + (2 if flags & 0x8000 else 0) + (4 if flags & 0x4000 else 0) + (flags & 0x3FFF)
        if size and at + size <= len(data):
            yield data[at:at + size]
            at += size
            continue
        mark = _MARK.search(data, at + 1)  # one pass: looking for each mark on its own reads the rest again every time
        end = mark.start() if mark else len(data)
        yield data[at:end]  # not a whole piece: the analyzer reports it
        at = end


def split_file(source, block: int = 1 << 16):
    """The pieces of `split` from an open binary file, read a block at a time: the file is never held whole."""
    data = bytearray()
    searched = 0  # bytes of a damaged piece already searched for the next mark
    while True:
        more = source.read(block)
        if not more:
            yield from split(bytes(data))
            return
        data += more
        at = 0
        while len(data) - at >= 14:  # enough for the header of either kind
            size = 0
            if data[at:at + 2] == b"AF":
                length = int.from_bytes(data[at + 2:at + 6], "big")
                size = 12 + length if length <= MAX_AF_PAYLOAD else 0
            elif data[at:at + 2] == b"PF":
                flags = data[at + 10] << 8 | data[at + 11]
                size = 14 + (2 if flags & 0x8000 else 0) + (4 if flags & 0x4000 else 0) + (flags & 0x3FFF)
            if size:
                if at + size > len(data):
                    break  # the rest of it is still to be read
                end = at + size
            else:
                mark = _MARK.search(data, max(at + 1, searched - 1))
                if mark is None:
                    searched = len(data)
                    break
                end = mark.start()
            yield bytes(data[at:end])
            at = end
            searched = 0
        del data[:at]
        searched = max(searched - at, 0)


def listen(analyzer: Analyzer, address: str, datagrams: int, timeout: float, ready=None) -> int:
    import socket  # only here: files do not pay for it

    host, _, port = address.rpartition(":")
    received = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
        sock.bind((host or "127.0.0.1", int(port)))
        sock.settimeout(timeout)
        if ready is not None:
            ready(sock.getsockname()[1])
        taken = []
        try:
            while received < datagrams:
                taken.append(sock.recv(65536))
                received += 1
        except TimeoutError:
            pass
    for datagram in taken:  # read afterwards, so that nothing is lost while checking
        analyzer.feed(datagram)
    return received


def main(arguments: list[str] | None = None) -> int:
    import argparse  # only here: the inspector uses this module and does not always need it

    parser = argparse.ArgumentParser(prog="python -m synwave_tools.edi", description="Analyse an EDI stream.")
    parser.add_argument("stream", nargs="?", help="file of AF packets and PFT fragments")
    parser.add_argument("--listen", metavar="ADDRESS:PORT", help="take UDP datagrams instead of a file; without ADDRESS, 127.0.0.1 (0.0.0.0: every interface)")
    parser.add_argument("--datagrams", type=int, default=500, help="datagrams to take with --listen")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds of silence that end --listen")
    parser.add_argument("--json", action="store_true", help="machine readable report")
    parser.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    parser.add_argument("--extract", nargs=2, metavar=("SUBCHANNEL", "FILE"), help="write the bytes of one sub-channel")
    options = parser.parse_args(arguments)
    if (options.stream is None) == (options.listen is None):
        parser.error("give a file or --listen")
    try:
        ident = int(options.extract[0]) if options.extract else None
        with open(options.extract[1], "wb") if options.extract else nullcontext() as out:
            analyzer = Analyzer(ident, out)
            if options.listen:
                listen(analyzer, options.listen, options.datagrams, options.timeout)
            else:
                with open(options.stream, "rb") as source:
                    for piece in split_file(source):
                        analyzer.feed(piece)
            report = analyzer.report()  # closes the PFT packets still waiting, which may write more
    except (OSError, ValueError) as error:
        print(f"EDI=ERROR {error}")
        return 2
    return finish(report, options.json, options.strict)


if __name__ == "__main__":
    sys.exit(main())
