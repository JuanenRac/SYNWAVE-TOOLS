# =============================================================================
# SYNWAVE - tests/test_player.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The page of the player, with a simulated stream; nothing leaves this computer and no sound is played."""
import base64
import contextlib
import io
import json
import os
import re
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import test_receiver as samples
from synwave_tools import native, player, webpage


class PlayerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        cls.stream = Path(cls.folder.name) / "radio.eti"
        cls.stream.write_bytes(samples.mp2_eti())

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def served(self, password=None):
        source = player.Player(str(self.stream))
        server = player.serve(source, ":0", password)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return source, f"http://127.0.0.1:{server.server_address[1]}"

    def status(self, url, headers=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=30) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, b""

    def test_every_language_has_every_text(self):
        self.assertEqual(tuple(player.TEXTS), webpage.LANGUAGES)
        self.assertTrue(all(text for texts in player.TEXTS.values() for text in texts.values()))
        for name in re.findall(r'data-t="(\w+)"', player.PAGE):
            self.assertIn(name, player.TEXTS["en"])

    def test_the_services_and_their_sound_as_wav(self):
        source, url = self.served()
        code, body = self.status(url + "/services.json")
        self.assertEqual(code, 200)
        found = json.loads(body)
        self.assertEqual([(s["sid"], s["codec"], s["playable"]) for s in found["services"]], [("4001", "dab", True)])
        with mock.patch.object(player, "LEAD_SECONDS", 3600.0):  # without waiting for the clock
            code, sound = self.status(url + "/audio.wav?service=4001")
        self.assertEqual(code, 200)
        self.assertEqual(sound[:4] + sound[8:12], b"RIFFWAVE")
        self.assertGreater(len(sound), 44 + 48000)
        now = source.now()
        self.assertEqual((now["sid"], now["error"]), ("4001", None))
        self.assertIsNotNone(now["peak_dbfs"])

    def test_standard_input_is_received_live(self):
        pipe = io.BytesIO(samples.mp2_eti(700))
        patcher = mock.patch("sys.stdin", mock.Mock(buffer=pipe))  # read while the page is served
        patcher.start()
        self.addCleanup(patcher.stop)
        source = player.Player("-")
        self.assertFalse(source.is_file)
        server = player.serve(source, ":0")
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}"
        found = json.loads(self.status(url + "/services.json")[1])
        self.assertEqual([s["sid"] for s in found["services"]], ["4001"])
        listed_up_to = pipe.tell()
        with mock.patch.object(player, "LEAD_SECONDS", 3600.0):
            code, sound = self.status(url + "/audio.wav?service=4001")
        self.assertEqual(code, 200)
        self.assertGreater(len(sound), 44 + 48000)
        self.assertGreater(pipe.tell(), listed_up_to)  # read on from where the list left it, not from the start
        self.assertFalse(pipe.closed)

    def test_what_is_not_there(self):
        _, url = self.served()
        self.assertEqual(self.status(url + "/audio.wav?service=9999")[0], 404)
        self.assertEqual(self.status(url + "/audio.wav")[0], 400)
        self.assertEqual(self.status(url + "/slide")[0], 404)
        self.assertEqual(self.status(url + "/other")[0], 404)
        self.assertEqual(self.status(url + "/", {"Host": "radio.example"})[0], 403)

    def test_password_only_when_given(self):
        _, url = self.served(b"secret")
        self.assertEqual(self.status(url + "/")[0], 401)
        token = base64.b64encode(b"any:secret").decode()
        self.assertEqual(self.status(url + "/", {"Authorization": "Basic " + token})[0], 200)

    def test_which_decoder(self):
        with mock.patch.dict(os.environ, {"SYNWAVE_RX": str(self.stream)}):
            self.assertEqual(native.find_program(), str(self.stream))
        with mock.patch.dict(os.environ, {"SYNWAVE_RX": ""}), mock.patch("shutil.which", return_value="/usr/bin/synwave-rx"):
            self.assertIsNone(native.find_program())  # an empty name switches it off
        errors = io.StringIO()
        with mock.patch.dict(os.environ, {"SYNWAVE_RX": ""}), contextlib.redirect_stderr(errors):
            self.assertEqual(player.main([str(self.stream), "--decoder", "native"]), 2)
        self.assertIn("synwave-rx", errors.getvalue())


class PiecesTest(unittest.TestCase):
    """What synwave-rx is given from a stream that was taken up in the middle of a piece."""

    def test_edi_starts_at_a_whole_piece(self):
        blocks = [b"end of a piece AF\x00\x00\x00\x02xx" + b"1234ab"]
        source = player.transport.Source(lambda: blocks.pop(0) if blocks else b"")
        found = list(native.pieces(source, "edi"))
        self.assertIn(b"AF\x00\x00\x00\x02xx1234ab", found)

    def test_eti_is_given_in_frames_and_datagrams_as_they_come(self):
        blocks = [bytes(7000), bytes(5288)]
        source = player.transport.Source(lambda: blocks.pop(0) if blocks else b"")
        self.assertEqual([len(piece) for piece in native.pieces(source, None)], [6144, 6144])
        datagrams = [b"AFone", b"AFtwo"]
        source = player.transport.Source(lambda: datagrams.pop(0) if datagrams else b"", datagrams=True)
        self.assertEqual(list(native.pieces(source, None)), [b"AFone", b"AFtwo"])


if __name__ == "__main__":
    unittest.main()
