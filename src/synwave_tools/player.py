# =============================================================================
# SYNWAVE - src/synwave_tools/player.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""A simple graphical player for ETI(NI) and EDI streams (no radio): a page in eight languages with the services, a play
button, the dynamic label, the picture and the level.

    python -m synwave_tools.player stream.eti [--web 127.0.0.1:8081] [--password-file FILE]
    python -m synwave_tools.player udp://127.0.0.1:12000

It is a command of its own: nothing else starts it. It listens on 127.0.0.1 unless another address is written. The sound is
decoded only while somebody listens, and the browser plays it: no sound library is needed here. It is decoded by `synwave-rx`
(the native receiver) when the computer has it, else in Python (`--decoder` chooses). A file is played from its
start at its own speed; a network input and standard input (live, for example from a demodulator) have one listener at a
time. A password (HTTP Basic) is not encryption.
"""
from __future__ import annotations

import argparse
import base64
import hmac
import json
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from synwave_tools import aac, edi, native, reception, transport, webpage
from synwave_tools.frames import LABEL_FRAMES, Checker
from synwave_tools.receiver import SELECT_FRAMES, Meter, Receiver, Sound, find, services, sid_text, wav_header

FILE_LISTENERS = 4   # decoders running at once for a file
LEAD_SECONDS = 1.5   # sound sent ahead of the clock, so that the browser does not run dry
NETWORK_SILENCE = 5.0

_KEYS = ("title", "services", "play", "stop", "playing", "stopped", "label", "picture", "level", "no_aac", "busy",
         "failed", "none", "language", "simulated")
_TEXTS = {
    "en": ("Player", "Services", "Play", "Stop", "Playing", "Stopped", "Label", "Picture", "Level",
           "No AAC decoder here (libfaad2)", "Another listener is playing", "It cannot be played", "No audio service",
           "Language", "Data stream only: it says nothing about radio signals or hardware."),
    "es": ("Reproductor", "Servicios", "Reproducir", "Parar", "Reproduciendo", "Parado", "Texto", "Imagen", "Nivel",
           "No hay decodificador AAC (libfaad2)", "Está escuchando otro oyente", "No se puede reproducir",
           "No hay servicios de audio", "Idioma",
           "Solo flujo de datos: no dice nada de señales de radio ni de hardware."),
    "de": ("Wiedergabe", "Dienste", "Abspielen", "Anhalten", "Läuft", "Angehalten", "Text", "Bild", "Pegel",
           "Kein AAC-Decoder vorhanden (libfaad2)", "Ein anderer Hörer spielt gerade", "Kann nicht abgespielt werden",
           "Kein Audiodienst", "Sprache", "Nur ein Datenstrom: keine Aussage über Funksignale oder Hardware."),
    "fr": ("Lecteur", "Services", "Lire", "Arrêter", "Lecture en cours", "Arrêté", "Texte", "Image", "Niveau",
           "Pas de décodeur AAC (libfaad2)", "Un autre auditeur écoute", "Lecture impossible", "Aucun service audio",
           "Langue", "Flux de données seulement : rien sur les signaux radio ni sur le matériel."),
    "it": ("Lettore", "Servizi", "Ascolta", "Ferma", "In riproduzione", "Fermo", "Testo", "Immagine", "Livello",
           "Nessun decodificatore AAC (libfaad2)", "Sta ascoltando un altro utente", "Impossibile riprodurre",
           "Nessun servizio audio", "Lingua", "Solo flusso di dati: non dice nulla su segnali radio o hardware."),
    "ja": ("プレーヤー", "サービス一覧", "再生", "停止", "再生中", "停止中", "テキスト", "画像", "レベル",
           "AACデコーダーがありません (libfaad2)", "別のリスナーが再生中です", "再生できません", "音声サービスがありません",
           "言語", "データストリームのみ。無線信号やハードウェアについては何も示しません。"),
    "zh": ("播放器", "业务列表", "播放", "停止", "正在播放", "已停止", "文字", "图片", "电平",
           "没有 AAC 解码器 (libfaad2)", "另一位听众正在播放", "无法播放", "没有音频业务", "语言",
           "仅为数据流：与无线电信号或硬件无关。"),
    "pt": ("Leitor", "Serviços", "Reproduzir", "Parar", "A reproduzir", "Parado", "Texto", "Imagem", "Nível",
           "Não há descodificador AAC (libfaad2)", "Outro ouvinte está a reproduzir", "Não é possível reproduzir",
           "Não há serviços de áudio", "Idioma", "Apenas fluxo de dados: nada diz sobre sinais de rádio ou hardware."),
}
TEXTS = {language: dict(zip(_KEYS, values, strict=True)) for language, values in _TEXTS.items()}

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>SYNWAVE - Player</title><link rel="stylesheet" href="/app.css"></head>
<body><header><h1 data-t="title"></h1><span id="status"></span><label><span data-t="language"></span>
<select id="language"></select></label></header>
<main><p id="ensemble"></p><h2 data-t="services"></h2><ul id="services"></ul>
<section id="now"><h2 id="name"></h2><p><span data-t="label"></span>: <strong id="label"></strong></p>
<p><span data-t="level"></span>: <meter id="level" min="-60" max="0" low="-30" value="-60"></meter></p>
<img id="picture" alt="" hidden><p><button id="stop" data-t="stop"></button></p></section>
<audio id="audio" preload="none"></audio></main>
<footer data-t="simulated"></footer><script src="/app.js"></script></body></html>
"""

STYLE = webpage.STYLE + """ul{list-style:none;padding:0}li{padding:.4em 0;border-bottom:1px solid #33363d}
button{background:#d0021b;color:#fff;border:0;border-radius:4px;padding:.4em 1em;margin-right:1em;cursor:pointer}
meter{width:20em;max-width:80%}#picture{max-width:320px;max-height:240px}
"""

SCRIPT = """'use strict';
const $ = id => document.getElementById(id);
let config = null, texts = {}, sid = null, status = 'stopped', picture = 0;
function make(tag, text, parent) {
  const e = document.createElement(tag);
  if (text !== null && text !== undefined) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}
function choose(code) {
  const language = config.texts[code] ? code : 'en';
  texts = config.texts[language];
  document.documentElement.lang = language;
  document.querySelectorAll('[data-t]').forEach(e => { e.textContent = texts[e.dataset.t]; });
  $('language').value = language;
  $('status').textContent = texts[status];
}
function say(what) {
  status = what;
  $('status').textContent = texts[what];
  $('status').className = what === 'playing' || what === 'stopped' ? 'receiving' : 'error';
}
function stop() {
  sid = null;
  $('audio').pause();
  $('audio').removeAttribute('src');
  $('audio').load();
  say('stopped');
}
function play(service) {
  stop();
  sid = service.sid;
  $('name').textContent = service.label || service.sid;
  $('label').textContent = '';
  picture = 0;
  $('picture').hidden = true;
  $('audio').src = '/audio.wav?service=' + encodeURIComponent(service.sid) + '&t=' + Date.now();
  $('audio').play().then(() => say('playing'), () => { if (sid) refresh(true); });
}
async function refresh(failed) {
  if (!sid) return;
  const now = await (await fetch('/now.json', {cache: 'no-store'})).json();
  if (now.sid !== sid) { if (failed === true) say(now.busy ? 'busy' : 'failed'); return; }
  $('label').textContent = now.label || '';
  $('level').value = Math.max(...(now.peak_dbfs || [-60]));
  if (now.error) say(now.error);
  if (now.pictures !== picture) {
    picture = now.pictures;
    $('picture').src = '/slide?' + picture + '-' + Date.now();
    $('picture').hidden = false;
  }
}
(async () => {
  config = await (await fetch('/config.json')).json();
  const select = $('language');
  for (const [code, name] of Object.entries(config.names)) make('option', name, select).value = code;
  select.addEventListener('change', () => { localStorage.setItem('language', select.value); choose(select.value); });
  choose(localStorage.getItem('language') || navigator.language.slice(0, 2));
  $('stop').addEventListener('click', stop);
  $('audio').addEventListener('error', () => { if (sid) refresh(true); });
  $('audio').addEventListener('ended', () => say('stopped'));
  const found = await (await fetch('/services.json')).json();
  $('ensemble').textContent = found.ensemble || '';
  for (const s of found.services) {
    const row = make('li', null, $('services'));
    const button = make('button', texts.play, row);
    button.dataset.t = 'play';
    button.disabled = !s.playable;
    button.addEventListener('click', () => play(s));
    make('span', (s.label || '-') + ' [' + s.sid + '] ' + (s.codec === 'dab' ? 'DAB' : 'DAB+') +
         (s.bitrate_kbps ? ' ' + s.bitrate_kbps + ' kbit/s' : ''), row);
    if (!s.playable) { const why = make('em', ' ' + texts.no_aac, row); why.dataset.t = 'no_aac'; }
  }
  if (!found.services.length) make('li', texts.none, $('services')).dataset.t = 'none';
  setInterval(refresh, 500);
})();
"""

_HEADERS = {**webpage._HEADERS, "Content-Security-Policy": webpage._HEADERS["Content-Security-Policy"]
            + "; media-src 'self'"}


class _Enough(Exception):
    """Stops the reading of the source: what was wanted from it has been had."""


class _Station:
    """What `reception.receive` needs: it takes the pieces of the stream and hands on each logical frame."""

    def __init__(self, on_frame) -> None:
        self.lock = threading.RLock()
        self.checker = Checker()
        self.analyzer = None
        self.on_frame = on_frame
        self.kind: str | None = None

    def piece(self, data: bytes) -> None:
        self.kind = "edi"
        if self.analyzer is None:
            self.analyzer = edi.Analyzer(checker=self.checker, on_frame=self.on_frame)
        self.analyzer.feed(data)

    def use_eti(self) -> None:
        self.kind = "eti"

    def frame(self, frame) -> None:
        self.on_frame(frame)


class _Network(Sound):
    """The sound of a receiver as an endless WAV into an HTTP answer, never far ahead of the clock."""

    def __init__(self, start, level) -> None:
        super().__init__("-", None, lambda text: None)
        self.start, self.level = start, level
        self.began = 0.0

    def _open(self, rate: int, channels: int) -> None:
        self.stream = self.start()
        self.stream.write(wav_header(rate, channels))
        self.began = time.monotonic()

    def write(self, data: bytes, rate: int, channels: int) -> None:
        super().write(data, rate, channels)
        if data:
            meter = Meter()
            meter.add(data, *self.form)
            self.level(meter.levels()["peak_dbfs"])
        ahead = self.samples / self.form[0] - (time.monotonic() - self.began)
        if ahead > LEAD_SECONDS:
            time.sleep(ahead - LEAD_SECONDS)


class Player:
    """The source, the services of it and what the one who listens is hearing."""

    def __init__(self, source: str, library=None, program: str | None = None) -> None:
        """`program` is the file of synwave-rx that decodes; without it the sound is decoded in Python."""
        self.source, self.library, self.program = source, library, program
        self.kind: str | None = None  # "edi" or "eti", known once the services have been listed
        # Standard input is received live: it is opened once, never closed or played again, and read from where it is.
        self.live = transport.open_source(source) if source == "-" else None
        self.is_file = "://" not in source and self.live is None
        self.slots = threading.Semaphore(FILE_LISTENERS if self.is_file else 1)
        self.lock = threading.Lock()
        self.current: dict = {}
        self.picture: bytes | None = None

    def _read(self, on_frame) -> Checker:
        station = _Station(lambda frame: on_frame(station.checker, frame))
        source = self.live or transport.open_source(self.source, NETWORK_SILENCE)
        try:
            reception.receive(station, source)
        except _Enough:
            pass
        finally:
            if source is not self.live:
                source.close()
            self.kind = station.kind or self.kind
        return station.checker

    def services(self) -> dict:
        frames = 0

        def until_listed(checker: Checker, frame) -> None:
            nonlocal frames
            frames += 1
            table = services(checker.ensemble, checker.streams)
            if frames >= SELECT_FRAMES or (frames >= 2 * LABEL_FRAMES and checker.ensemble.label is not None and table
                                           and all(s["label"] and s["components"] for s in table)):
                raise _Enough

        if not self.slots.acquire(timeout=NETWORK_SILENCE + 1):
            return {"ensemble": None, "services": []}
        try:
            checker = self._read(until_listed)
        finally:
            self.slots.release()
        rows = []
        for service in services(checker.ensemble, checker.streams):
            found = find([service], None)
            if found:
                part = found[1]
                rows.append({"sid": sid_text(service["sid"]), "label": service["label"], "codec": part["codec"],
                             "bitrate_kbps": part["bitrate_kbps"],
                             "playable": part["codec"] == "dab" or self.library is not None})
        return {"ensemble": checker.ensemble.label, "services": rows}

    def play(self, wanted: str, start) -> None:
        """Sends the sound of a service; `start` is called once, before the first sound, and gives the file to write to.
        ValueError when the service cannot be played."""
        state = {"sid": wanted, "label": None, "pictures": 0, "peak_dbfs": None, "error": None}
        if self.program is not None:
            self._play_native(wanted, start, state)
            return

        def level(peaks: list) -> None:
            state["peak_dbfs"] = peaks

        sound = _Network(start, level)
        holder: list[Receiver] = []

        def play(checker: Checker, frame) -> None:
            if not holder:
                holder.append(Receiver(checker, sound, Meter(), lambda text: None, wanted, None, self.library))
                with self.lock:
                    self.current, self.picture = state, None
            receiver = holder[0]
            receiver.frame(frame)
            if receiver.no_aac:
                state["error"] = "no_aac"
                raise ValueError(receiver.no_aac)
            if receiver.reader is not None:
                pads = receiver.reader.out.pads if receiver.codec == "dab" else receiver.reader.pads
                if pads.labels:
                    state["label"] = pads.labels[-1]["text"]
                if len(pads.slides) != state["pictures"]:
                    state["pictures"] = len(pads.slides)
                    self.picture = pads.slides[-1]["data"]

        try:
            self._read(play)
            if holder:
                holder[0].finish()
        finally:
            if holder and holder[0].decoder is not None:
                holder[0].decoder.close()
        if not sound.form:
            state["error"] = state["error"] or "failed"
            raise ValueError("there is no sound of that service")

    def _play_native(self, wanted: str, start, state: dict) -> None:
        def news(name: str, value) -> None:
            if name == "label":
                state["label"] = value
            elif name == "level":
                state["peak_dbfs"] = value
            elif name == "picture":
                self.picture = value
                state["pictures"] += 1
            else:
                state["error"] = "no_aac"

        with self.lock:
            self.current, self.picture = state, None
        source = None if self.is_file else self.live or transport.open_source(self.source, NETWORK_SILENCE)
        try:
            decoding = native.Decoding(self.program, wanted, self.source if source is None else source, self.kind, news)
            try:
                header = decoding.header()
                if len(header) < native.HEADER_BYTES:
                    decoding.finish()
                    state["error"] = state["error"] or "failed"
                    raise ValueError("there is no sound of that service")
                out = start()
                out.write(header)
                channels, rate = int.from_bytes(header[22:24], "little"), int.from_bytes(header[24:28], "little")
                began, sent = time.monotonic(), 0
                for data in decoding.sound():
                    out.write(data)
                    out.flush()
                    sent += len(data)
                    ahead = sent / (2 * channels * rate) - (time.monotonic() - began)
                    if ahead > LEAD_SECONDS:  # never far ahead of the clock
                        time.sleep(ahead - LEAD_SECONDS)
                decoding.finish()
            finally:
                decoding.close()
        finally:
            if source is not None and source is not self.live:
                source.close()

    def now(self) -> dict:
        with self.lock:
            return dict(self.current)


def make_handler(player: Player, password: bytes | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SYNWAVE"
        sys_version = ""
        timeout = 30

        def log_message(self, *arguments) -> None:
            pass

        def headers_of(self, status: int, kind: str, extra=()) -> None:
            self.send_response(status)
            for name, value in [*_HEADERS.items(), ("Content-Type", kind), *extra]:
                self.send_header(name, value)
            self.end_headers()

        def answer(self, status: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8", extra=()) -> None:
            self.headers_of(status, kind, [("Content-Length", str(len(body))), *extra])
            self.wfile.write(body)

        def allowed(self) -> bool:
            if not webpage._host_is_an_address(self.headers.get("Host", "")):
                self.answer(403)
                return False
            if password is None:
                return True
            scheme, _, token = self.headers.get("Authorization", "").partition(" ")
            try:
                given = base64.b64decode(token.strip(), validate=True).partition(b":")[2]
            except ValueError:
                given = b""
            if scheme.lower() == "basic" and hmac.compare_digest(given, password):
                return True
            self.answer(401, extra=[("WWW-Authenticate", 'Basic realm="player"')])
            return False

        def do_GET(self) -> None:
            if not self.allowed():
                return
            path, _, query = self.path.partition("?")
            pages = {"/": (PAGE, "text/html"), "/app.css": (STYLE, "text/css"), "/app.js": (SCRIPT, "text/javascript")}
            try:
                if path in pages:
                    body, kind = pages[path]
                    self.answer(200, body.encode("utf-8"), f"{kind}; charset=utf-8")
                elif path == "/config.json":
                    self.json({"texts": TEXTS, "names": webpage.NAMES})
                elif path == "/services.json":
                    self.json(player.services())
                elif path == "/now.json":
                    self.json(player.now())
                elif path == "/slide":
                    data = player.picture
                    kind = ("image/jpeg" if data and data[:3] == b"\xff\xd8\xff" else
                            "image/png" if data and data[:8] == b"\x89PNG\r\n\x1a\n" else None)
                    self.answer(200, data, kind) if kind else self.answer(404)
                elif path == "/audio.wav":
                    self.audio(urllib.parse.parse_qs(query).get("service", [""])[0])
                else:
                    self.answer(404)
            except ConnectionError:
                self.close_connection = True  # the browser went away

        def audio(self, wanted: str) -> None:
            if not wanted or len(wanted) > 32:
                self.answer(400)
                return
            if not player.slots.acquire(timeout=NETWORK_SILENCE + 1):
                self.answer(503, b"another listener is playing")
                return
            started = False

            def start():
                nonlocal started
                started = True
                self.close_connection = True  # the length is not known: the connection ends with the sound
                self.headers_of(200, "audio/wav")
                return self.wfile

            try:
                player.play(wanted, start)
            except (OSError, ValueError):
                if not started:
                    self.answer(404, b"it cannot be played")
                self.close_connection = True
            finally:
                player.slots.release()

        def json(self, value) -> None:
            self.answer(200, json.dumps(value).encode("utf-8"), "application/json")

    return Handler


def serve(player: Player, address: str, password: bytes | None = None) -> ThreadingHTTPServer:
    """Starts the page in its own thread. Without an address before the colon it is local."""
    host, _, port = address.rpartition(":")
    if not port.isdigit():
        raise ValueError(f"not ADDRESS:PORT: {address}")
    server = ThreadingHTTPServer((host or "127.0.0.1", int(port)), make_handler(player, password))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synwave_tools.player",
                                     description="Listen to the services of a multiplex stream in a browser (no radio).")
    parser.add_argument("input", help="file, - (standard input, received live), udp://[HOST]:PORT, tcp://HOST:PORT or tcp-listen://[HOST]:PORT")
    parser.add_argument("--web", default="127.0.0.1:8081", metavar="ADDRESS:PORT",
                        help="address of the page (default 127.0.0.1:8081: this computer only)")
    parser.add_argument("--password-file", metavar="FILE", help="the page asks for this password (any user name)")
    parser.add_argument("--decoder", choices=("auto", "native", "python"), default="auto",
                        help="who decodes the sound: synwave-rx (native) or this program (python); auto: synwave-rx when there is one")
    options = parser.parse_args(arguments)
    server = None
    try:
        if "://" not in options.input and options.input != "-":
            with open(options.input, "rb"):
                pass
        password = transport.read_password(options.password_file) if options.password_file else None
        program = None if options.decoder == "python" else native.find_program()
        if options.decoder == "native" and program is None:
            raise ValueError("there is no synwave-rx: build it (src/native) or name it in SYNWAVE_RX")
        server = serve(Player(options.input, aac.load(), program), options.web, password)
        host = options.web.rpartition(":")[0] or "127.0.0.1"
        print(f"page at http://{host}:{server.server_address[1]}/ (Ctrl+C ends)", flush=True)
        print(f"the sound is decoded by {program or 'this program'}", flush=True)
        threading.Event().wait()
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError) as error:
        print(f"PLAYER=ERROR {error}", file=sys.stderr)
        return 2
    finally:
        if server is not None:
            server.shutdown()
            server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
