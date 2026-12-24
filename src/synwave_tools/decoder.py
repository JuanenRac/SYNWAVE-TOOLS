# =============================================================================
# SYNWAVE - src/synwave_tools/decoder.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Reader of one DAB+ sub-channel: super frames, access units and programme associated data.

    python -m synwave_tools.decoder subchannel.bin --bitrate 64 [--out DIR] [--json] [--strict]
    python -m synwave_tools.decoder stream.eti --subchannel 1 [--out DIR] [--json] [--strict]

The audio is not decoded: AAC needs the tables of ISO/IEC 14496-3 and MPEG layer II those of ISO/IEC 11172-3, which are
not part of this repository. Exit code 0 without errors, 1 with errors (with --strict also with warnings), 2 when the
input cannot be read.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
from pathlib import Path

from synwave_tools import eti, superframe
from synwave_tools.frames import Issues
from synwave_tools.pad import PadDecoder, data_stream_element

NO_AUDIO = "not decoded: it needs the tables of the ISO audio standards"


def decode(data: bytes, bitrate_kbps: int) -> tuple[dict, list[bytes], PadDecoder]:
    """(report, access units with a right CRC, what the PAD carried) of the bytes of a sub-channel."""
    if bitrate_kbps % 8 or not 8 <= bitrate_kbps <= superframe.MAX_BITRATE:
        raise ValueError("a DAB+ sub-channel is a multiple of 8 kbit/s from 8 to 192")
    logical = 3 * bitrate_kbps
    size = logical * superframe.LOGICAL_FRAMES
    issues, pads, units = Issues(), PadDecoder(), []
    counts = {"superframes": 0, "frames_skipped": 0, "losses_of_synchronisation": 0, "bytes_corrected": 0,
              "words_uncorrectable": 0, "access_units": 0, "access_unit_crc_errors": 0}
    parameters: dict | None = None
    at, locked = 0, False
    while at + size <= len(data):
        block = bytearray(data[at:at + size])
        corrected, failed = superframe.error_correction(block)
        frame = superframe.parse(block)
        if frame is None:
            if locked:
                locked = False
                counts["losses_of_synchronisation"] += 1
                issues.add("error", "superframe-lost", "a super frame has a wrong Fire code or header", at // logical)
                pads.gap()
            counts["frames_skipped"] += 1
            at += logical
            continue
        locked = True
        counts["superframes"] += 1
        counts["bytes_corrected"] += corrected
        counts["words_uncorrectable"] += failed
        if corrected:
            issues.add("warning", "reed-solomon-corrected", "wrong bytes were corrected", at // logical, corrected)
        if failed:
            issues.add("error", "reed-solomon-failed", "a code word has more errors than can be corrected", at // logical,
                       failed)
        if frame.header_problem:
            issues.add("error", "audio-parameters", frame.header_problem, at // logical)
        found = {"dac_rate_hz": frame.dac_rate_hz, "sbr": frame.sbr, "stereo": frame.stereo, "ps": frame.ps,
                 "mpeg_surround": frame.mpeg_surround, "access_units_per_superframe": len(frame.units)}
        if parameters is not None and found != parameters:
            issues.add("warning", "audio-parameters-changed", "the audio parameters change", at // logical)
        parameters = found
        for unit, good in frame.units:
            counts["access_units"] += 1
            if not good:
                counts["access_unit_crc_errors"] += 1
                issues.add("error", "access-unit-crc", "the CRC of an access unit is wrong", at // logical)
                pads.gap()
                continue
            units.append(unit)
            field = data_stream_element(unit)
            if field is not None:
                pads.feed(field)
        at += size
    if not counts["superframes"]:
        issues.add("error", "no-superframe", "no DAB+ super frame was found (another bit rate, or not DAB+)")
    elif counts["frames_skipped"] and not counts["losses_of_synchronisation"]:
        issues.add("info", "late-synchronisation", "the stream does not start with a super frame", 0,
                   counts["frames_skipped"])
    if len(data) % logical:
        issues.add("warning", "partial-frame", "the stream ends inside a logical frame")
    for code, count in pads.errors.items():
        issues.add("warning", code, "programme associated data was thrown away", None, count)
    found_issues = list(issues.found.values())
    errors = sum(1 for issue in found_issues if issue["severity"] == "error")
    warnings = sum(1 for issue in found_issues if issue["severity"] == "warning")
    report = {"result": "FAIL" if errors else "PASS", "errors": errors, "warnings": warnings, "issues": found_issues,
              "bitrate_kbps": bitrate_kbps, "audio": {"decoded": False, "reason": NO_AUDIO, **(parameters or {})},
              "counts": counts,
              "pad": {"fields": pads.fields, "display_cleared": pads.cleared, "labels": pads.labels,
                      "slides": [{**{k: v for k, v in slide.items() if k != "data"},
                                  "sha256": hashlib.sha256(slide["data"]).hexdigest()} for slide in pads.slides]}}
    return report, units, pads


def subchannel_of_eti(stream, ident: int) -> tuple[bytes, int, dict]:
    """(bytes, bit rate, report of the ETI analyzer) of one sub-channel of an ETI(NI) stream."""
    out = io.BytesIO()
    report = eti.analyse(stream, ident, out)
    for row in report["sub_channels"]:
        if row["id"] == ident and row.get("bitrate_kbps"):
            return out.getvalue(), int(row["bitrate_kbps"]), report
    raise ValueError(f"the stream has no sub-channel {ident}")


def printable(text: str) -> str:
    return "".join(c if c.isprintable() else " " for c in text)


def label_lines(labels: list[dict]) -> list[str]:
    out = []
    for label in labels:
        out.append(printable(label["text"]))
        out += [f"    {tag['name']}: {printable(tag['text'])}" for tag in label["tags"]]
    return out


def text_report(report: dict) -> str:
    counts, audio, pad = report["counts"], report["audio"], report["pad"]
    lines = [f"DAB+={report['result']} errors={report['errors']} warnings={report['warnings']}",
             f"{report['bitrate_kbps']} kbit/s, {counts['superframes']} super frames, {counts['access_units']} access units "
             f"({counts['access_unit_crc_errors']} with a wrong CRC), {counts['bytes_corrected']} bytes corrected"]
    if "dac_rate_hz" in audio:
        core = "stereo" if audio["stereo"] else "mono"
        lines.append(f"audio: {audio['dac_rate_hz']} Hz, SBR {'on' if audio['sbr'] else 'off'}, {core} core, "
                     f"PS {'on' if audio['ps'] else 'off'}; sound {audio['reason']}")
    lines.append(f"PAD fields: {pad['fields']}, labels: {len(pad['labels'])}, pictures: {len(pad['slides'])}")
    lines += [f"label: {line}" if not line.startswith(" ") else line for line in label_lines(pad["labels"])]
    lines += [f"picture: {slide['file']} ({slide['bytes']} bytes, name {printable(slide['name'])})" for slide in pad["slides"]]
    lines += [f"{i['severity'].upper()} {i['code']} x{i['count']}: {i['message']}" for i in report["issues"]]
    return "\n".join(lines)


def write_files(folder: Path, report: dict, units: list[bytes], pads: PadDecoder) -> None:
    """access_units.bin (each unit after its length in two bytes), dls.txt, the pictures and report.json."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "access_units.bin", "wb") as out:
        for unit in units:
            out.write(len(unit).to_bytes(2, "big") + unit)
    (folder / "dls.txt").write_text("".join(line + "\n" for line in label_lines(pads.labels)), encoding="utf-8")
    for slide in pads.slides:
        (folder / slide["file"]).write_bytes(slide["data"])
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synwave_tools.decoder", description="Read a DAB+ sub-channel.")
    parser.add_argument("stream", help="bytes of one sub-channel, or an ETI(NI) stream with --subchannel")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--bitrate", type=int, help="kbit/s of the sub-channel in the file")
    which.add_argument("--subchannel", type=int, help="the file is ETI(NI): read this sub-channel of it")
    parser.add_argument("--out", metavar="DIR", help="write access units, labels, pictures and report.json there")
    parser.add_argument("--json", action="store_true", help="machine readable report")
    parser.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    options = parser.parse_args(arguments)
    try:
        transport = None
        with open(options.stream, "rb") as source:
            if options.subchannel is None:
                data, bitrate = source.read(), options.bitrate
            else:
                data, bitrate, transport = subchannel_of_eti(source, options.subchannel)
        report, units, pads = decode(data, bitrate)
        if transport is not None:
            report["eti"] = {key: transport[key] for key in ("result", "errors", "warnings")}
            if transport["errors"]:
                report["result"] = "FAIL"
                report["errors"] += 1
                report["issues"].append({"severity": "error", "code": "eti-errors", "count": transport["errors"],
                                         "message": "the ETI stream has errors: see the ETI analyzer"})
        if options.out:
            write_files(Path(options.out), report, units, pads)
    except (OSError, ValueError) as error:
        print(f"DAB+=ERROR {error}")
        return 2
    print(json.dumps(report, indent=2) if options.json else text_report(report))
    return 1 if report["errors"] or (options.strict and report["warnings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
