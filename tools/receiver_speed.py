#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/receiver_speed.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""How long the Layer II decoder takes, with NumPy and without, and that both give the same samples (simulated signals).

    python3 tools/receiver_speed.py [--before OTHER_mp2.py]

It needs NumPy. With --before an earlier mp2.py is measured too, and its samples have to be the same.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import mp2_samples  # noqa: E402
from synwave_tools import mp2  # noqa: E402

SECONDS = 12
FRAMES = SECONDS * 48000 // 1152


def timed(decode, stream: bytes, bitrate: int) -> tuple[float, bytes]:
    best, pcm = float("inf"), b""
    for _ in range(3):
        started = time.perf_counter()
        pcm = bytes(decode(stream, bitrate).pcm)
        best = min(best, time.perf_counter() - started)
    return best, pcm


def main() -> int:
    parser = argparse.ArgumentParser(description="Speed of the Layer II decoder.")
    parser.add_argument("--before", help="an earlier mp2.py to compare with")
    options = parser.parse_args()
    if mp2.np is None:
        print("RECEIVER_SPEED=FAIL NumPy is not installed")
        return 1
    random.seed(1)
    sound = [[random.uniform(-0.5, 0.5) for _ in range(1152 * FRAMES)] for _ in range(2)]
    rows = [f"Layer II, {SECONDS} s of 48 kHz stereo, {platform.machine()}", "",
            "| bit rate | decoder | seconds | times real time |", "|---|---|---|---|"]
    failed = False
    for bitrate in (128, 192):
        stream = mp2_samples.encode(sound, 48000, bitrate, 0)
        decoders = []
        if options.before:
            spec = importlib.util.spec_from_file_location("before_mp2", options.before)
            earlier = importlib.util.module_from_spec(spec)
            sys.modules["before_mp2"] = earlier
            spec.loader.exec_module(earlier)
            decoders.append(("before", earlier.decode))
        numpy = mp2.np

        def plain(data, rate):
            mp2.np = None
            try:
                return mp2.decode(data, rate)
            finally:
                mp2.np = numpy

        decoders += [("plain Python", plain), ("NumPy", mp2.decode)]
        results = {}
        for name, decode in decoders:
            results[name] = timed(decode, stream, bitrate)
            took = results[name][0]
            rows.append(f"| {bitrate} | {name} | {took:.2f} | {SECONDS / took:.1f} |")
        if len({pcm for _, pcm in results.values()}) != 1 or len(results["NumPy"][1]) != FRAMES * 1152 * 4:
            rows.append(f"the samples differ at {bitrate} kbit/s")
            failed = True
        if results["NumPy"][0] > SECONDS / 2:
            rows.append(f"slower than twice real time at {bitrate} kbit/s")
            failed = True
    print("\n".join(rows))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("\n".join(rows) + "\n")
    print("RECEIVER_SPEED=FAIL" if failed else "RECEIVER_SPEED=PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
