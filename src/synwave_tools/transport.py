# =============================================================================
# SYNWAVE - src/synwave_tools/transport.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Where streams come from and go to: files, standard input and output, UDP (also multicast), TCP as client or server
and a WebSocket server. Nothing is opened unless it is asked for, and a server without a host listens on 127.0.0.1 only.

    FILE | - | udp://HOST:PORT | tcp://HOST:PORT | tcp-listen://[HOST]:PORT | ws-listen://[HOST]:PORT (output only)
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import queue
import socket
import sys
import threading

SCHEMES = ("udp", "tcp", "tcp-listen", "ws-listen")
DATAGRAM = 65536
BACKLOG = 500          # packets a client of a server may be behind before it is dropped
MAX_CLIENTS = 32


def address(spec: str) -> tuple[str | None, str, int]:
    """(scheme, host, port) of an endpoint; the scheme is None for a file and the host is then the path."""
    scheme, found, rest = spec.partition("://")
    if not found:
        return None, spec, 0
    host, _, port = rest.rpartition(":")
    if scheme not in SCHEMES or not port.isdigit():
        raise ValueError(f"not an endpoint: {spec}")
    host = host.strip("[]")
    if not host and scheme in ("tcp", "udp", "tcp-listen", "ws-listen"):
        host = "127.0.0.1"
    return scheme, host, int(port)


def _multicast(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_multicast
    except ValueError:
        return False


# Input --------------------------------------------------------------------------------------------

class Source:
    """A stream read as it arrives: `some()` gives what is there, `read(n)` waits for n bytes or the end.

    `datagrams` is True for UDP, where `some()` gives one datagram each time."""

    def __init__(self, receive, close=None, datagrams: bool = False) -> None:
        self._receive, self._close, self.datagrams = receive, close, datagrams
        self._kept = bytearray()
        self.ended = False

    def _more(self) -> bytes:
        if self.ended:
            return b""
        try:
            block = self._receive()
        except (TimeoutError, ConnectionResetError):
            block = b""
        self.ended = not block
        return block

    def some(self) -> bytes:
        if self._kept:
            out = bytes(self._kept)
            self._kept.clear()
            return out
        return self._more()

    def peek(self, size: int) -> bytes:
        while len(self._kept) < size:
            block = self._more()
            if not block:
                break
            self._kept += block
        return bytes(self._kept[:size])

    def read(self, size: int) -> bytes:
        self.peek(size)
        out = bytes(self._kept[:size])
        del self._kept[:size]
        return out

    def close(self) -> None:
        if self._close is not None:
            self._close()


def open_source(spec: str, timeout: float = 10.0, ready=None) -> Source:
    """`timeout` is the silence that ends a network input, 0 waits for ever. `ready(port)` is called when a
    listening socket is bound."""
    scheme, host, port = address(spec)
    wait = timeout or None
    if scheme is None:
        if spec == "-":
            return Source(lambda: sys.stdin.buffer.read1(65536))
        handle = open(spec, "rb")
        return Source(lambda: handle.read(65536), handle.close)
    if scheme == "udp":
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
            if _multicast(host):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("", port))
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                                socket.inet_aton(host) + socket.inet_aton("0.0.0.0"))
            else:
                sock.bind((host, port))
        except OSError:
            sock.close()
            raise
        sock.settimeout(wait)
        if ready is not None:
            ready(sock.getsockname()[1])
        return Source(lambda: sock.recv(DATAGRAM), sock.close, datagrams=True)
    if scheme == "tcp":
        sock = socket.create_connection((host, port), timeout=wait)
        return Source(lambda: sock.recv(65536), sock.close)
    if scheme == "tcp-listen":
        with socket.create_server((host, port)) as server:
            server.settimeout(wait)
            if ready is not None:
                ready(server.getsockname()[1])
            sock, _ = server.accept()
        sock.settimeout(wait)
        return Source(lambda: sock.recv(65536), sock.close)
    raise ValueError("a WebSocket server is an output only")


# Output -------------------------------------------------------------------------------------------

class FileSink:
    def __init__(self, path: str) -> None:
        self.handle = sys.stdout.buffer if path == "-" else open(path, "wb")
        self.owned = path != "-"

    def write(self, data: bytes) -> None:
        self.handle.write(data)
        if not self.owned:
            self.handle.flush()

    def close(self) -> None:
        self.handle.flush()
        if self.owned:
            self.handle.close()


class UdpSink:
    def __init__(self, host: str, port: int) -> None:
        self.target = (host, port)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        if _multicast(host):
            self.sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)  # stays in the local network

    def write(self, data: bytes) -> None:
        self.sock.sendto(data, self.target)

    def close(self) -> None:
        self.sock.close()


class TcpSink:
    def __init__(self, host: str, port: int, timeout: float) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout or None)

    def write(self, data: bytes) -> None:
        self.sock.sendall(data)

    def close(self) -> None:
        self.sock.close()


def websocket_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()).decode()


def websocket_message(data: bytes) -> bytes:
    """One unmasked binary message, as a server sends it (RFC 6455)."""
    if len(data) < 126:
        head = bytes([0x82, len(data)])
    elif len(data) < 65536:
        head = bytes([0x82, 126]) + len(data).to_bytes(2, "big")
    else:
        head = bytes([0x82, 127]) + len(data).to_bytes(8, "big")
    return head + data


class ServerSink:
    """Sends every packet to all who are connected; one that falls too far behind is dropped. Clients that come
    later get the stream from where it is. With `websocket` each packet is one binary message."""

    def __init__(self, host: str, port: int, websocket: bool = False, ready=None) -> None:
        self.websocket = websocket
        self.server = socket.create_server((host, port))
        self.port = self.server.getsockname()[1]
        self.clients: list[tuple[queue.Queue, socket.socket, threading.Thread]] = []
        self.lock = threading.Lock()
        self.dropped = 0
        self.connected = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()
        if ready is not None:
            ready(self.port)

    def _accept(self) -> None:
        while True:
            try:
                sock, _ = self.server.accept()
            except OSError:
                return
            waiting: queue.Queue = queue.Queue(BACKLOG)
            thread = threading.Thread(target=self._serve, args=(sock, waiting), daemon=True)
            thread.start()

    def _serve(self, sock: socket.socket, waiting: queue.Queue) -> None:
        entry = (waiting, sock, threading.current_thread())
        try:
            sock.settimeout(10.0)
            if self.websocket and not self._handshake(sock):
                return
            with self.lock:
                if len(self.clients) >= MAX_CLIENTS:
                    return
                self.clients.append(entry)
            self.connected.set()
            while (data := waiting.get()) is not None:
                sock.sendall(websocket_message(data) if self.websocket else data)
        except OSError:
            pass
        finally:
            with self.lock:
                if entry in self.clients:
                    self.clients.remove(entry)
            sock.close()

    def _handshake(self, sock: socket.socket) -> bool:
        request = b""
        while b"\r\n\r\n" not in request:
            block = sock.recv(4096)
            if not block or len(request) > 16384:
                return False
            request += block
        fields = {}
        for line in request.decode("latin-1").split("\r\n")[1:]:
            name, _, value = line.partition(":")
            fields[name.strip().lower()] = value.strip()
        key = fields.get("sec-websocket-key")
        if not key or fields.get("upgrade", "").lower() != "websocket" or "origin" in fields and not _local_origin(fields):
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
            return False
        sock.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                      f"Sec-WebSocket-Accept: {websocket_accept(key)}\r\n\r\n").encode("ascii"))
        return True

    def write(self, data: bytes) -> None:
        with self.lock:
            for entry in list(self.clients):
                try:
                    entry[0].put_nowait(data)
                except queue.Full:
                    self.clients.remove(entry)
                    entry[1].close()
                    self.dropped += 1

    def close(self) -> None:
        self.server.close()
        with self.lock:
            clients = list(self.clients)
        for waiting, sock, thread in clients:
            try:
                waiting.put(None, timeout=5.0)  # after what is still waiting
            except queue.Full:
                sock.close()
            thread.join(5.0)


def _local_origin(fields: dict) -> bool:
    """A browser names the page that opens the socket: only pages of the same host as the server may read."""
    origin = fields["origin"].partition("://")[2]
    return origin.rsplit(":", 1)[0] == fields.get("host", "").rsplit(":", 1)[0]


def open_sink(spec: str, timeout: float = 10.0, ready=None):
    scheme, host, port = address(spec)
    if scheme is None:
        return FileSink(spec)
    if scheme == "udp":
        return UdpSink(host, port)
    if scheme == "tcp":
        return TcpSink(host, port, timeout)
    return ServerSink(host, port, scheme == "ws-listen", ready)
