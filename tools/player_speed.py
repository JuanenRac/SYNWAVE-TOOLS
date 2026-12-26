#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/player_speed.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Processor time and memory of the web player with each decoder, on the same stream. Simulated data, no radio. Linux.

    SYNWAVE_RX=build/native/synwave-rx python3 tools/player_speed.py stream.eti SID [SID ...]

Each measure is a process of its own that serves the page, asks for the whole sound of one service without waiting for the
clock and reads it. Processor time: that process and its synwave-rx together. Memory: the largest resident size of the
process of the page and, apart, that of synwave-rx by itself (VmHWM, read while it receives the same service: what the
system counts for a child also has the memory of the process it came from). The same amount of sound has to come out.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))


def one(decoder: str, stream: str, sid: str) -> None:
    import resource

    from synwave_tools import aac, native, player

    player.LEAD_SECONDS = 1e9
    program = native.find_program() if decoder == "native" else None
    if decoder == "native" and program is None:
        raise SystemExit("there is no synwave-rx: name it in SYNWAVE_RX")
    server = player.serve(player.Player(stream, aac.load(), program), ":0")
    with urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/audio.wav?service={sid}", timeout=600) as answer:
        sound = answer.read()
    server.shutdown()
    server.server_close()
    own, children = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    print(json.dumps({"cpu": own.ru_utime + own.ru_stime + children.ru_utime + children.ru_stime,
                      "kib": own.ru_maxrss, "bytes": len(sound) - 44,
                      "rate": int.from_bytes(sound[28:32], "little"),  # bytes a second, from the header of the WAV
                      "digest": hashlib.sha256(sound[44:]).hexdigest()}))


def receiver_kib(program: str, stream: str, sid: str, wanted: int) -> int:
    """The largest resident size of synwave-rx in KiB: its input is left open until most of the sound has come out."""
    process = subprocess.Popen([program, "-", "--service", sid, "--pcm", "-"], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def feed() -> None:
        process.stdin.write(Path(stream).read_bytes())
        process.stdin.flush()

    feeder = threading.Thread(target=feed)
    feeder.start()
    got = 0
    while got < wanted * 9 // 10:
        data = process.stdout.read1(65536)
        if not data:
            break
        got += len(data)
    status = Path(f"/proc/{process.pid}/status").read_text(encoding="ascii")
    found = re.search(r"^VmHWM:\s+(\d+) kB", status, re.MULTILINE)
    rest = threading.Thread(target=process.stdout.read)
    rest.start()
    feeder.join()
    process.stdin.close()
    rest.join()
    process.wait(60)
    process.stdout.close()
    if found is None or got < wanted * 9 // 10:
        raise SystemExit(f"synwave-rx gave {got} of {wanted} bytes of service {sid}")
    return int(found[1])


def main(arguments: list[str]) -> int:
    if arguments[0] == "--one":
        one(*arguments[1:])
        return 0
    stream = str(Path(arguments[0]).resolve())
    rows = ["| service | decoder | sound s | processor s | page process MiB | synwave-rx MiB |", "|---|---|---|---|---|---|"]
    failed = False
    for sid in arguments[1:]:
        found = {}
        for decoder in ("python", "native"):
            done = subprocess.run([sys.executable, os.path.abspath(__file__), "--one", decoder, stream, sid],
                                  capture_output=True, text=True, timeout=900, check=False)
            if done.returncode:
                print(done.stderr, file=sys.stderr)
                return 1
            found[decoder] = value = json.loads(done.stdout.strip().splitlines()[-1])
            alone = "-"
            if decoder == "native":
                alone = f"{receiver_kib(os.environ['SYNWAVE_RX'], stream, sid, value['bytes']) / 1024:.1f}"
            rows.append(f"| {sid} | {decoder} | {value['bytes'] / value['rate']:.1f} | {value['cpu']:.2f} | "
                        f"{value['kib'] / 1024:.1f} | {alone} |")
        sizes = found["python"]["bytes"], found["native"]["bytes"]
        # Layer II may round one step apart, so the sizes have to be the same and not the bytes.
        if sizes[0] != sizes[1] or sizes[0] <= 0:
            print(f"PLAYER_SPEED=FAIL service {sid}: {sizes} bytes of sound", file=sys.stderr)
            failed = True
    print("\n".join(rows))
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("\n".join(rows) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
