# =============================================================================
# SYNWAVE - src/synwave_tools/mpegts.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""ETI and EDI carried in an MPEG transport stream (ISO/IEC 13818-1), as satellite and terrestrial distribution feeds do:

- ETI(NA, G.704) bytes in the packets of one PID, after `offset` stuffing bytes of each payload;
- EDI in UDP datagrams in MPE sections (ETSI EN 301 192 clause 7) of one PID.

`Demux` takes a transport stream and finds which of the two it carries; `NaWriter` and `MpeWriter` make them."""
from __future__ import annotations

import ipaddress

from synwave_tools import na

PACKET = 188
SYNC = 0x47
PAYLOAD = PACKET - 4
NA_PID = 1062
MPE_PID = 1000
OFFSET = 12
MPE_TABLE = 0x3E
MAX_DATAGRAM = 4096 - 16 - 28  # what one section can hold after the IPv4 and UDP headers
PROBE = 6 * na.MULTIFRAME      # bytes of a PID looked at before it is given up


def _crc32_table() -> tuple[int, ...]:
    out = []
    for byte in range(256):
        value = byte << 24
        for _ in range(8):
            value = (value << 1) ^ 0x04C11DB7 if value & 0x80000000 else value << 1
        out.append(value & 0xFFFFFFFF)
    return tuple(out)


_CRC32 = _crc32_table()


def crc32(data: bytes) -> int:
    """The CRC of MPEG sections."""
    value = 0xFFFFFFFF
    for byte in data:
        value = ((value << 8) & 0xFFFFFFFF) ^ _CRC32[(value >> 24) ^ byte]
    return value


def checksum(data: bytes) -> int:
    """The checksum of IPv4 and UDP."""
    if len(data) % 2:
        data += b"\x00"
    total = sum(int.from_bytes(data[at:at + 2], "big") for at in range(0, len(data), 2))
    while total >> 16:
        total = (total & 0xFFFF) + (total >> 16)
    return ~total & 0xFFFF


def udp_packet(payload: bytes, address: str, port: int, identification: int = 0, source: str = "10.0.0.1") -> bytes:
    """An IPv4 packet with one UDP datagram."""
    src, dst = ipaddress.IPv4Address(source).packed, ipaddress.IPv4Address(address).packed
    length = 8 + len(payload)
    udp = port.to_bytes(2, "big") * 2 + length.to_bytes(2, "big")
    check = checksum(src + dst + b"\x00\x11" + length.to_bytes(2, "big") + udp + b"\x00\x00" + payload)
    udp += (check or 0xFFFF).to_bytes(2, "big")
    head = b"\x45\x00" + (20 + length).to_bytes(2, "big") + (identification % 65536).to_bytes(2, "big") + b"\x40\x00\x40\x11"
    head += checksum(head + b"\x00\x00" + src + dst).to_bytes(2, "big") + src + dst
    return head + udp + payload


def read_udp(packet: bytes) -> tuple[str, int, bytes] | None:
    """(destination address, destination port, payload) of an IPv4 packet with a whole UDP datagram, else None."""
    if len(packet) < 28 or packet[0] >> 4 != 4 or packet[9] != 17:
        return None
    head, total = (packet[0] & 0x0F) * 4, int.from_bytes(packet[2:4], "big")
    if head < 20 or total > len(packet) or total < head + 8 or int.from_bytes(packet[6:8], "big") & 0x3FFF:
        return None  # fragmented IP datagrams are not put together
    length = int.from_bytes(packet[head + 4:head + 6], "big")
    if not 8 <= length <= total - head:
        return None
    return (str(ipaddress.IPv4Address(packet[16:20])), int.from_bytes(packet[head + 2:head + 4], "big"),
            bytes(packet[head + 8:head + length]))


def mpe_section(datagram: bytes, mac: bytes) -> bytes:
    """A DSM-CC datagram section around one IP packet."""
    length = 9 + len(datagram) + 4
    if length > 4093:
        raise ValueError("a datagram of MPE holds at most 4080 bytes")
    head = bytes([MPE_TABLE, 0xB0 | length >> 8, length & 0xFF, mac[5], mac[4], 0xC1, 0, 0, mac[3], mac[2], mac[1], mac[0]])
    return head + datagram + crc32(head + datagram).to_bytes(4, "big")


def packet_header(pid: int, start: bool, counter: int) -> bytes:
    return bytes([SYNC, (0x40 if start else 0) | pid >> 8, pid & 0xFF, 0x10 | counter % 16])


class MpeWriter:
    """Puts UDP datagrams into the transport packets of one PID, one section starting in each new packet."""

    def __init__(self, sink, pid: int = MPE_PID, address: str = "239.0.0.1", port: int = 12000) -> None:
        if not 0x20 <= pid <= 0x1FFE:
            raise ValueError("a PID from 32 to 8190")
        self.sink, self.pid, self.address, self.port = sink, pid, address, port
        octets = ipaddress.IPv4Address(address).packed
        self.mac = bytes([1, 0, 0x5E, octets[1] & 0x7F, octets[2], octets[3]])  # the multicast MAC of the address
        self.counter = self.sent = 0

    def write(self, payload: bytes) -> None:
        if len(payload) > MAX_DATAGRAM:
            raise ValueError("a datagram too large for MPE: use a smaller --fragment")
        data = b"\x00" + mpe_section(udp_packet(payload, self.address, self.port, self.sent), self.mac)  # pointer field
        out = bytearray()
        for at in range(0, len(data), PAYLOAD):
            part = data[at:at + PAYLOAD]
            out += packet_header(self.pid, at == 0, self.counter) + part.ljust(PAYLOAD, b"\xff")
            self.counter += 1
        self.sent += 1
        self.sink.write(bytes(out))


class NaWriter:
    """Puts the bytes of ETI(NA) into the transport packets of one PID."""

    def __init__(self, sink, pid: int = NA_PID, offset: int = OFFSET) -> None:
        if not 0x20 <= pid <= 0x1FFE:
            raise ValueError("a PID from 32 to 8190")
        if not 0 <= offset < PAYLOAD - 8:
            raise ValueError("an offset from 0 to 175 bytes")
        self.sink, self.pid, self.offset = sink, pid, offset
        self.counter = 0
        self.kept = bytearray()

    def _packets(self, last: bool = False) -> None:
        size = PAYLOAD - self.offset
        out = bytearray()
        while len(self.kept) >= size or (last and self.kept):
            part = bytes(self.kept[:size]).ljust(size, b"\xff")
            del self.kept[:size]
            out += packet_header(self.pid, False, self.counter) + b"\xff" * self.offset + part
            self.counter += 1
        if out:
            self.sink.write(bytes(out))

    def write(self, data: bytes) -> None:
        self.kept += data
        self._packets()

    def finish(self) -> None:
        self._packets(last=True)


class _Pid:
    def __init__(self) -> None:
        self.counter: int | None = None
        self.section: bytearray | None = None
        self.raw = bytearray()     # payloads kept until it is known what they are
        self.kind: str | None = None  # "mpe", "na" or "other"
        self.decoder: na.Decoder | None = None
        self.offset = 0


class Demux:
    """Takes a transport stream in any pieces. `feed` gives ("edi", AF packet or PFT fragment) and
    ("eti", (ETI(NI) frame, information)). Only one PID, the first that carries one of them, or `pid`."""

    def __init__(self, pid: int | None = None, address: str | None = None, offset: int | None = None) -> None:
        self.wanted, self.offset = pid, offset
        self.address: str | None = None
        self.port: int | None = None
        if address:
            host, _, port = address.rpartition(":")
            self.address, self.port = host or None, int(port)
        self.buffer = bytearray()
        self.pids: dict[int, _Pid] = {}
        self.chosen: int | None = None
        self.target: tuple[str, int] | None = None
        self.counts = {"ts_packets": 0, "ts_sync_lost": 0, "ts_discontinuities": 0, "mpe_sections": 0,
                       "mpe_crc_errors": 0, "udp_datagrams": 0, "na_corrected_bytes": 0, "na_uncorrected_words": 0}

    def feed(self, data: bytes):
        self.buffer += data
        at = 0
        while at + PACKET <= len(self.buffer):
            if self.buffer[at] != SYNC or (at + 2 * PACKET <= len(self.buffer) and self.buffer[at + PACKET] != SYNC):
                self.counts["ts_sync_lost"] += 1
                found = self.buffer.find(bytes([SYNC]), at + 1)
                at = found if found >= 0 else len(self.buffer)
                continue
            yield from self._packet(bytes(self.buffer[at:at + PACKET]))
            at += PACKET
        del self.buffer[:at]

    def finish(self):
        for number, state in self.pids.items():
            if state.decoder is not None and (self.chosen in (None, number)):
                yield from self._frames(state.decoder.finish())
            elif state.kind is None and self.chosen is None and state.raw:
                if self._try_na(state):
                    self.chosen = number
                    yield from self._frames(state.decoder.finish())

    def _packet(self, packet: bytes):
        self.counts["ts_packets"] += 1
        pid = (packet[1] & 0x1F) << 8 | packet[2]
        control = packet[3] >> 4 & 0x03
        if pid == 0x1FFF or not control & 1 or packet[1] & 0x80:
            return
        if self.wanted is not None and pid != self.wanted or self.chosen is not None and pid != self.chosen:
            return
        state = self.pids.setdefault(pid, _Pid())
        counter = packet[3] & 0x0F
        if state.counter is not None:
            if counter == state.counter:
                return  # a repeated packet
            if counter != (state.counter + 1) % 16:
                self.counts["ts_discontinuities"] += 1
                state.section = None
        state.counter = counter
        start = 4 + (1 + packet[4] if control & 2 else 0)
        payload = packet[start:]
        if not payload:
            return
        unit = bool(packet[1] & 0x40)
        if state.kind is None and unit and payload[0] < len(payload) - 1 and payload[1 + payload[0]] == MPE_TABLE:
            state.kind, state.raw = "mpe", bytearray()
        if state.kind == "mpe":
            yield from self._section(pid, state, payload, unit)
        elif state.kind == "na":
            yield from self._frames(state.decoder.feed(payload[state.offset:]))
        elif state.kind is None:
            state.raw += payload
            if len(state.raw) >= PROBE:
                held = bytes(state.raw)
                if self._try_na(state):
                    self.chosen = pid
                    yield from self._frames(state.decoder.feed(b""))
                elif len(held) >= 2 * PROBE:
                    state.kind, state.raw = "other", bytearray()

    def _try_na(self, state: _Pid) -> bool:
        data = bytes(state.raw)
        for offset in ([self.offset] if self.offset is not None else [OFFSET, 0]):
            # payloads are whole (without adaptation fields) in a stream of this kind
            body = b"".join(data[at + offset:at + PAYLOAD] for at in range(0, len(data), PAYLOAD))
            decoder = na.Decoder()
            decoder.raw += body
            if len(body) < na.SEARCH:
                decoder.raw += bytes(na.SEARCH - len(body))
            if decoder._lock():
                state.kind, state.decoder, state.offset, state.raw = "na", decoder, offset, bytearray()
                return True
        return False

    def _frames(self, frames):
        for ni, information in frames:
            self.counts["na_corrected_bytes"] += information["corrected"]
            self.counts["na_uncorrected_words"] += information["uncorrected"]
            yield "eti", (ni, information)

    def _section(self, pid: int, state: _Pid, payload: bytes, unit: bool):
        if unit:
            pointer = payload[0]
            if state.section is not None:
                state.section += payload[1:1 + pointer]
                yield from self._sections(pid, state)
            state.section = bytearray(payload[1 + pointer:])
        elif state.section is not None:
            state.section += payload
        yield from self._sections(pid, state)

    def _sections(self, pid: int, state: _Pid):
        while state.section is not None and len(state.section) >= 3:
            if state.section[0] == 0xFF:  # stuffing up to the end of the packet
                state.section = None
                return
            size = 3 + ((state.section[1] & 0x0F) << 8 | state.section[2])
            if len(state.section) < size:
                return
            section = bytes(state.section[:size])
            del state.section[:size]
            if section[0] != MPE_TABLE or size < 16:
                continue
            self.counts["mpe_sections"] += 1
            if section[1] & 0x80 and crc32(section):
                self.counts["mpe_crc_errors"] += 1
                continue
            datagram = read_udp(section[12:-4])
            if datagram is None:
                continue
            host, port, body = datagram
            if body[:2] not in (b"AF", b"PF") or (self.address and host != self.address) or (self.port and port != self.port):
                continue
            if self.target is None:
                self.target, self.chosen = (host, port), pid
            if (host, port) != self.target:
                continue
            self.counts["udp_datagrams"] += 1
            yield "edi", body
