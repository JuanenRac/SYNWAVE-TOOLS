# =============================================================================
# SYNWAVE - tests/test_reception.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Reception page and service multicast, with simulated streams; nothing leaves this computer."""
import base64
import io
import json
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import dab_samples as dab
import test_receiver as samples
from synwave_tools import multicast, reception, transport, webpage


class Wire:
    """Stands for the socket: keeps what would be sent."""

    def __init__(self):
        self.sent = []

    def sendto(self, data, target):
        self.sent.append((data, target))


def station(settings=None, **more):
    wire = Wire()
    pacer = multicast.Pacer(wire, paced=False)
    built = multicast.check_settings(settings or {})
    return reception.Station(built, say=lambda text: None, pacer=pacer,
                             announcer=multicast.Announcer(wire, "192.0.2.1"), **more), wire


def feed(target, data: bytes):
    source = io.BytesIO(data)
    reception.receive(target, transport.Source(lambda: source.read(65536)))


class SettingsTest(unittest.TestCase):
    def test_everything_is_off_as_made(self):
        settings = multicast.check_settings({})
        self.assertEqual([settings[k] for k in ("multicast", "announce", "read_labels")], [False] * 3)
        self.assertEqual(settings["ttl"], 1)

    def test_only_multicast_groups_and_known_names(self):
        for wrong in ({"group": "192.168.1.1"}, {"group": "name"}, {"port": 0}, {"ttl": 300}, {"format": "mp3"},
                      {"multicast": "yes"}, {"other": 1}, {"services": {"4001": {"group": "127.0.0.1"}}},
                      {"services": {"4001": {"volume": 1}}}):
            with self.assertRaises(ValueError, msg=wrong):
                multicast.check_settings(wrong)

    def test_groups_follow_the_base_unless_written(self):
        settings = multicast.check_settings({"services": {"beef": {"group": "239.1.1.1", "port": 6000}}})
        self.assertEqual(multicast.address_of(settings, "4001", 2), ("239.69.10.3", 5004))
        self.assertEqual(multicast.address_of(settings, "BEEF", 0), ("239.1.1.1", 6000))

    def test_saved_and_read_back(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / "settings.json")
            settings = multicast.check_settings({"multicast": True, "services": {"4001": {"send": True}}})
            multicast.save_settings(path, settings)
            self.assertEqual(multicast.load_settings(path), settings)


class MulticastTest(unittest.TestCase):
    def media(self, wire):
        return [(d, t) for d, t in wire.sent if t[1] == 5004]

    def test_nothing_is_sent_as_made(self):
        for settings, more in ((None, {}), (None, {"send_all": True}), ({"multicast": True}, {})):
            built, wire = station(settings, **more)
            feed(built, samples.mp2_eti(150))
            built.close()
            self.assertEqual(wire.sent, [], (settings, more))

    def test_layer_two_as_received(self):
        built, wire = station({"multicast": True}, send_all=True)
        feed(built, samples.mp2_eti(150))
        sent = self.media(wire)
        self.assertGreater(len(sent), 30)
        self.assertEqual(sent[0][1], ("239.69.10.1", 5004))
        first, second = sent[0][0], sent[1][0]
        self.assertEqual((first[0], first[1], first[12:16]), (0x80, multicast.PT_MPA, bytes(4)))
        self.assertEqual(first[16:18], b"\xff\xfc")
        self.assertEqual(int.from_bytes(second[4:8], "big") - int.from_bytes(first[4:8], "big"), 2160)
        self.assertEqual((int.from_bytes(second[2:4], "big") - int.from_bytes(first[2:4], "big")) % 65536, 1)

    def test_layer_two_as_pcm(self):
        built, wire = station({"multicast": True, "format": "pcm"}, send_all=True)
        feed(built, samples.mp2_eti(150))
        first = self.media(wire)[0][0]
        self.assertEqual(first[1], multicast.PT_L16)
        self.assertEqual(len(first), 12 + 48000 * 5 // 1000 * 2)  # mono, 5 ms

    def test_dab_plus_as_latm_and_pcm_needs_a_decoder(self):
        built, wire = station({"multicast": True}, send_all=True)
        feed(built, samples.dab_plus_eti(150))
        first = self.media(wire)[0][0]
        self.assertEqual(first[1] & 0x7F, multicast.PT_LATM)
        self.assertTrue(first[1] & 0x80)
        self.assertEqual(first[12] >> 7, 0)  # the configuration is in the stream
        built, wire = station({"multicast": True, "format": "pcm"}, send_all=True)
        feed(built, samples.dab_plus_eti(150))
        self.assertEqual(wire.sent, [])
        self.assertEqual(built.state()["services"][0]["problem"], "no-aac-decoder")

    def test_dab_plus_as_pcm_with_a_decoder(self):
        with samples.fake_library():
            built, wire = station({"multicast": True, "format": "pcm"}, send_all=True, library=object())
            feed(built, samples.dab_plus_eti(150))
            built.close()
        self.assertEqual(self.media(wire)[0][0][1], multicast.PT_L16)

    def test_sdp_and_announcements(self):
        with tempfile.TemporaryDirectory() as folder:
            built, wire = station({"multicast": True, "announce": True}, send_all=True, sdp_folder=folder)
            feed(built, samples.mp2_eti(150))
            written = list(Path(folder).glob("*.sdp"))
            self.assertEqual(len(written), 1)
            text = written[0].read_text()
            self.assertIn("c=IN IP4 239.69.10.1/1", text)
            self.assertIn("m=audio 5004 RTP/AVP 14", text)
            said = [d for d, t in wire.sent if t == (multicast.SAP_GROUP, multicast.SAP_PORT)]
            self.assertEqual(said[0][0], 0x20)
            self.assertIn(b"application/sdp\0v=0", said[0])
            built.close()
            self.assertEqual(wire.sent[-1][0][0], 0x24)  # taken back
            self.assertEqual(list(Path(folder).glob("*.sdp")), [])

    def test_a_label_cannot_add_lines_to_the_description(self):
        text = multicast.description("a\r\nm=x", "239.1.1.1", 5004, 1, "192.0.2.1", "coded", "dab", 48000, 2)
        self.assertEqual(text.count("\nm="), 1)


class StateTest(unittest.TestCase):
    def test_edi_counts_and_labels(self):
        built, _ = station({"read_labels": True})
        for n in range(150):
            built.piece(dab.af(n))
        state = built.state()
        self.assertEqual((state["status"], state["counts"]["af_packets"], state["frames"]), ("receiving", 150, 150))
        self.assertFalse(state["services"][0]["sending"])

    def test_labels_are_read_without_sending(self):
        built, wire = station({"read_labels": True})
        feed(built, samples.dab_plus_eti(150))
        self.assertEqual(built.state()["services"][0]["text"], samples.LABEL)
        self.assertEqual(wire.sent, [])


class EtiInputTest(unittest.TestCase):
    def test_eti_is_received_too(self):
        built, _ = station()
        feed(built, samples.mp2_eti(100))
        self.assertEqual((built.state()["input"], built.state()["frames"]), ("eti", 100))


class PageTest(unittest.TestCase):
    def setUp(self):
        self.built, self.wire = station()
        feed(self.built, samples.mp2_eti(150))

    def serve(self, **more):
        server = webpage.serve(self.built, "127.0.0.1:0", **more)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def get(self, url, headers=None, data=None):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data, headers or {}), timeout=5) as answer:
                return answer.status, answer.read()
        except urllib.error.HTTPError as error:
            with error:
                return error.code, error.read()

    def post(self, base, change, **headers):
        sent = {"Content-Type": "application/json", "X-SYNWAVE": "1", **headers}
        return self.get(base + "/switch", sent, json.dumps(change).encode())[0]

    def test_page_and_state(self):
        base = self.serve()
        self.assertIn(b"/app.js", self.get(base + "/")[1])
        state = json.loads(self.get(base + "/state.json")[1])
        self.assertEqual(state["services"][0]["codec"], "dab")
        self.assertEqual(self.get(base + "/nothing")[0], 404)
        self.assertEqual(self.get(base + "/", {"Host": "evil.example"})[0], 403)

    def test_eight_languages_with_the_same_texts(self):
        self.assertEqual(set(webpage.TEXTS), set(webpage.LANGUAGES))
        self.assertTrue(all(all(t.values()) for t in webpage.TEXTS.values()))

    def test_read_only_as_made(self):
        base = self.serve()
        self.assertEqual(self.post(base, {"name": "multicast", "value": True}), 403)
        self.assertFalse(self.built.settings["multicast"])

    def test_switches_with_control(self):
        base = self.serve(control=True)
        sid = self.built.state()["services"][0]["sid"]
        self.assertEqual(self.post(base, {"name": "multicast", "value": True}), 200)
        self.assertEqual(self.post(base, {"name": "send", "value": True, "sid": sid}), 200)
        self.assertTrue(self.built.state()["services"][0]["sending"])
        self.assertEqual(self.post(base, {"name": "send", "value": False, "sid": sid}), 200)
        self.assertFalse(self.built.state()["services"][0]["sending"])
        for wrong in ({"name": "ttl", "value": 9}, {"name": "send", "value": "x", "sid": sid},
                      {"name": "send", "value": True, "sid": "FFFF"}):
            self.assertEqual(self.post(base, wrong), 400, wrong)
        self.assertEqual(self.post(base, {"name": "announce", "value": True}, Origin="http://evil.example"), 403)
        self.assertEqual(self.post(base, {"name": "announce", "value": True}, **{"X-SYNWAVE": "0"}), 403)

    def test_password(self):
        base = self.serve(password=b"secret")
        self.assertEqual(self.get(base + "/state.json")[0], 401)
        token = "Basic " + base64.b64encode(b"any:secret").decode()
        self.assertEqual(self.get(base + "/state.json", {"Authorization": token})[0], 200)


if __name__ == "__main__":
    unittest.main()
