# =============================================================================
# SYNWAVE - src/synwave_tools/multicast.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Sends the sound of the services of a multiplex, one RTP multicast group for each service.

Two forms: `coded`, the audio as received and not decoded (DAB layer II as RTP payload type 14 of RFC 2250, DAB+ as
MP4A-LATM of RFC 3016 with the configuration in the stream), and `pcm`, decoded to L16 (RFC 3551). Only multicast
addresses are accepted and the packets stay in the local network (TTL 1) unless another number is written. Each group
can be described by an SDP file and announced with SAP (RFC 2974). Everything is off unless switched on."""
from __future__ import annotations

import heapq
import hashlib
import ipaddress
import json
import os
import random
import socket
import sys
import threading
import time
from array import array
from pathlib import Path

FORMATS = ("coded", "pcm")
MAX_PAYLOAD = 1400          # bytes of RTP payload in one datagram
PCM_MILLISECONDS = 5
PT_MPA, PT_LATM, PT_L16 = 14, 96, 97
MPA_CLOCK = 90000
SAP_GROUP, SAP_PORT = "224.2.127.254", 9875
SAP_SECONDS = 5.0
DSCP_AF41 = 34 << 2
QUEUE_LIMIT = 5000          # packets waiting for their time; more than that are dropped
LEAD_SECONDS = 0.15         # how long after its arrival the first packet of a service leaves

DEFAULTS = {"multicast": False, "format": "coded", "group": "239.69.10.1", "port": 5004, "ttl": 1, "interface": "",
            "announce": False, "read_labels": False}


# Settings -----------------------------------------------------------------------------------------

def check_group(text: str) -> str:
    """A multicast address written as four numbers."""
    try:
        address = ipaddress.IPv4Address(text)
    except ValueError:
        raise ValueError(f"not an IPv4 address: {text!r}") from None
    if not address.is_multicast:
        raise ValueError(f"not a multicast group: {text}")
    return str(address)


def _port(value) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 65535:
        raise ValueError(f"not a port: {value!r}")
    return value


def check_settings(data: dict) -> dict:
    """The settings with the factory values for what is not written. Refuses what is not known."""
    if not isinstance(data, dict):
        raise ValueError("the settings are not a JSON object")
    unknown = sorted(set(data) - set(DEFAULTS) - {"services"})
    if unknown:
        raise ValueError(f"unknown settings: {', '.join(unknown)}")
    out = {**DEFAULTS, **{k: v for k, v in data.items() if k != "services"}}
    for name in ("multicast", "announce", "read_labels"):
        if not isinstance(out[name], bool):
            raise ValueError(f"{name} is true or false")
    if out["format"] not in FORMATS:
        raise ValueError(f"format is one of {', '.join(FORMATS)}")
    out["group"] = check_group(out["group"])
    _port(out["port"])
    if not isinstance(out["ttl"], int) or not 0 <= out["ttl"] <= 255:
        raise ValueError("ttl is a number from 0 to 255")
    if out["interface"]:
        out["interface"] = str(ipaddress.IPv4Address(out["interface"]))
    services = data.get("services", {})
    if not isinstance(services, dict):
        raise ValueError("services is an object")
    out["services"] = {}
    for key, entry in services.items():
        if not isinstance(entry, dict) or set(entry) - {"send", "group", "port"}:
            raise ValueError(f"service {key}: only send, group and port")
        entry = dict(entry)
        if not isinstance(entry.get("send", False), bool):
            raise ValueError(f"service {key}: send is true or false")
        if "group" in entry:
            entry["group"] = check_group(entry["group"])
        if "port" in entry:
            _port(entry["port"])
        out["services"][key.upper()] = entry
    return out


def load_settings(path: str | None) -> dict:
    """The settings of a file; the factory ones when there is no file yet."""
    if path is None or not Path(path).exists():
        return check_settings({})
    return check_settings(json.loads(Path(path).read_text(encoding="utf-8")))


def save_settings(path: str, settings: dict) -> None:
    temporary = f"{path}.tmp"
    Path(temporary).write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def address_of(settings: dict, key: str, index: int) -> tuple[str, int]:
    """Group and port of a service: the ones written for it, else the base group plus its place in the list."""
    entry = settings["services"].get(key, {})
    group = entry.get("group") or check_group(str(ipaddress.IPv4Address(settings["group"]) + index))
    return group, entry.get("port", settings["port"])


# Packets ------------------------------------------------------------------------------------------

def rtp_header(payload_type: int, sequence: int, timestamp: int, ssrc: int, marker: bool = False) -> bytes:
    return (bytes([0x80, payload_type | (0x80 if marker else 0)]) + (sequence & 0xFFFF).to_bytes(2, "big")
            + (timestamp & 0xFFFFFFFF).to_bytes(4, "big") + ssrc.to_bytes(4, "big"))


def description(name: str, group: str, port: int, ttl: int, origin: str, form: str, codec: str, rate: int,
                channels: int) -> str:
    """The SDP (RFC 8866) of one service."""
    name = "".join(c for c in name if c.isprintable()).strip() or "service"
    if form == "pcm":
        payload, lines = PT_L16, [f"a=rtpmap:{PT_L16} L16/{rate}/{channels}", f"a=ptime:{PCM_MILLISECONDS}"]
    elif codec == "dab":
        payload, lines = PT_MPA, [f"a=rtpmap:{PT_MPA} MPA/{MPA_CLOCK}"]
    else:
        payload, lines = PT_LATM, [f"a=rtpmap:{PT_LATM} MP4A-LATM/{rate}/{channels}", f"a=fmtp:{PT_LATM} cpresent=1"]
    number = int.from_bytes(hashlib.sha256(f"{group}:{port}".encode()).digest()[:4], "big")
    head = ["v=0", f"o=- {number} 1 IN IP4 {origin}", f"s={name}", f"c=IN IP4 {group}/{ttl}", "t=0 0",
            f"m=audio {port} RTP/AVP {payload}"]
    return "".join(line + "\r\n" for line in head + lines + ["a=recvonly"])


def sap_packet(sdp: str, origin: str, delete: bool = False) -> bytes:
    body = sdp.encode("utf-8")
    ident = hashlib.sha256(body).digest()[:2]
    return (bytes([0x24 if delete else 0x20, 0]) + ident + socket.inet_aton(origin) + b"application/sdp\0" + body)


# Sending ------------------------------------------------------------------------------------------

def open_socket(ttl: int, interface: str) -> socket.socket:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl)
        if interface:
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(interface))
        if sys.platform != "win32":
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, DSCP_AF41)
    except OSError:
        sock.close()
        raise
    return sock


def origin_address(interface: str) -> str:
    """The address of this computer that is written in the SDP."""
    if interface:
        return interface
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect((SAP_GROUP, SAP_PORT))  # no packet leaves: only the route is asked
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


class Pacer:
    """Sends packets at the time of their sound, so that a super frame does not leave as one burst. With
    `paced` off they leave at once."""

    def __init__(self, sock, paced: bool = True) -> None:
        self.sock, self.paced = sock, paced
        self.errors = self.dropped = 0
        self.waiting: list = []
        self.number = 0
        self.condition = threading.Condition()
        self.closing = False
        self.thread = None
        if paced:
            self.thread = threading.Thread(target=self._run, daemon=True)
            self.thread.start()

    def send(self, due: float, packet: bytes, target: tuple[str, int]) -> None:
        if not self.paced:
            self._out(packet, target)
            return
        with self.condition:
            if len(self.waiting) >= QUEUE_LIMIT:
                self.dropped += 1
                return
            self.number += 1
            heapq.heappush(self.waiting, (due, self.number, packet, target))
            self.condition.notify()

    def _out(self, packet: bytes, target) -> None:
        try:
            self.sock.sendto(packet, target)
        except OSError:
            self.errors += 1

    def _run(self) -> None:
        while True:
            with self.condition:
                if not self.waiting:
                    if self.closing:
                        return
                    self.condition.wait()
                    continue
                left = self.waiting[0][0] - time.monotonic()
                if left > 0:
                    self.condition.wait(left)
                    continue
                _, _, packet, target = heapq.heappop(self.waiting)
            self._out(packet, target)

    def close(self) -> None:
        """Lets what is waiting leave, then stops."""
        if self.thread is not None:
            with self.condition:
                self.closing = True
                self.condition.notify()
            self.thread.join(5.0)


class Stream:
    """The RTP stream of one service: numbering, clock and the media time used for pacing."""

    def __init__(self, pacer: Pacer, target: tuple[str, int]) -> None:
        self.pacer, self.target = pacer, target
        self.ssrc = random.getrandbits(32)
        self.sequence = random.getrandbits(16)
        self.timestamp = random.getrandbits(32)
        self.seconds = 0.0  # media time given so far
        self.base: float | None = None
        self.packets = 0
        self.kept = bytearray()  # PCM that does not fill a packet yet

    def _due(self) -> float:
        now = time.monotonic()
        if self.base is None or not -0.5 < self.base + self.seconds - now < 2.0:
            self.base = now + LEAD_SECONDS - self.seconds
        return self.base + self.seconds

    def _packet(self, payload_type: int, payload: bytes, marker: bool, due: float) -> None:
        self.pacer.send(due, rtp_header(payload_type, self.sequence, self.timestamp, self.ssrc, marker) + payload,
                        self.target)
        self.sequence = (self.sequence + 1) & 0xFFFF
        self.packets += 1

    def skip(self, seconds: float, clock: int) -> None:
        """Sound that was lost: the clock goes on and nothing is sent."""
        self.seconds += seconds
        self.timestamp += round(seconds * clock)

    def mpa(self, frame: bytes, seconds: float) -> None:
        """One layer II frame (RFC 2250: four bytes of fragment offset before the data)."""
        due = self._due()
        step = MAX_PAYLOAD - 4
        for at in range(0, len(frame), step):
            self._packet(PT_MPA, b"\0\0" + at.to_bytes(2, "big") + frame[at:at + step], False, due)
        self.skip(seconds, MPA_CLOCK)

    def latm(self, element: bytes, seconds: float, rate: int) -> None:
        """One AudioMuxElement (RFC 3016); the marker is on the last packet of it."""
        due = self._due()
        for at in range(0, len(element), MAX_PAYLOAD):
            self._packet(PT_LATM, element[at:at + MAX_PAYLOAD], at + MAX_PAYLOAD >= len(element), due)
        self.skip(seconds, rate)

    def pcm(self, data: bytes, rate: int, channels: int) -> None:
        """Signed 16 bit little endian samples of this computer, sent as L16 (big endian)."""
        values = array("h", data)
        if sys.byteorder == "little":
            values.byteswap()
        self.kept += values.tobytes()
        frames = rate * PCM_MILLISECONDS // 1000
        size = frames * channels * 2
        while len(self.kept) >= size:
            self._packet(PT_L16, bytes(self.kept[:size]), False, self._due())
            del self.kept[:size]
            self.skip(frames / rate, rate)


class Announcer:
    """Says every few seconds with SAP which groups exist, and takes the announcement back at the end."""

    def __init__(self, sock, origin: str) -> None:
        self.sock, self.origin = sock, origin
        self.said: dict[str, str] = {}  # service -> SDP
        self.last = 0.0

    def update(self, wanted: dict[str, str], now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        for key in [k for k, sdp in self.said.items() if wanted.get(k) != sdp]:
            self._send(self.said.pop(key), delete=True)
        fresh = [k for k in wanted if k not in self.said]
        self.said.update(wanted)
        if fresh or now - self.last >= SAP_SECONDS:
            self.last = now
            for sdp in self.said.values():
                self._send(sdp)

    def _send(self, sdp: str, delete: bool = False) -> None:
        try:
            self.sock.sendto(sap_packet(sdp, self.origin, delete), (SAP_GROUP, SAP_PORT))
        except OSError:
            pass

    def close(self) -> None:
        self.update({})
