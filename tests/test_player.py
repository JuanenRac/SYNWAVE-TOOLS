# =============================================================================
# SYNWAVE - tests/test_player.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The page of the player, with a simulated stream; nothing leaves this computer and no sound is played."""
import base64
import io
import json
import re
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

import test_receiver as samples
from synwave_tools import player, webpage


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


if __name__ == "__main__":
    unittest.main()
