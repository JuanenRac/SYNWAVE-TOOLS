#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/convert_check.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The stream converter against programs written by others, on one ensemble of odr-dabmux. Simulated data, no radio.

    python3 tools/convert_check.py WORK_DIR

odr-dabmux writes the same frames as ETI raw, streamed and framed files and as EDI with PFT over UDP; dablin and
odr-dabmod read what the converter writes. All three are run as programs: nothing of them is part of this repository.
"""
from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from synwave_tools import convert, transport  # noqa: E402

FRAMES = 300
LOSSES = 2  # fragments odr-dabmux protects against
failures: list[str] = []
rows = ["| measure | result |", "|---|---|"]


def expect(what: str, good: bool, detail: str = "") -> None:
    print(f"{'ok  ' if good else 'FAIL'} {what} {detail}", flush=True)
    rows.append(f"| {what} | {'ok' if good else 'FAIL'} {detail} |")
    if not good:
        failures.append(what)


def ours(folder: Path, *arguments: str) -> subprocess.CompletedProcess:
    done = subprocess.run([sys.executable, "-m", "synwave_tools.convert", *arguments], cwd=folder, capture_output=True,
                          env={"PYTHONPATH": str(ROOT / "src")}, timeout=300)
    print(done.stderr.decode(errors="replace"), flush=True)
    return done


def logical(path: Path) -> list[tuple]:
    """What a frame carries, whatever its container."""
    source = transport.open_source(str(path))
    try:
        return [(f.count % 250, f.frame_phase, f.mode_id, f.fic, [(s.scid, s.sad, s.tpl, s.data) for s in f.streams])
                for f, _ in convert.read(source)]
    finally:
        source.close()


def make(folder: Path) -> list[bytes]:
    """Runs odr-dabmux once with four outputs and returns the UDP datagrams of its EDI."""
    text = (ROOT / "tools" / "reference.mux").read_text(encoding="utf-8")
    outputs = ('outputs {\n    raw "file://ref.eti?type=raw"\n    streamed "file://ref-streamed.eti?type=streamed"\n'
               '    framed "file://ref-framed.eti?type=framed"\n    throttle "simul://"\n'
               '    edi {\n        destinations {\n            here {\n                protocol udp\n'
               '                destination "127.0.0.1"\n                port 12000\n                sourceport 12001\n            }\n        }\n'
               f'        port 12000\n        enable_pft true\n        fec {LOSSES}\n    }}\n}}\n')
    (folder / "all.mux").write_text(text[:text.index("outputs {")] + outputs, encoding="utf-8")
    datagrams: list[bytes] = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 22)
        sock.bind(("127.0.0.1", 12000))
        sock.settimeout(8)

        def take() -> None:
            try:
                while True:
                    datagrams.append(sock.recv(65536))
            except TimeoutError:
                pass

        thread = threading.Thread(target=take)
        thread.start()
        done = subprocess.run(["odr-dabmux", "all.mux"], cwd=folder, capture_output=True, timeout=120)
        thread.join()
    if done.returncode:
        print(done.stdout.decode(errors="replace")[-3000:], done.stderr.decode(errors="replace")[-3000:])
    return datagrams


def main() -> int:
    folder = Path(sys.argv[1]).resolve()
    datagrams = make(folder)
    if not (folder / "ref.eti").is_file():
        print("CONVERT_CHECK=FAIL odr-dabmux wrote nothing")
        return 1
    theirs = logical(folder / "ref.eti")
    expect("odr-dabmux made the ensemble", len(theirs) >= FRAMES and len(datagrams) > FRAMES,
           f"({len(theirs)} frames, {len(datagrams)} EDI datagrams)")

    # Their containers, read and written again
    for kind in ("raw", "streamed", "framed"):
        their_file = folder / ("ref.eti" if kind == "raw" else f"ref-{kind}.eti")
        expect(f"ETI {kind} of odr-dabmux read", logical(their_file) == theirs)
        out = folder / f"our-{kind}.eti"
        ours(folder, "ref.eti", str(out), "--to", "eti" if kind == "raw" else f"eti-{kind}")
        a, b = out.read_bytes(), their_file.read_bytes()
        expect(f"ETI {kind} written from their raw file, byte for byte", a == b,
               f"({len(a)} and {len(b)} bytes, {sum(x != y for x, y in zip(a, b))} differ)")

    # Their EDI with PFT and Reed-Solomon, whole and with fragments lost
    groups: dict[bytes, list[bytes]] = {}
    for datagram in datagrams:
        groups.setdefault(datagram[2:4], []).append(datagram)
    lossy = [part for number, parts in enumerate(groups.values())
             for index, part in enumerate(parts) if index not in {(number + n) % len(parts) for n in range(LOSSES)}]
    for name, pieces in (("whole", datagrams), (f"{LOSSES} fragments of every packet lost", lossy)):
        (folder / "their.edi").write_bytes(b"".join(pieces))
        done = ours(folder, "their.edi", "from-edi.eti")
        expect(f"their EDI with PFT, {name}: to ETI without errors", done.returncode == 0)
        got = logical(folder / "from-edi.eti")
        at = theirs.index(got[0]) if got and got[0] in theirs else 0  # its two outputs need not end together
        expect(f"their EDI with PFT, {name}: the frames of their ETI", len(got) >= FRAMES and got == theirs[at:at + len(got)],
               f"({sum(x == y for x, y in zip(got, theirs[at:]))} of {len(got)} equal, from frame {at} of {len(theirs)})")

    # dablin reads the EDI written here
    done = ours(folder, "ref.eti", "our.edi")
    expect("ETI to EDI", done.returncode == 0)
    sounds = []
    for kind, name in (("eti", "ref.eti"), ("edi", "our.edi")):
        run = subprocess.run(["dablin", "-f", kind, "-s", "0x4002", "-p", name], cwd=folder, capture_output=True,
                             timeout=120)
        sounds.append(run.stdout)
        if not run.stdout:
            print(run.returncode, run.stderr.decode(errors="replace")[-4000:])
    expect("dablin gives the same sound from our EDI as from their ETI",
           len(sounds[0]) > 48000 * 8 * 5 and sounds[0] == sounds[1], f"({len(sounds[0])} and {len(sounds[1])} bytes)")

    # odr-dabmod reads the EDI with PFT written here, over UDP
    iq = {}
    for name, source in (("eti", "transport=file\nsource=ref.eti\nloop=0"),
                         ("edi", "transport=edi\nsource=udp://:12100")):
        (folder / f"{name}.ini").write_text(
            f"[input]\n{source}\n[modulator]\ngainmode=fix\ndigital_gain=0.5\n[output]\noutput=file\n"
            f"[fileoutput]\nfilename={name}.iq\n", encoding="utf-8")
        process = subprocess.Popen(["odr-dabmod", "-C", f"{name}.ini"], cwd=folder, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT)
        try:
            if name == "edi":
                subprocess.run(["sleep", "3"], check=True)
                ours(folder, "ref.eti", "udp://127.0.0.1:12100", "--to", "edi-pft")
                subprocess.run(["sleep", "5"], check=True)
                process.terminate()
            log = process.communicate(timeout=60)[0]
        except subprocess.TimeoutExpired:
            process.kill()
            log = process.communicate()[0]
        print(log.decode(errors="replace")[-2500:], flush=True)
        path = folder / f"{name}.iq"
        iq[name] = path.read_bytes() if path.exists() else b""
    frame = 196608 * 8  # samples of one transmission frame, complex float
    middle = iq["eti"][20 * frame:30 * frame]
    expect("odr-dabmod modulates our EDI with PFT into signal it also makes from the ETI file",
           len(middle) == 10 * frame and middle in iq["edi"], f"({len(iq['eti'])} and {len(iq['edi'])} bytes of I/Q)")

    # Recording from the network and playing back with the rhythm of the multiplex
    listener = subprocess.Popen([sys.executable, "-m", "synwave_tools.convert", "udp://127.0.0.1:12200", "record.edi",
                                 "--timeout", "4"], cwd=folder, env={"PYTHONPATH": str(ROOT / "src")})
    subprocess.run(["sleep", "2"], check=True)
    started = time.monotonic()
    ours(folder, "ref.eti", "udp://127.0.0.1:12200", "--to", "edi-pft")
    took = time.monotonic() - started
    code = listener.wait(60)
    got = logical(folder / "record.edi")
    source = transport.open_source(str(folder / "record.edi"))
    counts = [frame.count for frame, _ in convert.read(source)]
    source.close()
    print("count jumps:", [(i, a, b) for i, (a, b) in enumerate(zip(counts, counts[1:])) if b != (a + 1) % 5000][:10])
    expect("record from UDP", code == 0 and got == theirs, f"(exit {code}, {len(got)} frames)")
    expect("playback keeps 24 ms per frame", FRAMES * 0.024 - 0.1 < took < FRAMES * 0.024 + 2,
           f"({took:.2f} s for {FRAMES * 0.024:.2f} s of stream)")
    print("\n".join(rows))
    Path(folder / "summary.md").write_text("\n".join(rows) + "\n", encoding="utf-8")
    for failure in failures:
        print(f"CONVERT_CHECK=FAIL {failure}")
    if not failures:
        print("CONVERT_CHECK=PASS")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
