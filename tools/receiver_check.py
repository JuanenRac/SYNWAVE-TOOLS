#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/receiver_check.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The software receiver against dablin, a receiver written by others, on the same ensemble. Simulated data, no radio.

    python3 tools/receiver_check.py ENCODERD MUXD ODR_AUDIOENC [WORK_DIR]

With SYNWAVE_RX naming the native receiver (synwave-rx), it has to give the same sound, label and slideshow.

The ensemble has four services: DAB+ AAC LC with label and slideshow (synwave-encoderd), DAB layer II (twolame), and
DAB+ HE-AAC and HE-AAC v2 (ODR-AudioEnc). dablin, twolame and ODR-AudioEnc are run as programs: nothing of them is part
of this repository. It needs numpy, dablin, twolame and libfaad2.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "src"))

import chain_check  # noqa: E402

RATE = 48000
SECONDS = 16
FRAMES = 500  # twelve seconds of the multiplex
SETTLING = RATE // 10  # the filters of a decoder that has just started
SLOTS = {"4001": (1, "LC", "dab+"), "4002": (2, "Layer II", "dab"), "4003": (3, "HE-AAC", "dab+"),
         "4004": (4, "HE-AAC v2", "dab+")}
MULTIPLEX = """[ensemble]
id = 4FFF
label = SYNWAVE Lab
short_label = SYNWAVE
alarm = off

[subchannel 1]
bitrate_kbps = 128
level = 3

[subchannel 2]
bitrate_kbps = 128
protection = uep
level = 3

[subchannel 3]
bitrate_kbps = 64
level = 3

[subchannel 4]
bitrate_kbps = 32
level = 3

[service 4001]
label = Simulated LC
short_label = LC
component = 1 dab+

[service 4002]
label = Simulated MP2
short_label = MP2
component = 2 dab

[service 4003]
label = Simulated SBR
short_label = SBR
component = 3 dab+

[service 4004]
label = Simulated PS
short_label = PS
component = 4 dab+
"""


def signal() -> np.ndarray:
    """A sweep and noise, different on each side, never repeating: the two decodings can be lined up."""
    t = np.arange(RATE * SECONDS) / RATE
    noise = np.random.default_rng(1).uniform(-0.05, 0.05, (len(t), 2))
    left = 0.3 * np.sin(2 * np.pi * (200 * t + 150 * t * t))
    right = 0.25 * np.sin(2 * np.pi * (3000 * t - 80 * t * t))
    return np.round((np.stack([left, right], 1) + noise) * 32767).astype("<i2")


def build(folder: Path, encoderd: str, muxd: str, audioenc: str) -> None:
    sound = signal()
    (folder / "sound.raw").write_bytes(sound.tobytes())
    with wave.open(str(folder / "sound.wav"), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(RATE)
        out.writeframes(sound.tobytes())
    (folder / "slides").mkdir(exist_ok=True)
    (folder / "slides" / "chain.png").write_bytes(chain_check.picture())
    texts = {
        "multiplex.conf": MULTIPLEX,
        "pad.conf": f"xpad = variable\nsubfield_bytes = 32\ncharset = utf8\ntext = {chain_check.LABEL}\n",
        "encoderd.conf": "source = aac\nbitrate_kbps = 128\nsubchannel_id = 1\ndab_input = file:sound.raw\n"
                         "pad_file = pad.conf\nslides_dir = slides\nsuperframe_file = 1.dabp\npace = fast\n"
                         f"max_frames = {FRAMES + 40}\n",
        "muxd.conf": "multiplex_file = multiplex.conf\ninput.1 = file:1.dabp\ninput.2 = file:2.mp2\n"
                     "input.3 = file:3.dabp\ninput.4 = file:4.dabp\neti_file = out.eti\nedi_file = out.edi\n"
                     f"pace = fast\nmax_frames = {FRAMES}\ntime_stamps = on\n",
    }
    for name, text in texts.items():
        (folder / name).write_text(text, encoding="utf-8")
    run = lambda *command: subprocess.run(command, cwd=folder, check=True, timeout=300)  # noqa: E731
    run(encoderd, "--config", str(folder / "encoderd.conf"))
    run("twolame", "--protect", "--bitrate", "128", "--mode", "s", "sound.wav", "2.mp2")
    run(audioenc, "-b", "64", "-i", "sound.wav", "-o", "3.dabp")
    run(audioenc, "-b", "32", "-i", "sound.wav", "-o", "4.dabp")
    run(muxd, "--config", str(folder / "muxd.conf"))


def lined_up(ours: np.ndarray, theirs: np.ndarray) -> tuple[np.ndarray, np.ndarray, int]:
    """The parts of the two sounds that are of the same instants, and how many samples ours starts before theirs."""
    length = min(len(theirs) - RATE, RATE)  # one second of theirs, past its start
    probe = theirs[RATE // 2:RATE // 2 + length, 0]
    size = 1 << int(np.ceil(np.log2(len(ours) + length)))
    found = np.fft.irfft(np.fft.rfft(ours[:, 0], size) * np.conj(np.fft.rfft(probe, size)), size)
    squares = np.concatenate([[0.0], np.cumsum(ours[:, 0] ** 2)])
    places = len(ours) - length + 1
    energy = squares[length:length + places] - squares[:places]
    error = energy - 2 * found[:places]  # what differs for each place, less a constant
    lag = int(np.argmin(error)) - RATE // 2
    a, b = ours[max(lag, 0):], theirs[max(-lag, 0):]
    common = min(len(a), len(b))
    return a[:common], b[:common], lag


def read_wav(path: Path) -> tuple[np.ndarray, tuple[int, int]]:
    with wave.open(str(path)) as sound:
        form = sound.getframerate(), sound.getnchannels()
        return np.frombuffer(sound.readframes(sound.getnframes()), "<i2").reshape(-1, form[1]) / 32768, form


def receive(folder: Path, arguments: list[str]) -> tuple[subprocess.CompletedProcess, float]:
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-m", "synwave_tools.receiver", *arguments], cwd=folder, capture_output=True,
                          timeout=600, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    return done, time.monotonic() - started


def main(arguments: list[str]) -> int:
    encoderd, muxd, audioenc = (str(Path(p).resolve()) for p in arguments[:3])
    folder = Path(arguments[3]).resolve() if len(arguments) > 3 else Path(tempfile.mkdtemp())
    folder.mkdir(parents=True, exist_ok=True)
    build(folder, encoderd, muxd, audioenc)
    failures: list[str] = []
    rows = ["| service | dablin s | receiver s | times real time | largest difference (LSB) | rms difference dB |",
            "|---|---|---|---|---|---|"]

    def expect(what: str, good: bool, detail="") -> None:
        print(f"{'ok  ' if good else 'FAIL'} {what} {detail}")
        if not good:
            failures.append(what)

    listed, _ = receive(folder, ["out.eti", "--list", "--json"])
    table = json.loads(listed.stdout)["services"] if listed.returncode == 0 else []
    expect("list: four services", [(s["sid"], s["components"][0]["codec"]) for s in table]
           == [(int(sid, 16), codec) for sid, (_, _, codec) in SLOTS.items()], str(table) + listed.stderr.decode())

    for sid, (number, name, _) in SLOTS.items():
        started = time.monotonic()
        theirs_run = subprocess.run(["dablin", "-f", "eti", "-s", f"0x{sid}", "-p", str(folder / "out.eti")],
                                    capture_output=True, timeout=300)
        dablin_time = time.monotonic() - started
        (folder / f"dablin-{sid}.f32").write_bytes(theirs_run.stdout)
        out = folder / f"out-{sid}"
        done, took = receive(folder, ["out.eti", "--service", sid, "--wav", f"{sid}.wav", "--out", str(out), "--meter",
                                      "2", "--json"])
        print(done.stdout.decode(errors="replace")[:1500], done.stderr.decode(errors="replace"))
        expect(f"{name}: exit code", done.returncode == 0, str(done.returncode))
        if done.returncode:
            print(theirs_run.stderr.decode(errors="replace")[-2000:])
            continue
        ours, form = read_wav(folder / f"{sid}.wav")
        theirs = np.frombuffer(theirs_run.stdout[:len(theirs_run.stdout) // 8 * 8], "<f4").reshape(-1, 2).astype(float)
        theirs = np.clip(theirs, -1, 32767 / 32768)
        expect(f"{name}: 48 kHz stereo", form == (RATE, 2), str(form))
        expect(f"{name}: dablin decoded it", len(theirs) > 8 * RATE, f"({len(theirs) / RATE:.2f} s)")
        if form != (RATE, 2) or len(theirs) <= 8 * RATE:
            print(theirs_run.stderr.decode(errors="replace")[-2000:])
            continue
        # The state of a decoder (the generated high band of SBR, parametric stereo) depends on the super frame it starts
        # at, and dablin starts when it has chosen the service: ours is given the stream from that same super frame.
        best = None
        eti_bytes = (folder / "out.eti").read_bytes()
        for skipped in range(4):
            (folder / "later.eti").write_bytes(eti_bytes[skipped * 5 * 6144:])
            again, _ = receive(folder, ["later.eti", "--service", sid, "--wav", "later.wav"])
            if again.returncode:
                continue
            a, b, lag = lined_up(read_wav(folder / "later.wav")[0], theirs)
            a, b = a[SETTLING:], b[SETTLING:]
            ratio = 10 * np.log10((np.mean((a - b) ** 2) + 1e-20) / np.mean(b ** 2))
            if best is None or ratio < best[0]:
                best = ratio, a, b, lag, skipped
        ratio, a, b, lag, skipped = best
        worst = float(np.abs(a - b).max()) * 32768
        print(f"{name}: ours {len(ours) / RATE:.2f} s, dablin {len(theirs) / RATE:.2f} s, compared {len(a) / RATE:.2f} s, "
              f"ours from super frame {skipped}, {lag} samples before dablin")
        expect(f"{name}: the same instants", len(a) > 8 * RATE, f"({len(a) / RATE:.2f} s)")
        expect(f"{name}: not silent", float(np.abs(b).max()) > 0.1)
        expect(f"{name}: the sound of dablin", ratio < -60, f"(difference {ratio:.1f} dB, largest {worst:.1f} LSB)")
        rows.append(f"| {name} | {dablin_time:.2f} | {took:.2f} | {len(ours) / RATE / took:.1f} | {worst:.1f} | {ratio:.1f} |")
        if sid == "4001":
            labels = (out / "dls.txt").read_text(encoding="utf-8").splitlines()
            expect("label", labels[:1] == [chain_check.LABEL], str(labels))
            pictures = [path.read_bytes() for path in out.glob("slide-*")]
            expect("slideshow", pictures == [chain_check.picture()], str(len(pictures)))

    native = os.environ.get("SYNWAVE_RX")
    if native:
        for sid, (_, name, codec) in SLOTS.items():
            out = folder / f"native-{sid}"
            done = subprocess.run([native, "out.eti", "--service", sid, "--wav", f"native-{sid}.wav", "--out", str(out)],
                                  cwd=folder, capture_output=True, timeout=300)
            print(done.stdout.decode(errors="replace")[:1500], done.stderr.decode(errors="replace"))
            expect(f"native, {name}: exit code", done.returncode == 0, str(done.returncode))
            if done.returncode:
                continue
            ours, form = read_wav(folder / f"native-{sid}.wav")
            wanted, wanted_form = read_wav(folder / f"{sid}.wav")
            same = form == wanted_form and ours.shape == wanted.shape
            worst = float(np.abs(ours - wanted).max()) * 32768 if same else float("inf")
            # libfaad2 for both DAB+ programmes: the very same samples; layer II may round one step apart
            expect(f"native, {name}: the sound of the receiver", worst <= (1 if codec == "dab" else 0),
                   f"({ours.shape} / {wanted.shape}, largest {worst:.1f} LSB)")
            if sid == "4001":
                labels = (out / "dls.txt").read_text(encoding="utf-8").splitlines()
                expect("native, label", labels[:1] == [chain_check.LABEL], str(labels))
                pictures = [path.read_bytes() for path in out.glob("slide-*")]
                expect("native, slideshow", pictures == [chain_check.picture()], str(len(pictures)))
            again = subprocess.run([native, "-", "--service", sid, "--pcm", "-"], input=(folder / "out.edi").read_bytes(),
                                   cwd=folder, capture_output=True, timeout=300)
            with wave.open(str(folder / f"native-{sid}.wav")) as sound:
                wanted_bytes = sound.readframes(sound.getnframes())
            expect(f"native, {name}: EDI from a pipe", again.returncode == 0 and again.stdout == wanted_bytes,
                   f"({len(again.stdout)} / {len(wanted_bytes)} bytes)")

    # EDI gives the same sound as ETI, from a file and over UDP.
    for sid in ("4001", "4002"):
        done, _ = receive(folder, ["out.edi", "--service", sid, "--pcm", f"{sid}.edi.pcm"])
        with wave.open(str(folder / f"{sid}.wav")) as sound:
            wanted = sound.readframes(sound.getnframes())
        got = (folder / f"{sid}.edi.pcm").read_bytes() if done.returncode == 0 else b""
        expect(f"EDI file, service {sid}: the samples of ETI", got == wanted, f"({len(got)} / {len(wanted)} bytes)")

    listener = subprocess.Popen([sys.executable, "-m", "synwave_tools.receiver", "--listen", "127.0.0.1:12000",
                                 "--service", "4001", "--pcm", "udp.pcm", "--timeout", "8"], cwd=folder,
                                env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    time.sleep(2)
    (folder / "udp.conf").write_text("multiplex_file = multiplex.conf\ninput.1 = file:1.dabp\ninput.2 = file:2.mp2\n"
                                     "input.3 = file:3.dabp\ninput.4 = file:4.dabp\nudp_enabled = true\n"
                                     "udp_address = 127.0.0.1\nudp_port = 12000\nmax_frames = 250\ntime_stamps = on\n",
                                     encoding="utf-8")
    subprocess.run([muxd, "--config", str(folder / "udp.conf")], cwd=folder, check=True, timeout=120)
    code = listener.wait(timeout=120)
    size = (folder / "udp.pcm").stat().st_size if (folder / "udp.pcm").exists() else 0
    expect("EDI over UDP", code == 0 and size > 4 * RATE * 5, f"(exit code {code}, {size / 4 / RATE:.2f} s)")

    piped = subprocess.run(f'"{sys.executable}" -m synwave_tools.receiver - --service 4001 --wav - < out.eti > piped.wav',
                           shell=True, cwd=folder, timeout=300, env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    expect("standard input to standard output", piped.returncode == 0 and (folder / "piped.wav").stat().st_size
           == (folder / "4001.wav").stat().st_size, str(piped.returncode))

    print("\n".join(rows))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        Path(summary).write_text("\n".join(rows) + "\n", encoding="utf-8")
    for failure in failures:
        print(f"RECEIVER_CHECK=FAIL {failure}")
    if not failures:
        print("RECEIVER_CHECK=PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
