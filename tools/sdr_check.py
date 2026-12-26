#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/sdr_check.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Reception from end to end with a SIMULATED tuner. No radio: nothing is transmitted and no device is opened.

    SYNWAVE_RX=build/synwave-rx python3 tools/sdr_check.py DABMOD IQ2ETI WORK_DIR

WORK_DIR is the one tools/receiver_check.py left (its out.eti). `synwave-dabmod` of SYNWAVE-RF makes the I/Q of that
multiplex; a simulated tuner of this file hands the samples out at the pace of a receiver, with noise and a frequency
error; `synwave-iq2eti` of SYNWAVE-RF-ANALYZER demodulates them as they come; and `synwave-rx`, and then the web player
with it, receive what is demodulated while it arrives. The sound is compared with that of synwave-rx on the ETI itself.
It needs numpy and libfaad2.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "src"))

import chain_check  # noqa: E402
from receiver_check import RATE, SETTLING, SLOTS, lined_up  # noqa: E402

SAMPLE_RATE = 2_048_000      # of the I/Q, cu8: two bytes a sample
BLOCK = 65536
SNR_DB = 20.0                # noise against the signal in the whole sample rate, seeded
OFFSET_HZ = 12_300.0         # frequency error of the simulated tuner
PORT = 18095


def tuner(recording: str) -> None:
    """The SIMULATED tuner: the recording with noise and a frequency error, on standard output at the pace of a receiver."""
    values = (np.fromfile(recording, np.uint8).astype(np.float32) - 127.4) / 128
    samples = values[0::2] + 1j * values[1::2]
    sigma = float(np.sqrt(np.mean(np.abs(samples) ** 2) * 10 ** (-SNR_DB / 10) / 2))
    noise = np.random.default_rng(7)
    turn = np.exp(2j * np.pi * OFFSET_HZ / SAMPLE_RATE * np.arange(len(samples), dtype=np.float64))
    samples = samples * turn.astype(np.complex64)
    flat = np.empty(2 * len(samples), np.float32)
    flat[0::2], flat[1::2] = samples.real, samples.imag
    flat += noise.normal(0.0, sigma, len(flat)).astype(np.float32)
    data = np.clip(np.rint(flat * 128 + 127.4), 0, 255).astype(np.uint8).tobytes()
    started = time.monotonic()
    for at in range(0, len(data), BLOCK):
        sys.stdout.buffer.write(data[at:at + BLOCK])
        sys.stdout.buffer.flush()
        time.sleep(max(0.0, started + (at + BLOCK) / (2 * SAMPLE_RATE) - time.monotonic()))


def received(recording: Path, iq2eti: str) -> tuple[subprocess.Popen, subprocess.Popen]:
    """The simulated tuner with the demodulator after it; the ETI(NI) is on the standard output of the second."""
    source = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--tuner", str(recording)], stdout=subprocess.PIPE)
    demodulator = subprocess.Popen([iq2eti, "-", "-", "--format", "cu8"], stdin=source.stdout, stdout=subprocess.PIPE)
    source.stdout.close()
    return source, demodulator


def sound(path: Path) -> np.ndarray:
    data = path.read_bytes() if path.exists() else b""
    return np.frombuffer(data[:len(data) // 4 * 4], "<i2").reshape(-1, 2) / 32768


def main(arguments: list[str]) -> int:
    dabmod, iq2eti = (str(Path(p).resolve()) for p in arguments[:2])
    folder = Path(arguments[2]).resolve()
    program = str(Path(os.environ["SYNWAVE_RX"]).resolve())
    failures: list[str] = []

    def expect(what: str, good: bool, detail="") -> None:
        print(f"{'ok  ' if good else 'FAIL'} {what} {detail}", flush=True)
        if not good:
            failures.append(what)

    recording = folder / "sdr.cu8"
    subprocess.run([dabmod, str(folder / "out.eti"), str(recording), "--no-report"], check=True, timeout=600)
    length = recording.stat().st_size / (2 * SAMPLE_RATE)
    expect("the modulator made the I/Q", length > 10, f"({length:.2f} s)")

    # Live: what is demodulated goes to synwave-rx as it comes, and is kept for the other services.
    source, demodulator = received(recording, iq2eti)
    heard = subprocess.Popen([program, "-", "--service", "4001", "--pcm", str(folder / "sdr-4001.pcm")],
                             stdin=subprocess.PIPE)
    first_sound, started = None, time.monotonic()
    with (folder / "sdr.eti").open("wb") as kept:
        while data := demodulator.stdout.read(6144):
            kept.write(data)
            heard.stdin.write(data)
            heard.stdin.flush()
            if first_sound is None and (folder / "sdr-4001.pcm").exists() and (folder / "sdr-4001.pcm").stat().st_size:
                first_sound = time.monotonic() - started
    heard.stdin.close()
    codes = heard.wait(120), demodulator.wait(120), source.wait(120)
    # the demodulator ends with 1 when it lost a frame, which the count of frames below looks at
    expect("synwave-rx received the live stream", codes[0] == 0 and codes[1] in (0, 1) and codes[2] == 0, str(codes))
    expect("there was sound while the tuner was still giving samples", first_sound is not None and first_sound < length - 3,
           f"({'none' if first_sound is None else f'{first_sound:.2f} s'} of {length:.2f} s)")
    frames = (folder / "sdr.eti").stat().st_size // 6144
    expect("the demodulator gave the frames of the multiplex", frames >= 450, f"({frames} frames)")

    for sid, (_, name, _) in SLOTS.items():
        if sid != "4001":
            done = subprocess.run([program, str(folder / "sdr.eti"), "--service", sid, "--pcm",
                                   str(folder / f"sdr-{sid}.pcm")], timeout=300, check=False)
            expect(f"{name}: received", done.returncode == 0, str(done.returncode))
        subprocess.run([program, str(folder / "out.eti"), "--service", sid, "--pcm", str(folder / f"direct-{sid}.pcm")],
                       timeout=300, check=True)
        got, direct = sound(folder / f"sdr-{sid}.pcm"), sound(folder / f"direct-{sid}.pcm")
        expect(f"{name}: sound through the simulated tuner", len(got) > 9 * RATE, f"({len(got) / RATE:.2f} s)")
        # The generated high band of HE-AAC depends on where the decoder starts: its sound is not compared.
        if sid in ("4001", "4002") and len(got) > 2 * RATE:
            a, b, _ = lined_up(direct, got)
            a, b = a[SETTLING:], b[SETTLING:]
            ratio = 10 * np.log10((np.mean((a - b) ** 2) + 1e-20) / (np.mean(a ** 2) + 1e-20))
            expect(f"{name}: the sound of the ETI itself", ratio < -40, f"(difference {ratio:.1f} dB)")

    # The web player, fed by the same chain through standard input.
    source, demodulator = received(recording, iq2eti)
    page = subprocess.Popen([sys.executable, "-m", "synwave_tools.player", "-", "--web", f"127.0.0.1:{PORT}",
                             "--decoder", "native"], stdin=demodulator.stdout, stdout=subprocess.PIPE,
                            env={**os.environ, "PYTHONPATH": str(ROOT / "src")})
    demodulator.stdout.close()
    try:
        expect("the player started", page.stdout.readline().startswith(b"page at"))
        url = f"http://127.0.0.1:{PORT}"
        with urllib.request.urlopen(url + "/services.json", timeout=60) as answer:
            listed = json.load(answer)
        expect("the player lists the services it receives", [s["sid"] for s in listed["services"]] == list(SLOTS), str(listed))
        with urllib.request.urlopen(url + "/audio.wav?service=4001", timeout=120) as answer:
            wave_bytes = answer.read()
        with urllib.request.urlopen(url + "/now.json", timeout=60) as answer:
            now = json.load(answer)
        seconds = (len(wave_bytes) - 44) / (4 * RATE)
        expect("the player plays it with synwave-rx", wave_bytes[:4] == b"RIFF" and seconds > 5, f"({seconds:.2f} s)")
        expect("the player says the label", now["label"] == chain_check.LABEL, str(now))
    finally:
        for process in (page, demodulator, source):
            process.kill()
            process.wait()
        page.stdout.close()

    for failure in failures:
        print(f"SDR_CHECK=FAIL {failure}")
    if not failures:
        print("SDR_CHECK=PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["--tuner"]:
        tuner(sys.argv[2])
        sys.exit(0)
    sys.exit(main(sys.argv[1:]))
