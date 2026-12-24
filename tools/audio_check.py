#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/audio_check.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The sound of the reader against programs written by others, end to end. Simulated data, no radio.

    python tools/audio_check.py prepare DIR   # WAV test signals and the settings of synwave-muxd
    (make DIR/dab48.mp2 and the other .mp2 files of VARIANTS with twolame, and DIR/out.dabp with synwave-encoderd)
    python tools/audio_check.py pad DIR       # puts the PAD that the encoder made into the Layer II frames
    (run synwave-muxd with DIR/audio.conf)
    python tools/audio_check.py verify DIR    # needs ffmpeg in the path

The reference decoder is ffmpeg, run as a program: nothing of it is part of this repository.
"""
from __future__ import annotations

import math
import random
import struct
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import chain_check  # noqa: E402
from synwave_tools import decoder, mp2  # noqa: E402
from synwave_tools.pad import data_stream_element  # noqa: E402

FRAMES = 250  # six seconds of the multiplex
RESERVED = 400  # bits twolame leaves free at the end of each frame of the first variant (--reserve), for the PAD
# name: (sample rate, channels, kbit/s, twolame mode). The first one goes through the multiplexer.
VARIANTS = {"dab48": (48000, 1, 48, "m"), "stereo": (48000, 2, 192, "s"), "joint": (48000, 2, 128, "j"),
            "half": (24000, 1, 64, "m")}
AAC_COMMAND = "ffmpeg -nostdin -loglevel error -y -f loas -i {input} {output}"


def signal(rate: int, channels: int, seconds: int = 6) -> bytes:
    """Tones over the whole band and a little noise, different in each channel, the same on every run."""
    noise = random.Random(7)
    values = []
    for i in range(rate * seconds):
        for channel in range(channels):
            tones = sum(math.sin(2 * math.pi * hz * (1 + 0.1 * channel) * i / rate) for hz in (220, 997, 4100, 9000))
            values.append(int(5000 * tones + noise.uniform(-800, 800)))
    return struct.pack(f"<{len(values)}h", *values)


def prepare(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name, (rate, channels, _, _) in VARIANTS.items():
        with wave.open(str(folder / f"{name}.wav"), "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(2)
            out.setframerate(rate)
            out.writeframes(signal(rate, channels))
    lines = ["multiplex_file = multiplex.conf", f"input.{chain_check.SUB_CHANNEL} = file:out.dabp",
             f"input.{chain_check.MP2_SUB_CHANNEL} = file:dab48.mp2", "eti_file = audio.eti", "edi_file = audio.edi",
             "pace = fast", f"max_frames = {FRAMES}", "time_stamps = on"]
    (folder / "audio.conf").write_text("\n".join(lines) + "\n", encoding="utf-8")


def pad(folder: Path) -> None:
    """The PAD fields of the encoder's access units, one in the tail of each Layer II frame."""
    _, units, _ = decoder.decode((folder / "out.dabp").read_bytes(), chain_check.BITRATE)
    fields = [field for field in map(data_stream_element, units) if field is not None]
    stream = bytearray((folder / "dab48.mp2").read_bytes())
    header = mp2.read_header(stream)
    for number in range(len(stream) // header.size):
        field = fields[number % len(fields)]
        if 8 * (len(field) + header.scale_crc_bytes) > RESERVED:
            raise ValueError(f"a PAD field of {len(field)} bytes does not fit in what was reserved")
        end = (number + 1) * header.size
        stop = end - 2 - header.scale_crc_bytes
        stream[stop - (len(field) - 2):stop] = field[:-2]
        stream[end - 2:end] = field[-2:]
    (folder / "dab48.mp2").write_bytes(stream)


def samples(data: bytes) -> tuple[int, ...]:
    return struct.unpack(f"<{len(data) // 2}h", data)


def reference(source: Path) -> tuple[int, ...]:
    target = source.with_suffix(".ref")
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-c:a", "mp2float", "-i", str(source), "-f", "s16le",
                    "-c:a", "pcm_s16le", str(target)], check=True)
    return samples(target.read_bytes())


def wav_samples(path: Path) -> tuple[tuple[int, ...], int, int]:
    with wave.open(str(path), "rb") as sound:
        return samples(sound.readframes(sound.getnframes())), sound.getframerate(), sound.getnchannels()


def verify(folder: Path) -> list[str]:
    wrong: list[str] = []

    def expect(what: str, good: bool, detail="") -> None:
        print(f"{'ok  ' if good else 'FAIL'} {what} {detail}")
        if not good:
            wrong.append(f"{what} {detail}")

    def compare(name: str, got: tuple, wanted: tuple) -> None:
        expect(f"{name}: number of samples", len(got) == len(wanted) and bool(got), f"{len(got)} / {len(wanted)}")
        worst = max((abs(a - b) for a, b in zip(got, wanted)), default=65536)
        expect(f"{name}: samples are those of ffmpeg", worst <= 2, f"(largest difference {worst})")
        expect(f"{name}: not silent", max(map(abs, got), default=0) > 4000)

    for name, (rate, channels, bitrate, _) in VARIANTS.items():
        report, result = decoder.decode_dab((folder / f"{name}.mp2").read_bytes(), bitrate)
        expect(f"{name}: reader", (report["result"], report["errors"]) == ("PASS", 0), str(report["issues"]))
        expect(f"{name}: parameters", (report["audio"].get("sample_rate_hz"), report["audio"].get("channels")) == (rate, channels),
               str(report["audio"]))
        compare(name, samples(bytes(result.pcm)), reference(folder / f"{name}.mp2"))

    # DAB through the multiplexer, ETI and EDI, with the command as a user runs it.
    sent = folder / "sent.mp2"
    sent.write_bytes((folder / "dab48.mp2").read_bytes()[:FRAMES * 3 * VARIANTS["dab48"][2]])
    wanted = reference(sent)
    for transport in ("eti", "edi"):
        out = folder / f"dab-{transport}"
        code = decoder.main([str(folder / f"audio.{transport}"), "--subchannel", str(chain_check.MP2_SUB_CHANNEL),
                             "--out", str(out), "--strict"])
        expect(f"DAB from {transport}: exit code", code == 0, str(code))
        got, rate, channels = wav_samples(out / "audio.wav")
        expect(f"DAB from {transport}: WAV", (rate, channels) == (48000, 1))
        compare(f"DAB from {transport}", got, wanted)
        labels = (out / "dls.txt").read_text(encoding="utf-8").splitlines()
        expect(f"DAB from {transport}: dynamic label", labels[:1] == [chain_check.LABEL], str(labels))
        pictures = [path.read_bytes() for path in out.glob("slide-*")]
        expect(f"DAB from {transport}: slideshow", pictures == [chain_check.picture()], str(len(pictures)))

    # DAB+ (silent AAC of the encoder) to an AAC decoder of the user, here ffmpeg.
    for transport in ("eti", "edi"):
        out = folder / f"dabplus-{transport}"
        code = decoder.main([str(folder / f"audio.{transport}"), "--subchannel", str(chain_check.SUB_CHANNEL),
                             "--out", str(out), "--aac-command", AAC_COMMAND])
        expect(f"DAB+ from {transport}: exit code", code == 0, str(code))
        got, rate, channels = wav_samples(out / "audio.wav")
        length = len(got) / (rate * channels)
        expect(f"DAB+ from {transport}: six seconds of sound", 5.5 < length < 6.5, f"({length:.2f} s, {rate} Hz)")
        expect(f"DAB+ from {transport}: silence stays silent", max(map(abs, got), default=65536) <= 16)
    return wrong


def main(arguments: list[str]) -> int:
    steps = {"prepare": prepare, "pad": pad, "verify": verify}
    if len(arguments) != 2 or arguments[0] not in steps:
        print("usage: audio_check.py prepare|pad|verify DIR", file=sys.stderr)
        return 2
    wrong = steps[arguments[0]](Path(arguments[1])) or []
    for problem in wrong:
        print(f"AUDIO=FAIL {problem}")
    if arguments[0] == "verify" and not wrong:
        print("AUDIO=PASS")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
