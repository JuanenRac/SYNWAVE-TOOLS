# =============================================================================
# SYNWAVE - tests/test_local_bind.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A receiver or a server without an address listens on this computer only."""
import socket
import unittest
from unittest import mock

from synwave_tools import edi, receiver, transport


class Recording(socket.socket):
    bound: list = []

    def bind(self, address):
        Recording.bound.append(address[0])
        super().bind(address)


class LocalBindTest(unittest.TestCase):
    def bound_by(self, action):
        Recording.bound = []
        with mock.patch.object(socket, "socket", Recording):
            action()
        return Recording.bound

    def test_no_address_is_this_computer(self):
        def udp(spec):
            return lambda: transport.open_source(spec, timeout=0.1).close()

        def server(spec):
            return lambda: transport.open_sink(spec).close()

        for action in (udp("udp://:0"), server("tcp-listen://:0"), server("ws-listen://:0"), server("zmq-listen://:0"),
                       lambda: transport.ServerSink("", 0).close()):
            self.assertEqual(set(self.bound_by(action)), {"127.0.0.1"})

    def test_the_listeners_of_the_analyzer_and_the_receiver(self):
        for action in (lambda: edi.listen(edi.Analyzer(), ":0", 1, 0.05),
                       lambda: list(receiver.datagrams(":0", 1, 0.05))):
            self.assertEqual(self.bound_by(action), ["127.0.0.1"])

    def test_every_interface_only_when_written(self):
        action = lambda: transport.open_source("udp://0.0.0.0:0", timeout=0.1).close()
        self.assertEqual(self.bound_by(action), ["0.0.0.0"])

    def test_only_a_group_is_joined(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            for wrong in ("0.0.0.0", "192.168.1.1"):
                with self.assertRaises(ValueError):
                    transport._join(sock, wrong, 5004)


if __name__ == "__main__":
    unittest.main()
