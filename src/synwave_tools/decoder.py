# =============================================================================
# SYNWAVE - src/synwave_tools/decoder.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Reader of one audio sub-channel, DAB (MPEG layer II) or DAB+: sound, dynamic label and slideshow.

    python -m synwave_tools.decoder stream.eti|stream.edi --subchannel 1 [--out DIR] [--json] [--strict]
    python -m synwave_tools.decoder subchannel.bin --bitrate 64 [--out DIR] [--json] [--strict]

A DAB programme is decoded to audio.wav. Of a DAB+ programme the super frames are checked and the access units taken
out; the AAC sound is not decoded here: --aac-command gives it to a decoder of your own. Exit code 0 without errors, 1
with errors (with --strict also with warnings), 2 when the input cannot be read.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import wave
from pathlib import Path

from synwave_tools import edi, eti, loas, mp2, superframe
from synwave_tools.frames import Issues, printable
from synwave_tools.pad import PadDecoder, data_stream_element

NO_AUDIO = "not decoded: there is no AAC decoder here (see --aac-command)"
AAC_TIMEOUT = 300


class DabPlusReader:
    """The super frames of a DAB+ sub-channel, fed piece by piece as they arrive."""

    def __init__(self, bitrate_kbps: int) -> None:
        if bitrate_kbps % 8 or not 8 <= bitrate_kbps <= superframe.MAX_BITRATE:
            raise ValueError("a DAB+ sub-channel is a multiple of 8 kbit/s from 8 to 192")
        self.bitrate_kbps = bitrate_kbps
        self.logical = 3 * bitrate_kbps
        self.issues, self.pads = Issues(), PadDecoder()
        self.counts = {"superframes": 0, "frames_skipped": 0, "losses_of_synchronisation": 0, "bytes_corrected": 0,
                       "words_uncorrectable": 0, "access_units": 0, "access_unit_crc_errors": 0}
        self.parameters: dict | None = None
        self.buffer = bytearray()
        self.frame = 0  # logical frames consumed
        self.locked = False
        self.length = 0

    def feed(self, data: bytes) -> list[tuple[bytes | None, float]]:
        """(access unit, seconds it lasts) in the order of the stream. A unit of None is sound that was lost."""
        self.buffer += data
        self.length += len(data)
        logical, issues, counts, pads = self.logical, self.issues, self.counts, self.pads
        size = logical * superframe.LOGICAL_FRAMES
        out: list[tuple[bytes | None, float]] = []
        while len(self.buffer) >= size:
            block = bytearray(self.buffer[:size])
            corrected, failed = superframe.error_correction(block)
            frame = superframe.parse(block)
            if frame is None:
                if self.locked:
                    self.locked = False
                    counts["losses_of_synchronisation"] += 1
                    issues.add("error", "superframe-lost", "a super frame has a wrong Fire code or header", self.frame)
                    pads.gap()
                counts["frames_skipped"] += 1
                if counts["superframes"]:
                    out.append((None, 0.024))
                self.frame += 1
                del self.buffer[:logical]
                continue
            self.locked = True
            counts["superframes"] += 1
            counts["bytes_corrected"] += corrected
            counts["words_uncorrectable"] += failed
            if corrected:
                issues.add("warning", "reed-solomon-corrected", "wrong bytes were corrected", self.frame, corrected)
            if failed:
                issues.add("error", "reed-solomon-failed", "a code word has more errors than can be corrected",
                           self.frame, failed)
            if frame.header_problem:
                issues.add("error", "audio-parameters", frame.header_problem, self.frame)
            found = {"dac_rate_hz": frame.dac_rate_hz, "sbr": frame.sbr, "stereo": frame.stereo, "ps": frame.ps,
                     "mpeg_surround": frame.mpeg_surround, "access_units_per_superframe": len(frame.units)}
            if self.parameters is not None and found != self.parameters:
                issues.add("warning", "audio-parameters-changed", "the audio parameters change", self.frame)
            self.parameters = found
            seconds = 0.12 / len(frame.units)
            for unit, good in frame.units:
                counts["access_units"] += 1
                if not good:
                    counts["access_unit_crc_errors"] += 1
                    issues.add("error", "access-unit-crc", "the CRC of an access unit is wrong", self.frame)
                    pads.gap()
                    out.append((None, seconds))
                    continue
                out.append((unit, seconds))
                field = data_stream_element(unit)
                if field is not None:
                    pads.feed(field)
            self.frame += superframe.LOGICAL_FRAMES
            del self.buffer[:size]
        return out

    def finish(self) -> list[dict]:
        """The checks of the whole stream; the issues found."""
        issues, counts = self.issues, self.counts
        if not counts["superframes"]:
            issues.add("error", "no-superframe", "no DAB+ super frame was found (another bit rate, or not DAB+)")
        elif counts["frames_skipped"] and not counts["losses_of_synchronisation"]:
            issues.add("info", "late-synchronisation", "the stream does not start with a super frame", 0,
                       counts["frames_skipped"])
        if self.length % self.logical:
            issues.add("warning", "partial-frame", "the stream ends inside a logical frame")
        for code, count in self.pads.errors.items():
            issues.add("warning", code, "programme associated data was thrown away", None, count)
        return list(issues.found.values())


def decode(data: bytes, bitrate_kbps: int) -> tuple[dict, list[bytes], PadDecoder]:
    """(report, access units with a right CRC, what the PAD carried) of the bytes of a sub-channel."""
    reader = DabPlusReader(bitrate_kbps)
    units = [unit for unit, _ in reader.feed(data) if unit is not None]
    found_issues = reader.finish()
    errors = sum(1 for issue in found_issues if issue["severity"] == "error")
    warnings = sum(1 for issue in found_issues if issue["severity"] == "warning")
    report = {"result": "FAIL" if errors else "PASS", "errors": errors, "warnings": warnings, "issues": found_issues,
              "codec": "dab+", "bitrate_kbps": bitrate_kbps,
              "audio": {"decoded": False, "reason": NO_AUDIO, **(reader.parameters or {})}, "counts": reader.counts,
              "pad": pad_report(reader.pads)}
    return report, units, reader.pads


def pad_report(pads: PadDecoder) -> dict:
    return {"fields": pads.fields, "display_cleared": pads.cleared, "labels": pads.labels,
            "slides": [{**{k: v for k, v in slide.items() if k != "data"},
                        "sha256": hashlib.sha256(slide["data"]).hexdigest()} for slide in pads.slides]}


def decode_dab(data: bytes, bitrate_kbps: int) -> tuple[dict, mp2.Decoded]:
    """(report, sound and programme associated data) of the bytes of a DAB sub-channel."""
    result = mp2.decode(data, bitrate_kbps)
    for code, count in result.pads.errors.items():
        result.problem("warning", code, "programme associated data was thrown away", count)
    found = [{"severity": severity, "code": code, "message": message, "count": count, "first_frame": first}
             for (severity, code, message), (count, first) in result.problems.items()]
    errors = sum(1 for issue in found if issue["severity"] == "error")
    warnings = sum(1 for issue in found if issue["severity"] == "warning")
    audio: dict = {"decoded": bool(result.pcm)}
    if result.header:
        audio.update(sample_rate_hz=result.header.sample_rate_hz, channels=result.header.channels,
                     mode=mp2.MODES[result.header.mode], samples=len(result.pcm) // (2 * result.header.channels))
    report = {"result": "FAIL" if errors else "PASS", "errors": errors, "warnings": warnings, "issues": found,
              "codec": "dab", "bitrate_kbps": bitrate_kbps, "audio": audio, "counts": result.counts,
              "pad": pad_report(result.pads)}
    return report, result


def run_aac(command: str, folder: Path) -> None:
    """Gives folder/audio.loas to the decoder the user named; {input} and {output} in the command are the two files."""
    if "{input}" not in command or "{output}" not in command:
        raise ValueError("the AAC command needs {input} and {output}")
    source, target = str(folder / "audio.loas"), folder / "audio.wav"
    target.unlink(missing_ok=True)
    if os.name == "nt":  # the command line is passed as written, with the two names quoted
        ready = command.replace("{input}", subprocess.list2cmdline([source]))
        ready = ready.replace("{output}", subprocess.list2cmdline([str(target)]))
    else:
        ready = [part.replace("{input}", source).replace("{output}", str(target)) for part in shlex.split(command)]
    try:
        done = subprocess.run(ready, timeout=AAC_TIMEOUT, check=False)  # no shell
    except subprocess.TimeoutExpired as error:
        raise ValueError("the AAC command took too long") from error
    if done.returncode or not target.is_file():
        raise ValueError(f"the AAC command gave no sound (exit code {done.returncode})")


def subchannel_of_eti(stream, ident: int) -> tuple[bytes, int, dict]:
    """(bytes, bit rate, report of the ETI analyzer) of one sub-channel of an ETI(NI) stream."""
    out = io.BytesIO()
    report = eti.analyse(stream, ident, out)
    return _taken(out, report, ident)


def subchannel_of_edi(data: bytes, ident: int) -> tuple[bytes, int, dict]:
    """The same of an EDI stream: a file of AF packets and PFT fragments."""
    out = io.BytesIO()
    analyzer = edi.Analyzer(ident, out)
    for piece in edi.split(data):
        analyzer.feed(piece)
    report = analyzer.report()
    return _taken(out, report, ident)


def _taken(out: io.BytesIO, report: dict, ident: int) -> tuple[bytes, int, dict]:
    for row in report["sub_channels"]:
        if row["id"] == ident and row.get("bitrate_kbps"):
            return out.getvalue(), int(row["bitrate_kbps"]), report
    raise ValueError(f"the stream has no sub-channel {ident}")


def label_lines(labels: list[dict]) -> list[str]:
    out = []
    for label in labels:
        out.append(printable(label["text"]))
        out += [f"    {tag['name']}: {printable(tag['text'])}" for tag in label["tags"]]
    return out


def text_report(report: dict) -> str:
    counts, audio, pad = report["counts"], report["audio"], report["pad"]
    name = "DAB" if report["codec"] == "dab" else "DAB+"
    lines = [f"{name}={report['result']} errors={report['errors']} warnings={report['warnings']}"]
    if report["codec"] == "dab":
        lines.append(f"{report['bitrate_kbps']} kbit/s, {counts['frames']} frames ({counts['frames_muted']} muted)")
        if "sample_rate_hz" in audio:
            lines.append(f"audio: {audio['sample_rate_hz']} Hz, {audio['mode']}, {audio['samples']} samples a channel")
    else:
        lines.append(f"{report['bitrate_kbps']} kbit/s, {counts['superframes']} super frames, {counts['access_units']} "
                     f"access units ({counts['access_unit_crc_errors']} with a wrong CRC), "
                     f"{counts['bytes_corrected']} bytes corrected")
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
    """access_units.bin (each unit after its length in two bytes), audio.loas, dls.txt, the pictures and report.json."""
    folder.mkdir(parents=True, exist_ok=True)
    with open(folder / "access_units.bin", "wb") as out:
        for unit in units:
            out.write(len(unit).to_bytes(2, "big") + unit)
    audio = report["audio"]
    if units:
        (folder / "audio.loas").write_bytes(
            loas.stream(units, audio["dac_rate_hz"], audio["sbr"], audio["stereo"], audio["ps"]))
    _write_common(folder, report, pads)


def write_dab_files(folder: Path, report: dict, result: mp2.Decoded) -> None:
    """audio.wav, dls.txt, the pictures and report.json."""
    folder.mkdir(parents=True, exist_ok=True)
    if result.header:
        with wave.open(str(folder / "audio.wav"), "wb") as out:
            out.setnchannels(result.header.channels)
            out.setsampwidth(2)
            out.setframerate(result.header.sample_rate_hz)
            out.writeframes(bytes(result.pcm))
    _write_common(folder, report, result.pads)


def _write_common(folder: Path, report: dict, pads: PadDecoder) -> None:
    (folder / "dls.txt").write_text("".join(line + "\n" for line in label_lines(pads.labels)), encoding="utf-8")
    for slide in pads.slides:
        (folder / slide["file"]).write_bytes(slide["data"])
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synwave_tools.decoder", description="Read an audio sub-channel.")
    parser.add_argument("stream", help="bytes of one sub-channel, or an ETI(NI) or EDI stream with --subchannel")
    which = parser.add_mutually_exclusive_group(required=True)
    which.add_argument("--bitrate", type=int, help="kbit/s of the sub-channel in the file")
    which.add_argument("--subchannel", type=int, help="the file is ETI(NI) or EDI: read this sub-channel of it")
    parser.add_argument("--codec", choices=("auto", "dab", "dab+"), default="auto", help="default: told by the frames")
    parser.add_argument("--out", metavar="DIR", help="write the sound, labels, pictures and report.json there")
    parser.add_argument("--aac-command", metavar="COMMAND",
                        help="your own AAC decoder for DAB+, with {input} (audio.loas) and {output} (audio.wav); needs --out")
    parser.add_argument("--json", action="store_true", help="machine readable report")
    parser.add_argument("--strict", action="store_true", help="warnings also give exit code 1")
    options = parser.parse_args(arguments)
    if options.aac_command and not options.out:
        parser.error("--aac-command needs --out")
    try:
        transport, kind = None, "eti"
        with open(options.stream, "rb") as source:
            if options.subchannel is None:
                data, bitrate = source.read(), options.bitrate
            elif source.read(2) in (b"AF", b"PF"):
                kind = "edi"
                source.seek(0)
                data, bitrate, transport = subchannel_of_edi(source.read(), options.subchannel)
            else:
                source.seek(0)
                data, bitrate, transport = subchannel_of_eti(source, options.subchannel)
        codec = options.codec
        if codec == "auto":
            codec = "dab" if mp2.looks_like_layer_two(data, bitrate) else "dab+"
        if codec == "dab":
            report, result = decode_dab(data, bitrate)
        else:
            report, units, pads = decode(data, bitrate)
        if transport is not None:
            report[kind] = {key: transport[key] for key in ("result", "errors", "warnings")}
            if transport["errors"]:
                report["result"] = "FAIL"
                report["errors"] += 1
                report["issues"].append({"severity": "error", "code": f"{kind}-errors", "count": transport["errors"],
                                         "message": f"the {kind.upper()} stream has errors: see the {kind.upper()} analyzer"})
        if options.out:
            folder = Path(options.out)
            if codec == "dab":
                write_dab_files(folder, report, result)
            else:
                write_files(folder, report, units, pads)
                if options.aac_command and units:
                    run_aac(options.aac_command, folder)
                    report["audio"].update(decoded=True, reason="decoded by the command given with --aac-command")
                    _write_common(folder, report, pads)
    except (OSError, ValueError) as error:
        print(f"DECODER=ERROR {error}")
        return 2
    print(json.dumps(report, indent=2) if options.json else text_report(report))
    return 1 if report["errors"] or (options.strict and report["warnings"]) else 0


if __name__ == "__main__":
    sys.exit(main())
