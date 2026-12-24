#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/chain_check.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The chain encoder, multiplexer, ETI and EDI, analyzer, DAB+ reader, compared byte by byte. Simulated data, no radio.

    python tools/chain_check.py prepare DIR    # writes the settings of synwave-encoderd and synwave-muxd and a picture
    (run synwave-encoderd with DIR/encoderd.conf and DIR/short.conf, then synwave-muxd with DIR/muxd.conf)
    python tools/chain_check.py verify DIR

DIR/multiplex.conf is the example of SYNWAVE-MUX. The workflow `Chain` runs all the steps.
"""
from __future__ import annotations

import io
import struct
import sys
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from synwave_tools import decoder, edi  # noqa: E402

FRAMES = 250  # six seconds
SUB_CHANNEL, BITRATE = 1, 64
ARTIST, TITLE = "Simulated artist", "Simulated title"
LABEL = f"{ARTIST} - {TITLE}"
SHORT_LABEL = "Simulated data, short X-PAD"


def picture() -> bytes:
    """A small PNG made here: 48 by 32 grey dots."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + bytes((x * 7 + y * 13) % 256 for x in range(48)) for y in range(32))
    head = struct.pack(">IIBBBBB", 48, 32, 8, 0, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", head) + chunk(b"IDAT", zlib.compress(rows, 0)) + chunk(b"IEND", b"")


def prepare(folder: Path) -> None:
    (folder / "slides").mkdir(parents=True, exist_ok=True)
    (folder / "slides" / "chain.png").write_bytes(picture())
    encoder = ["source = silence", f"bitrate_kbps = {BITRATE}", f"subchannel_id = {SUB_CHANNEL}", "pace = fast",
               f"max_frames = {FRAMES}"]
    settings = {
        "encoderd.conf": encoder + ["pad_file = pad.conf", "slides_dir = slides", "superframe_file = out.dabp"],
        "short.conf": encoder + ["pad_file = short_pad.conf", "superframe_file = short.dabp"],
        "pad.conf": ["xpad = variable", "subfield_bytes = 32", "charset = utf8", "dl_plus = true", "item_running = true",
                     f"text = {LABEL}", f"tag = 4 0 {len(ARTIST) - 1}",
                     f"tag = 1 {LABEL.index(TITLE)} {len(TITLE) - 1}"],
        "short_pad.conf": ["xpad = short", "charset = ebu", f"text = {SHORT_LABEL}"],
        "muxd.conf": ["multiplex_file = multiplex.conf", f"input.{SUB_CHANNEL} = file:out.dabp", "eti_file = out.eti",
                      "edi_file = out.edi", "pace = fast", f"max_frames = {FRAMES}", "time_stamps = on"],
    }
    for name, lines in settings.items():
        (folder / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def verify(folder: Path) -> list[str]:
    wrong: list[str] = []

    def expect(what: str, got, wanted) -> None:
        if got != wanted:
            wrong.append(f"{what}: {str(got)[:200]!r} instead of {str(wanted)[:200]!r}")

    sent = (folder / "out.dabp").read_bytes()
    expect("bytes made by the encoder", len(sent), FRAMES * BITRATE * 3)
    with open(folder / "out.eti", "rb") as source:
        from_eti, bitrate, transport = decoder.subchannel_of_eti(source, SUB_CHANNEL)
    expect("ETI analyzer errors", transport["errors"], 0)
    expect("bit rate in ETI", bitrate, BITRATE)
    expect("sub-channel bytes through ETI are those of the encoder", from_eti == sent, True)
    taken = io.BytesIO()
    analyzer = edi.Analyzer(SUB_CHANNEL, taken)
    for piece in edi.split((folder / "out.edi").read_bytes()):
        analyzer.feed(piece)
    expect("EDI analyzer errors", analyzer.report()["errors"], 0)
    expect("sub-channel bytes through EDI are those of the encoder", taken.getvalue() == sent, True)

    report, units, pads = decoder.decode(from_eti, bitrate)
    decoder.write_files(folder / "decoded", report, units, pads)
    print(decoder.text_report(report))
    expect("DAB+ reader", (report["result"], report["errors"], report["warnings"]), ("PASS", 0, 0))
    expect("super frames", report["counts"]["superframes"], FRAMES // 5)
    expect("access units", len(units), FRAMES // 5 * 6)
    labels = [(label["text"], [(tag["name"], tag["text"]) for tag in label["tags"]]) for label in pads.labels]
    expect("dynamic label and DL Plus", labels, [(LABEL, [("ITEM.ARTIST", ARTIST), ("ITEM.TITLE", TITLE)])])
    expect("slideshow pictures", [(slide["name"], slide["data"] == picture()) for slide in pads.slides],
           [("chain.png", True)])

    report, units, pads = decoder.decode((folder / "short.dabp").read_bytes(), BITRATE)
    print(decoder.text_report(report))
    expect("short X-PAD", (report["result"], [label["text"] for label in pads.labels]), ("PASS", [SHORT_LABEL]))
    return wrong


def main(arguments: list[str]) -> int:
    if len(arguments) != 2 or arguments[0] not in ("prepare", "verify"):
        print("usage: chain_check.py prepare|verify DIR", file=sys.stderr)
        return 2
    folder = Path(arguments[1])
    if arguments[0] == "prepare":
        prepare(folder)
        return 0
    wrong = verify(folder)
    for problem in wrong:
        print(f"CHAIN=FAIL {problem}")
    if not wrong:
        print("CHAIN=PASS")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
