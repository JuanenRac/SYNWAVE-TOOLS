# =============================================================================
# SYNWAVE - src/synwave_tools/transport.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Where streams come from and go to: files, standard input and output, UDP (also multicast), TCP as client or server,
a WebSocket server and ZeroMQ. Nothing is opened unless it is asked for, and a receiver or a server without a host
listens on 127.0.0.1 only; every interface (0.0.0.0) only when it is written.

    FILE | - | udp://HOST:PORT | tcp://HOST:PORT | tcp-listen://[HOST]:PORT | ws-listen://[HOST]:PORT (output only)
    zmq://HOST:PORT (input, subscribes) | zmq-listen://[HOST]:PORT (output, publishes)

The TCP and WebSocket servers can ask for a password; without one, as they are made, anybody who reaches them reads.
It is not encryption: the password and the stream go as they are."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import queue
import socket
import sys
import threading
import time

from synwave_tools import zmtp

SCHEMES = ("udp", "tcp", "tcp-listen", "ws-listen", "zmq", "zmq-listen")
LOCAL = "127.0.0.1"    # where a receiver or a server listens when no address is given
DATAGRAM = 65536
BACKLOG = 500          # packets a client of a server may be behind before it is dropped
MAX_CLIENTS = 32
MAX_PASSWORD = 256     # bytes
AUTH_SECONDS = 10.0    # a client has this long to give the password
REFUSAL_SECONDS = 1.0  # a wrong password is answered this much later


def address(spec: str) -> tuple[str | None, str, int]:
    """(scheme, host, port) of an endpoint; the scheme is None for a file and the host is then the path."""
    scheme, found, rest = spec.partition("://")
    if not found:
        return None, spec, 0
    host, _, port = rest.rpartition(":")
    if scheme not in SCHEMES or not port.isdigit():
        raise ValueError(f"not an endpoint: {spec}")
    host = host.strip("[]")
    if not host:
        host = LOCAL
    return scheme, host, int(port)


def _multicast(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_multicast
    except ValueError:
        return False


def _join(sock: socket.socket, group: str, port: int) -> None:
    """Binds a socket to one multicast group, not to every address of this computer, and joins it."""
    # The address bound is the one rebuilt from the four bytes of a group, never a text that could be empty.
    packed = socket.inet_aton(group)
    if not ipaddress.IPv4Address(packed).is_multicast:
        raise ValueError(f"not a multicast group: {group!r}")
    group = socket.inet_ntoa(packed)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    interface = bytes(4)  # of the membership: the one the system chooses
    if sys.platform == "win32":
        # Windows does not bind a socket to a group: it binds the address of the interface that leads to it.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect((group, port))
            local = probe.getsockname()[0]
        sock.bind((local, port))
        interface = socket.inet_aton(local)
    else:
        sock.bind((group, port))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(group) + interface)


# Input --------------------------------------------------------------------------------------------

class Source:
    """A stream read as it arrives: `some()` gives what is there, `read(n)` waits for n bytes or the end.

    `datagrams` is True for UDP, where `some()` gives one datagram each time."""

    def __init__(self, receive, close=None, datagrams: bool = False) -> None:
        self._receive, self._close, self.datagrams = receive, close, datagrams
        self._kept = bytearray()
        self.ended = False
        self.zeromq = False

    def _more(self) -> bytes:
        if self.ended:
            return b""
        try:
            block = self._receive()
        except (TimeoutError, ConnectionResetError, zmtp.ZmtpError):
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


def read_password(path: str) -> bytes:
    """The password of a file: its first line."""
    with open(path, "rb") as handle:
        password = handle.readline(MAX_PASSWORD + 3).rstrip(b"\r\n")
    if not password or len(password) > MAX_PASSWORD:
        raise ValueError(f"the first line of {path} must be a password of 1 to {MAX_PASSWORD} bytes")
    return password


def open_source(spec: str, timeout: float = 10.0, ready=None, password: bytes | None = None) -> Source:
    """`timeout` is the silence that ends a network input, 0 waits for ever. `ready(port)` is called when a
    listening socket is bound. `password` is given to a TCP server that asks for one."""
    scheme, host, port = address(spec)
    if password is not None and scheme != "tcp":
        raise ValueError("a password of the input is only for tcp://")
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
                _join(sock, host, port)
            else:
                sock.bind((socket.gethostbyname(host or LOCAL), port))  # local unless the endpoint names another
        except OSError:
            sock.close()
            raise
        sock.settimeout(wait)
        if ready is not None:
            ready(sock.getsockname()[1])
        return Source(lambda: sock.recv(DATAGRAM), sock.close, datagrams=True)
    if scheme == "tcp":
        sock = socket.create_connection((host, port), timeout=wait)
        if password is not None:
            sock.sendall(b"AUTH " + password + b"\n")
        return Source(lambda: sock.recv(65536), sock.close)
    if scheme == "tcp-listen":
        with socket.create_server((host or LOCAL, port)) as server:
            server.settimeout(wait)
            if ready is not None:
                ready(server.getsockname()[1])
            sock, _ = server.accept()
        sock.settimeout(wait)
        return Source(lambda: sock.recv(65536), sock.close)
    if scheme == "zmq":
        sock = socket.create_connection((host, port), timeout=wait)
        try:
            zmtp.subscribe(sock)
        except OSError:
            sock.close()
            raise
        source = Source(lambda: zmtp.receive(sock), sock.close, datagrams=True)
        source.zeromq = True
        return source
    raise ValueError(f"{scheme} is an output only")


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


def _same(given: bytes, password: bytes) -> bool:
    """Compares without telling by the time taken how much of it was right (only its length can be guessed so)."""
    return hmac.compare_digest(given, password)


def _until(sock: socket.socket, end: bytes, limit: int) -> bytes | None:
    """What a client sends up to and including `end`; None when it is too long or too slow."""
    deadline, got = time.monotonic() + AUTH_SECONDS, b""
    while end not in got:
        left = deadline - time.monotonic()
        if left <= 0 or len(got) > limit:
            return None
        sock.settimeout(left)
        block = sock.recv(4096)
        if not block:
            return None
        got += block
    return got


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
    later get the stream from where it is. With `websocket` each packet is one binary message, with `zeromq` one
    ZeroMQ message to a subscriber.

    With a `password` a TCP client sends the line `AUTH password` first and a WebSocket client the header of HTTP
    Basic authentication (any user name); nothing is sent to who does not."""

    def __init__(self, host: str, port: int, websocket: bool = False, ready=None, password: bytes | None = None,
                 zeromq: bool = False) -> None:
        if password is not None and zeromq:
            raise ValueError("the ZeroMQ publisher has no password: leave it on 127.0.0.1 or use tcp-listen://")
        self.websocket, self.zeromq, self.password = websocket, zeromq, password
        self.waiting_room = threading.BoundedSemaphore(MAX_CLIENTS)
        self.refused = 0
        self.server = socket.create_server((host or LOCAL, port))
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
            if not self.waiting_room.acquire(blocking=False):
                sock.close()  # too many at once that have not finished saying who they are
                continue
            waiting: queue.Queue = queue.Queue(BACKLOG)
            thread = threading.Thread(target=self._serve, args=(sock, waiting), daemon=True)
            thread.start()

    def _serve(self, sock: socket.socket, waiting: queue.Queue) -> None:
        entry = (waiting, sock, threading.current_thread())
        try:
            try:
                sock.settimeout(AUTH_SECONDS)
                if not self._welcome(sock):
                    return
            finally:
                self.waiting_room.release()
            sock.settimeout(10.0)
            with self.lock:
                if len(self.clients) >= MAX_CLIENTS:
                    return
                self.clients.append(entry)
            self.connected.set()
            while (data := waiting.get()) is not None:
                if self.websocket:
                    data = websocket_message(data)
                elif self.zeromq:
                    data = zmtp.frame(data)
                sock.sendall(data)
        except OSError:
            pass
        finally:
            with self.lock:
                if entry in self.clients:
                    self.clients.remove(entry)
            sock.close()

    def _refuse(self, sock: socket.socket, answer: bytes = b"") -> bool:
        self.refused += 1
        time.sleep(REFUSAL_SECONDS)
        if answer:
            sock.sendall(answer)
        return False

    def _welcome(self, sock: socket.socket) -> bool:
        if self.websocket:
            return self._handshake(sock)
        if self.zeromq:
            zmtp.accept_subscriber(sock)
            return True
        if self.password is None:
            return True
        got = _until(sock, b"\n", MAX_PASSWORD + 16)
        line = (got or b"").partition(b"\n")[0].rstrip(b"\r")
        if line[:5] != b"AUTH " or not _same(line[5:], self.password):
            return self._refuse(sock)
        return True

    def _authorized(self, fields: dict) -> bool:
        scheme, _, token = fields.get("authorization", "").partition(" ")
        if scheme.lower() != "basic":
            return False
        try:
            given = base64.b64decode(token.strip(), validate=True)
        except ValueError:
            return False
        return _same(given.partition(b":")[2], self.password)

    def _handshake(self, sock: socket.socket) -> bool:
        request = _until(sock, b"\r\n\r\n", 16384)
        if request is None:
            return False
        fields = {}
        for line in request.decode("latin-1").split("\r\n")[1:]:
            name, _, value = line.partition(":")
            fields[name.strip().lower()] = value.strip()
        key = fields.get("sec-websocket-key")
        if not key or fields.get("upgrade", "").lower() != "websocket" or "origin" in fields and not _local_origin(fields):
            sock.sendall(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
            return False
        if self.password is not None and not self._authorized(fields):
            return self._refuse(sock, b'HTTP/1.1 401 Unauthorized\r\nWWW-Authenticate: Basic realm="stream"\r\n'
                                      b"Content-Length: 0\r\nConnection: close\r\n\r\n")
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


def open_sink(spec: str, timeout: float = 10.0, ready=None, password: bytes | None = None):
    scheme, host, port = address(spec)
    if password is not None and scheme not in ("tcp-listen", "ws-listen"):
        raise ValueError("a password is asked by tcp-listen:// and ws-listen:// servers only")
    if scheme is None:
        return FileSink(spec)
    if scheme == "udp":
        return UdpSink(host, port)
    if scheme == "tcp":
        return TcpSink(host, port, timeout)
    if scheme == "zmq":
        raise ValueError("zmq:// is an input; to publish use zmq-listen://")
    return ServerSink(host, port, scheme == "ws-listen", ready, password, scheme == "zmq-listen")
