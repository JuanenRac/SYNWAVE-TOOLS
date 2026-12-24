# =============================================================================
# SYNWAVE - src/synwave_tools/zmtp.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""What of ZeroMQ is needed to take and to publish multiplex streams, without a library: ZMTP 3.0 with the NULL
mechanism (rfc.zeromq.org/spec/23), a subscriber and the publisher side of one connection."""
from __future__ import annotations

import socket

GREETING = b"\xff" + bytes(8) + b"\x7f" + b"\x03\x00" + b"NULL".ljust(20, b"\x00") + b"\x00" + bytes(31)
MAX_MESSAGE = 1 << 20
MORE, LONG, COMMAND = 0x01, 0x02, 0x04


class ZmtpError(OSError):
    pass


def _exact(sock: socket.socket, size: int) -> bytes:
    out = bytearray()
    while len(out) < size:
        block = sock.recv(size - len(out))
        if not block:
            raise ZmtpError("the ZeroMQ connection was closed")
        out += block
    return bytes(out)


def frame(body: bytes, flags: int = 0) -> bytes:
    if len(body) > 255:
        return bytes([flags | LONG]) + len(body).to_bytes(8, "big") + body
    return bytes([flags, len(body)]) + body


def read_frame(sock: socket.socket) -> tuple[int, bytes]:
    flags = _exact(sock, 1)[0]
    size = int.from_bytes(_exact(sock, 8 if flags & LONG else 1), "big")
    if flags & 0xF8 or size > MAX_MESSAGE:
        raise ZmtpError("not a ZeroMQ frame, or one too large")
    return flags, _exact(sock, size)


def _ready(kind: bytes) -> bytes:
    return frame(b"\x05READY\x0bSocket-Type" + len(kind).to_bytes(4, "big") + kind, COMMAND)


def handshake(sock: socket.socket, kind: str) -> None:
    """Greeting and READY of both sides; `kind` is SUB or PUB."""
    sock.sendall(GREETING)
    greeting = _exact(sock, 64)
    if greeting[0] != 0xFF or greeting[9] != 0x7F or greeting[10] < 3:
        raise ZmtpError("the other end does not speak ZeroMQ 3 or later")
    if greeting[12:32].rstrip(b"\x00") != b"NULL":
        raise ZmtpError("the other end asks for a ZeroMQ security mechanism that is not supported")
    sock.sendall(_ready(kind.encode("ascii")))
    flags, body = read_frame(sock)
    if not flags & COMMAND or not body.startswith(b"\x05READY"):
        raise ZmtpError("the ZeroMQ handshake was refused")


def subscribe(sock: socket.socket) -> None:
    """Handshake of a subscriber to everything."""
    handshake(sock, "SUB")
    sock.sendall(frame(b"\x01"))


def receive(sock: socket.socket) -> bytes:
    """The next message, its parts joined."""
    out = bytearray()
    while True:
        flags, body = read_frame(sock)
        if flags & COMMAND:
            continue
        out += body
        if len(out) > MAX_MESSAGE:
            raise ZmtpError("a ZeroMQ message too large")
        if not flags & MORE:
            return bytes(out)


def accept_subscriber(sock: socket.socket) -> None:
    """Handshake of the publisher with one subscriber, up to its subscription."""
    handshake(sock, "PUB")
    while True:
        flags, body = read_frame(sock)
        if not flags & COMMAND and body[:1] == b"\x01" or flags & COMMAND and body.startswith(b"\x09SUBSCRIBE"):
            return
