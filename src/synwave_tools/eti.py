# =============================================================================
# SYNWAVE - src/synwave_tools/eti.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Analyzer of ETI(NI) streams (ETSI ETS 300 799): a file of consecutive frames of 6144 bytes.

    python -m synwave_tools.eti stream.eti [--json] [--strict] [--extract SUBCHANNEL FILE]

Exit code 0 without errors, 1 with errors (with --strict also with warnings), 2 when the input cannot be read.
"""
from __future__ import annotations

import json
import sys

from synwave_tools.crc import crc16
from synwave_tools.frames import Checker, Frame, Stream, text_report

FRAME_BYTES = 6144
FSYNC = (0x073AB6, 0xF8C549)
NULL_TSTA = 0xFFFFFF
_PADDING = b"\x55" * FRAME_BYTES


class FrameError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def read_frame(data: bytes, tolerant: bool = False) -> tuple[Frame, list[tuple[str, str, str]]]:
    """One frame of 6144 bytes. Returns it with the (severity, code, message) that do not stop it from being read.

    With `tolerant` a wrong synchronisation word or header CRC is one of those and the frame is still read."""
    notes: list[tuple[str, str, str]] = []
    if len(data) != FRAME_BYTES:
        raise FrameError("truncated-frame", "the stream ends inside a frame")
    if int.from_bytes(data[1:4], "big") not in FSYNC:
        if not tolerant:
            raise FrameError("frame-sync", "the frame synchronisation word is wrong")
        notes.append(("error", "frame-sync", "the frame synchronisation word is wrong"))
    ficf, streams = bool(data[5] & 0x80), data[5] & 0x7F
    mode_id = (data[6] >> 3) & 0x03
    words = (data[6] & 0x07) << 8 | data[7]
    header_end = 8 + 4 * streams
    if streams > 64 or data[4] >= 250:
        raise FrameError("frame-header", "the frame count or the number of streams is out of range")
    if crc16(data[4:header_end + 2]) != int.from_bytes(data[header_end + 2:header_end + 4], "big"):
        if not tolerant:
            raise FrameError("header-crc", "the CRC of the header is wrong")
        notes.append(("error", "header-crc", "the CRC of the header is wrong"))
    fic_size = (128 if mode_id == 3 else 96) if ficf else 0
    layout = []
    for at in range(8, header_end, 4):
        first, second = data[at] << 8 | data[at + 1], data[at + 2] << 8 | data[at + 3]
        layout.append((first >> 10, first & 0x3FF, second >> 10, (second & 0x3FF) * 8))
    size = fic_size + sum(item[3] for item in layout)
    start = header_end + 4
    if words != streams + 1 + size // 4 or start + size + 8 > FRAME_BYTES:
        raise FrameError("frame-length", "the frame length does not agree with its streams")
    if crc16(data[start:start + size]) != int.from_bytes(data[start + size:start + size + 2], "big"):
        notes.append(("error", "data-crc", "the CRC of the main stream data is wrong"))
    if not ficf:
        notes.append(("warning", "no-fic", "the frame has no FIC"))
    tail = start + size + 4  # end of frame: CRC and two reserved bytes
    tsta = int.from_bytes(data[tail + 1:tail + 4], "big")  # ETS 300 799, table C.2: a reserved byte FF comes first
    if data[tail + 4:] != _PADDING[tail + 4:]:
        notes.append(("warning", "padding", "the bytes after the time stamp are not all 0x55"))
    frame = Frame(count=data[4], count_modulus=250, frame_phase=data[6] >> 5, mode_id=mode_id, stat=data[0],
                  fic=bytes(data[start:start + fic_size]), tsta=None if tsta == NULL_TSTA else tsta,
                  mnsc=int.from_bytes(data[header_end:header_end + 2], "big"), sync=int.from_bytes(data[1:4], "big"))
    at = start + fic_size
    for scid, sad, tpl, length in layout:
        frame.streams.append(Stream(scid, sad, tpl, bytes(data[at:at + length])))
        at += length
    return frame, notes


def run(source, checker: Checker, extract: int | None = None, out=None, limit: int | None = None,
        tolerant: bool = False) -> None:
    """Feeds the frames of a binary stream to `checker`, at most `limit` of them.

    The number of frames found, read or not, is left in `checker.read_count`."""
    number = 0
    last_sync = None
    while limit is None or number < limit:
        data = source.read(FRAME_BYTES)
        if not data:
            break
        try:
            frame, notes = read_frame(data, tolerant)
        except FrameError as error:
            checker.issues.add("error", error.code, str(error), number)
            checker.gap()
            last_sync = None
        else:
            sync = data[1]
            if sync == last_sync:
                checker.issues.add("error", "sync-alternation", "the synchronisation word does not alternate", number)
            last_sync = sync
            for severity, code, message in notes:
                checker.issues.add(severity, code, message, number)
            checker.feed(frame)
            if out is not None:
                for stream in frame.streams:
                    if stream.scid == extract:
                        out.write(stream.data)
        number += 1
    checker.read_count = number


def analyse(source, extract: int | None = None, out=None) -> dict:
    """Report of a binary stream. The bytes of one sub-channel go to `out` when `extract` names it."""
    checker = Checker()
    run(source, checker, extract, out)
    return checker.report("eti", {"transport": {"frames_in_file": checker.read_count,
                                                "frames_rejected": checker.read_count - checker.frames}})


def finish(report: dict, as_json: bool, strict: bool) -> int:
    print(json.dumps(report, indent=2) if as_json else text_report(report))
    return 1 if report["errors"] or (strict and report["warnings"]) else 0


def main(arguments: list[str] | None = None) -> int:
    import argparse  # only here: the inspector uses this module and does not always need it

    parser = argparse.ArgumentParser(prog="python -m synwave_tools.eti", description="Analyse an ETI(NI) stream.")
    parser.add_argument("stream", help="file of 6144-byte frames, or - for standard input")
    parser.add_argument("--json", action="store_true", help="machine readable report")
    parser.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    parser.add_argument("--extract", nargs=2, metavar=("SUBCHANNEL", "FILE"), help="write the bytes of one sub-channel")
    options = parser.parse_args(arguments)
    try:
        ident = int(options.extract[0]) if options.extract else None
        out = open(options.extract[1], "wb") if options.extract else None
        try:
            if options.stream == "-":
                report = analyse(sys.stdin.buffer, ident, out)
            else:
                with open(options.stream, "rb") as source:
                    report = analyse(source, ident, out)
        finally:
            if out is not None:
                out.close()
    except (OSError, ValueError) as error:
        print(f"ETI=ERROR {error}")
        return 2
    return finish(report, options.json, options.strict)


if __name__ == "__main__":
    sys.exit(main())
