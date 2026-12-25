# =============================================================================
# SYNWAVE - src/synwave_tools/webpage.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The page of a reception, in eight languages: state, services, errors and, when allowed, the switches.

It listens on 127.0.0.1 unless another address is written. What comes from the stream is put in the page as text only.
A change is taken only from the page itself (same origin, JSON and a header a form cannot send), and only with control
switched on. A password (HTTP Basic, any user name) is not encryption."""
from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LANGUAGES = ("en", "es", "de", "fr", "it", "ja", "zh", "pt")
MAX_BODY = 4096

_KEYS = ("title", "waiting", "receiving", "silent", "ensemble", "frames", "services", "service", "codec", "bitrate",
         "text", "picture", "group", "packets", "send", "multicast", "announce", "labels", "format", "coded", "pcm",
         "problems", "none", "read_only", "no_aac", "counters", "send_errors", "language", "simulated")
_TEXTS = {
    "en": ("EDI reception", "Waiting for the stream", "Receiving", "No signal for a while", "Ensemble", "Frames",
           "Services", "Service", "Codec", "Bit rate", "Label", "Picture", "Multicast group", "Packets", "Send",
           "Multicast sending", "Announce (SAP)", "Read all labels", "Format", "As received", "PCM L16",
           "Problems", "None", "Read only", "No AAC decoder here (libfaad2)", "Transport counters", "Sending errors",
           "Language", "Data stream only: it says nothing about radio signals or hardware."),
    "es": ("Recepción EDI", "Esperando el flujo", "Recibiendo", "Sin señal desde hace un rato", "Múltiplex", "Tramas",
           "Servicios", "Servicio", "Códec", "Tasa de bits", "Texto", "Imagen", "Grupo multicast", "Paquetes", "Enviar",
           "Envío multicast", "Anunciar (SAP)", "Leer todos los textos", "Formato", "Como llega", "PCM L16",
           "Problemas", "Ninguno", "Solo lectura", "No hay decodificador AAC (libfaad2)", "Contadores de transporte",
           "Errores de envío", "Idioma", "Solo flujo de datos: no dice nada de señales de radio ni de hardware."),
    "de": ("EDI-Empfang", "Warten auf den Datenstrom", "Empfang läuft", "Seit einiger Zeit kein Signal", "Ensemble",
           "Rahmen", "Dienste", "Dienst", "Codec", "Bitrate", "Text", "Bild", "Multicast-Gruppe", "Pakete", "Senden",
           "Multicast-Versand", "Ankündigen (SAP)", "Alle Texte lesen", "Format", "Wie empfangen", "PCM L16",
           "Probleme", "Keine", "Nur lesen", "Kein AAC-Decoder vorhanden (libfaad2)", "Transportzähler",
           "Sendefehler", "Sprache", "Nur ein Datenstrom: keine Aussage über Funksignale oder Hardware."),
    "fr": ("Réception EDI", "En attente du flux", "Réception en cours", "Aucun signal depuis un moment", "Multiplex",
           "Trames", "Services", "Service", "Codec", "Débit", "Texte", "Image", "Groupe multicast", "Paquets",
           "Envoyer", "Envoi multicast", "Annoncer (SAP)", "Lire tous les textes", "Format", "Tel que reçu",
           "PCM L16", "Problèmes", "Aucun", "Lecture seule", "Pas de décodeur AAC (libfaad2)",
           "Compteurs de transport", "Erreurs d'envoi", "Langue",
           "Flux de données seulement : rien sur les signaux radio ni sur le matériel."),
    "it": ("Ricezione EDI", "In attesa del flusso", "Ricezione in corso", "Nessun segnale da un po'", "Multiplex",
           "Trame", "Servizi", "Servizio", "Codec", "Bit rate", "Testo", "Immagine", "Gruppo multicast", "Pacchetti",
           "Invia", "Invio multicast", "Annuncia (SAP)", "Leggi tutti i testi", "Formato", "Come ricevuto",
           "PCM L16", "Problemi", "Nessuno", "Sola lettura", "Nessun decodificatore AAC (libfaad2)",
           "Contatori di trasporto", "Errori di invio", "Lingua",
           "Solo flusso di dati: non dice nulla su segnali radio o hardware."),
    "ja": ("EDI受信", "ストリーム待機中", "受信中", "しばらく信号がありません", "アンサンブル", "フレーム", "サービス一覧",
           "サービス", "コーデック", "ビットレート", "テキスト", "画像", "マルチキャストグループ", "パケット", "送信",
           "マルチキャスト送信", "告知 (SAP)", "全テキストを読む", "形式", "受信したまま", "PCM L16", "問題", "なし",
           "読み取り専用", "AACデコーダーがありません (libfaad2)", "トランスポートカウンター", "送信エラー", "言語",
           "データストリームのみ。無線信号やハードウェアについては何も示しません。"),
    "zh": ("EDI 接收", "等待数据流", "正在接收", "已有一段时间没有信号", "复用组", "帧", "业务列表", "业务", "编解码器",
           "比特率", "文字", "图片", "组播组", "数据包", "发送", "组播发送", "通告 (SAP)", "读取全部文字", "格式",
           "原样", "PCM L16", "问题", "无", "只读", "没有 AAC 解码器 (libfaad2)", "传输计数器", "发送错误", "语言",
           "仅为数据流：与无线电信号或硬件无关。"),
    "pt": ("Receção EDI", "A aguardar o fluxo", "A receber", "Sem sinal há algum tempo", "Multiplex", "Tramas",
           "Serviços", "Serviço", "Codec", "Débito", "Texto", "Imagem", "Grupo multicast", "Pacotes", "Enviar",
           "Envio multicast", "Anunciar (SAP)", "Ler todos os textos", "Formato", "Tal como chega", "PCM L16",
           "Problemas", "Nenhum", "Só leitura", "Não há descodificador AAC (libfaad2)", "Contadores de transporte",
           "Erros de envio", "Idioma", "Apenas fluxo de dados: nada diz sobre sinais de rádio ou hardware."),
}
TEXTS = {language: dict(zip(_KEYS, values, strict=True)) for language, values in _TEXTS.items()}
NAMES = {"en": "English", "es": "Español", "de": "Deutsch", "fr": "Français", "it": "Italiano", "ja": "日本語",
         "zh": "中文", "pt": "Português"}

PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>SYNWAVE - EDI</title><link rel="stylesheet" href="/app.css"></head>
<body><header><h1 id="title">EDI</h1><span id="status"></span><label><span data-t="language"></span>
<select id="language"></select></label></header>
<main><p id="ensemble"></p><p id="switches"></p><table><thead><tr><th data-t="service"></th><th data-t="codec"></th>
<th data-t="bitrate"></th><th data-t="text"></th><th data-t="picture"></th><th data-t="group"></th>
<th data-t="packets"></th><th data-t="send"></th></tr></thead><tbody id="services"></tbody></table>
<h2 data-t="counters"></h2><p id="counters"></p><h2 data-t="problems"></h2><ul id="problems"></ul></main>
<footer data-t="simulated"></footer><script src="/app.js"></script></body></html>
"""

STYLE = """body{margin:0;font:15px system-ui,sans-serif;background:#0b0b0d;color:#e8e8ea}
header{display:flex;gap:1em;align-items:center;padding:.6em 1em;border-bottom:3px solid #d0021b;flex-wrap:wrap}
h1{font-size:1.2em;margin:0;color:#fff}h2{font-size:1em;color:#c0c4cc}header label{margin-left:auto}
main{padding:1em}table{border-collapse:collapse;width:100%}th,td{text-align:left;padding:.35em .6em;
border-bottom:1px solid #33363d}th{color:#c0c4cc;font-weight:600}img{max-width:120px;max-height:90px}
.receiving{color:#fff}.silent,.waiting,.error{color:#ff5a66}footer{padding:1em;color:#9a9ea6}
select,input{background:#17181c;color:#e8e8ea;border:1px solid #55585f}#switches label{margin-right:1.2em}
"""

SCRIPT = """'use strict';
const $ = id => document.getElementById(id);
let texts = {}, language = 'en', config = null, shown = '';
function make(tag, text, parent) {
  const e = document.createElement(tag);
  if (text !== null && text !== undefined) e.textContent = text;
  if (parent) parent.appendChild(e);
  return e;
}
function choose(code) {
  language = config.texts[code] ? code : 'en';
  texts = config.texts[language];
  document.documentElement.lang = language;
  document.querySelectorAll('[data-t]').forEach(e => { e.textContent = texts[e.dataset.t]; });
  $('title').textContent = texts.title;
  $('language').value = language;
  shown = '';
}
async function change(name, value, sid) {
  await fetch('/switch', {method: 'POST', headers: {'Content-Type': 'application/json', 'X-SYNWAVE': '1'},
                          body: JSON.stringify(sid ? {name, value, sid} : {name, value})});
  shown = '';
  refresh();
}
function box(parent, checked, name, sid) {
  const input = make('input', null, parent);
  input.type = 'checkbox';
  input.checked = checked;
  input.disabled = !config.control;
  input.addEventListener('change', () => change(name, input.checked, sid));
}
function draw(state) {
  $('status').textContent = texts[state.status];
  $('status').className = state.status;
  const e = state.ensemble;
  $('ensemble').textContent = texts.ensemble + ': ' + (e.label || '-') + (e.eid === null ? '' :
    ' (' + e.eid.toString(16).toUpperCase() + ')') + '   ' + texts.frames + ': ' + state.frames;
  $('counters').textContent = Object.entries(state.counts).map(([k, v]) => k + ' ' + v).join(', ') +
    '   ' + texts.send_errors + ': ' + state.send_errors;
  const key = JSON.stringify([state.switches, state.services.map(s => [s.sid, s.label, s.codec, s.bitrate_kbps,
    s.text, s.picture, s.address, s.selected, s.sending, s.problem])]);
  if (key !== shown) {   // the table is made again only when something in it changes
    shown = key;
    const top = $('switches');
    top.textContent = '';
    for (const [name, label] of [['multicast', 'multicast'], ['announce', 'announce'], ['read_labels', 'labels']]) {
      const holder = make('label', null, top);
      box(holder, state.switches[name], name);
      make('span', ' ' + texts[label], holder);
    }
    const holder = make('label', texts.format + ' ', top);
    const select = make('select', null, holder);
    for (const value of ['coded', 'pcm']) make('option', texts[value], select).value = value;
    select.value = state.switches.format;
    select.disabled = !config.control;
    select.addEventListener('change', () => change('format', select.value));
    if (!config.control) make('em', texts.read_only, top);
    const body = $('services');
    body.textContent = '';
    for (const s of state.services) {
      const row = make('tr', null, body);
      make('td', (s.label || '-') + ' [' + s.sid + ']', row);
      make('td', s.codec ? (s.codec === 'dab' ? 'DAB' : 'DAB+') : '-', row);
      make('td', s.bitrate_kbps ? s.bitrate_kbps + ' kbit/s' : '-', row);
      make('td', s.problem === 'no-aac-decoder' ? texts.no_aac : (s.text || ''), row).className = s.problem ? 'error' : '';
      const picture = make('td', null, row);
      if (s.picture) make('img', null, picture).src = '/slide/' + s.sid + '?' + Date.now();
      make('td', s.address || '-', row);
      make('td', '', row).id = 'packets-' + s.sid;
      if (s.codec) box(make('td', null, row), s.selected, 'send', s.sid); else make('td', '-', row);
    }
  }
  for (const s of state.services) {
    const cell = $('packets-' + s.sid);
    if (cell) cell.textContent = s.sending ? s.packets : '-';
  }
  const list = $('problems');
  list.textContent = '';
  for (const i of state.issues) make('li', i.severity + ' ' + i.code + ' x' + i.count + ': ' + i.message, list);
  if (!state.issues.length) make('li', texts.none, list);
}
async function refresh() {
  try {
    draw(await (await fetch('/state.json', {cache: 'no-store'})).json());
  } catch (error) {
    $('status').textContent = texts.silent;
    $('status').className = 'silent';
  }
}
(async () => {
  config = await (await fetch('/config.json')).json();
  const select = $('language');
  for (const [code, name] of Object.entries(config.names)) make('option', name, select).value = code;
  select.addEventListener('change', () => { localStorage.setItem('language', select.value); choose(select.value); refresh(); });
  choose(localStorage.getItem('language') || navigator.language.slice(0, 2));
  await refresh();
  setInterval(refresh, 1000);
})();
"""

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                                       "connect-src 'self'; base-uri 'none'; form-action 'none'"}


def _host_is_an_address(host: str) -> bool:
    """A name other than localhost in Host could be a web page that points its own name here (DNS rebinding)."""
    name = host.rsplit(":", 1)[0] if host.count(":") == 1 or host.startswith("[") else host
    if name == "localhost":
        return True
    try:
        ipaddress.ip_address(name.strip("[]"))
        return True
    except ValueError:
        return False


def make_handler(station, password: bytes | None, control: bool):
    class Handler(BaseHTTPRequestHandler):
        server_version = "SYNWAVE"
        sys_version = ""
        timeout = 10

        def log_message(self, *arguments) -> None:
            pass

        def answer(self, status: int, body: bytes = b"", kind: str = "text/plain; charset=utf-8", extra=()) -> None:
            self.send_response(status)
            for name, value in [*_HEADERS.items(), ("Content-Type", kind), ("Content-Length", str(len(body))), *extra]:
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def allowed(self) -> bool:
            if not _host_is_an_address(self.headers.get("Host", "")):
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
            self.answer(401, extra=[("WWW-Authenticate", 'Basic realm="reception"')])
            return False

        def do_GET(self) -> None:
            if not self.allowed():
                return
            path = self.path.partition("?")[0]
            pages = {"/": (PAGE, "text/html"), "/app.css": (STYLE, "text/css"), "/app.js": (SCRIPT, "text/javascript")}
            if path in pages:
                body, kind = pages[path]
                self.answer(200, body.encode("utf-8"), f"{kind}; charset=utf-8")
            elif path == "/config.json":
                self.json({"texts": TEXTS, "names": NAMES, "control": control})
            elif path == "/state.json":
                self.json(station.state())
            elif path.startswith("/slide/"):
                data = station.slide(path[7:])
                kind = ("image/jpeg" if data and data[:3] == b"\xff\xd8\xff" else
                        "image/png" if data and data[:8] == b"\x89PNG\r\n\x1a\n" else None)
                if kind:
                    self.answer(200, data, kind)
                else:
                    self.answer(404)
            else:
                self.answer(404)

        def json(self, value) -> None:
            self.answer(200, json.dumps(value).encode("utf-8"), "application/json")

        def do_POST(self) -> None:
            if not self.allowed():
                return
            origin = self.headers.get("Origin")
            if (not control or self.headers.get("X-SYNWAVE") != "1"
                    or self.headers.get("Content-Type", "").partition(";")[0] != "application/json"
                    or origin is not None and origin.partition("://")[2] != self.headers.get("Host")):
                self.answer(403)
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
                if self.path != "/switch" or not 0 < length <= MAX_BODY:
                    raise ValueError("not a change")
                change = json.loads(self.rfile.read(length))
                if not isinstance(change, dict) or not isinstance(change.get("name"), str):
                    raise ValueError("not a change")
                station.switch(change["name"], change.get("value"), change.get("sid"))
            except (ValueError, TypeError, OSError):
                self.answer(400, b"the change was not taken")
                return
            self.json({"ok": True})

    return Handler


def serve(station, address: str, password: bytes | None = None, control: bool = False) -> ThreadingHTTPServer:
    """Starts the page in its own thread. Without an address before the colon it is local."""
    host, _, port = address.rpartition(":")
    if not port.isdigit():
        raise ValueError(f"not ADDRESS:PORT: {address}")
    server = ThreadingHTTPServer((host or "127.0.0.1", int(port)), make_handler(station, password, control))
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
