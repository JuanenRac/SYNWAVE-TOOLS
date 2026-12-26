#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/formats_check.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""ETI(NA, G.704), transport streams and ZeroMQ of the stream converter against programs written by others, on one
ensemble of odr-dabmux. Simulated data, no radio.

    python3 tools/formats_check.py WORK_DIR ETI_TOOLS_DIR

na2ni gives a second frame of its own when it starts, so one frame of its output may differ: the frames are lined up by
their count before they are compared, and that one does not move the others.

eti-tools reads what the converter writes (na2ni the G.704 line, ts2na and fedi2eti the transport streams) and writes a
transport stream the converter reads (na2ts); odr-dabmux publishes over ZeroMQ and odr-dabmod subscribes to the
converter. All are run as programs: nothing of them is part of this repository.
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import convert_check as base  # noqa: E402

FRAMES = base.FRAMES
FCT = 250  # the frame count of ETI goes from 0 to 249


def differences(got: list, theirs: list) -> tuple[int, int, int, int, str]:
    """Lines `got` up with `theirs` by the frame count (FCT, the first field of a frame) before comparing, so that a
    frame that comes twice or is left out does not move all that follow. Gives (where the first equal frame is in
    `theirs`, how many frames are equal, how many of `got` are not, how many of `theirs` between the first and the last
    equal one have no equal in `got`, what is wrong with the first three)."""
    start = next(((i, theirs.index(frame)) for i, frame in enumerate(got[:20]) if frame in theirs), None)
    if start is None:
        return 0, 0, len(got), 0, "; none of the first 20 frames is one of them"
    first, at = start
    place, last, equal, wrong = at, at, 0, list(range(first))
    for i in range(first, len(got)):
        if place >= len(theirs):
            break  # past the end of the other: nothing to compare with
        ahead = (got[i][0] - theirs[place][0]) % FCT
        k = place + ahead
        if ahead <= FCT // 2 and k < len(theirs) and theirs[k] == got[i]:
            equal, last, place = equal + 1, k, k + 1
        else:
            wrong.append(i)  # a repeat, a stranger or a damaged frame: the place is kept
    names = ("count", "phase", "mode", "fic", "streams")
    detail = ""
    for i in wrong[:3]:
        same = next((frame for frame in theirs[at:] if frame[0] == got[i][0]), None)
        what = [n for n, a, b in zip(names, got[i], same) if a != b] if same else "all"
        detail += f"; frame {i} (FCT {got[i][0]}) differs in {what or 'nothing: it comes again'}"
    return at, equal, len(wrong), last - at + 1 - equal, detail


def compare(what: str, path: Path, theirs: list, least: int, damaged: int = 0) -> None:
    """At least `least` frames of `theirs`; at most `damaged` of what was got are not one of them in its turn, and at
    most as many of theirs are missing between the first and the last."""
    try:
        got = base.logical(path)
    except (OSError, ValueError) as error:
        base.expect(what, False, f"({error})")
        return
    at, equal, wrong, missing, detail = differences(got, theirs)
    base.expect(what, len(got) >= least and equal >= least - damaged and wrong <= damaged and missing <= damaged,
                f"({equal} of {len(got)} frames equal, {missing} missing, from frame {at} of {len(theirs)}{detail})")


def program(folder: Path, command: str) -> None:
    done = subprocess.run(command, shell=True, cwd=folder, capture_output=True, timeout=300)
    print(f"$ {command}\n{done.stderr.decode(errors='replace')[-1500:]}", flush=True)


def main() -> int:
    folder, tools = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    text = (base.ROOT / "tools" / "reference.mux").read_text(encoding="utf-8")
    head = text[:text.index("outputs {")]
    (folder / "zmq.mux").write_text(
        head + 'outputs {\n    raw "file://ref.eti?type=raw"\n    here "zmq+tcp://*:18982"\n    throttle "simul://"\n}\n',
        encoding="utf-8")

    # ZeroMQ of odr-dabmux, read
    record_log = folder / "zmq.log"
    mux_log = folder / "mux.log"
    with mux_log.open("wb") as log:
        mux = subprocess.Popen(["odr-dabmux", "zmq.mux"], cwd=folder, stdout=log, stderr=subprocess.STDOUT)
        time.sleep(0.5)
        with record_log.open("wb") as ours_log:
            done = subprocess.run([sys.executable, "-m", "synwave_tools.convert", "zmq://127.0.0.1:18982", "from-zmq.eti",
                                   "--timeout", "4"], cwd=folder, env={"PYTHONPATH": str(base.ROOT / "src")},
                                  stderr=ours_log, timeout=120)
        mux.wait(60)
    print(record_log.read_text(errors="replace"))
    if not (folder / "ref.eti").is_file():
        print(mux_log.read_text(errors="replace")[-3000:])
        print("FORMATS_CHECK=FAIL odr-dabmux wrote nothing")
        return 1
    theirs = base.logical(folder / "ref.eti")
    base.expect("odr-dabmux made the ensemble", len(theirs) >= FRAMES, f"({len(theirs)} frames)")
    base.expect("ZeroMQ of odr-dabmux read without errors", done.returncode == 0)
    compare("ZeroMQ of odr-dabmux: the frames of its ETI file", folder / "from-zmq.eti", theirs, FRAMES - 60)

    # ETI(NA, G.704), read by na2ni with its error correction
    for variant, kind, burst in (("5592", "eti-na", 12), ("5376", "eti-na-5376", 40)):
        line = folder / f"{variant}.na"
        base.ours(folder, "ref.eti", line.name, "--to", kind)
        program(folder, f"{tools}/na2ni -i {variant}.na -o na-{variant}.eti")
        compare(f"ETI(NA) {variant}: na2ni reads it", folder / f"na-{variant}.eti", theirs, FRAMES - 5, 1)
        damaged = bytearray(line.read_bytes())
        for at in range(3000, len(damaged) - burst, 6144):
            damaged[at:at + burst] = bytes(burst)
        (folder / f"{variant}-bad.na").write_bytes(damaged)
        program(folder, f"{tools}/na2ni -i {variant}-bad.na -o na-{variant}-bad.eti")
        compare(f"ETI(NA) {variant} with {burst} bytes lost in every multiframe: na2ni restores it",
                folder / f"na-{variant}-bad.eti", theirs, FRAMES - 5, 1)
        base.ours(folder, f"{variant}-bad.na", f"ours-{variant}.eti")
        compare(f"ETI(NA) {variant} with {burst} bytes lost in every multiframe: restored here",
                folder / f"ours-{variant}.eti", theirs, FRAMES)

    # Transport streams
    for offset in (12, 0):
        base.ours(folder, "ref.eti", f"na{offset}.ts", "--to", "ts-na", "--offset", str(offset))
        program(folder, f"{tools}/ts2na -p 1062 -s {offset} -i na{offset}.ts -o back{offset}.na")
        line, back = (folder / "5592.na").read_bytes(), (folder / f"back{offset}.na").read_bytes()
        base.expect(f"ETI(NA) in a transport stream, offset {offset}: ts2na gets the line back",
                    len(back) >= len(line) and back[:len(line)] == line, f"({len(back)} and {len(line)} bytes)")
    program(folder, f"{tools}/na2ts -p 1062 -i 5592.na -o theirs.ts")
    base.ours(folder, "theirs.ts", "from-ts.eti", "--pid", "1062")
    compare("ETI(NA) in a transport stream of na2ts, read", folder / "from-ts.eti", theirs, FRAMES - 5)
    base.ours(folder, "ref.eti", "edi.ts", "--to", "ts-edi")
    program(folder, f"{tools}/fedi2eti 1000 239.0.0.1 12000 < edi.ts > mpe.eti")
    compare("EDI over MPE: fedi2eti reads it", folder / "mpe.eti", theirs, FRAMES - 12)

    # ZeroMQ published here, taken by odr-dabmod
    iq = {}
    for name, source in (("eti", "transport=file\nsource=ref.eti\nloop=0"),
                         ("zmq", "transport=zeromq\nsource=tcp://127.0.0.1:18983")):
        (folder / f"{name}.ini").write_text(
            f"[input]\n{source}\n[modulator]\ngainmode=fix\ndigital_gain=0.5\n[output]\noutput=file\n"
            f"[fileoutput]\nfilename={name}.iq\n", encoding="utf-8")
        publisher = None
        if name == "zmq":
            publisher = subprocess.Popen(
                [sys.executable, "-m", "synwave_tools.convert", "ref.eti", "zmq-listen://127.0.0.1:18983",
                 "--wait-client"], cwd=folder, env={"PYTHONPATH": str(base.ROOT / "src")})
        log_path = folder / f"{name}-mod.log"
        with log_path.open("wb") as log:
            process = subprocess.Popen(["odr-dabmod", "-C", f"{name}.ini"], cwd=folder, stdout=log,
                                       stderr=subprocess.STDOUT)
            try:
                if publisher is not None:
                    publisher.wait(120)
                    base.settled(folder / "zmq.iq")
                    process.terminate()
                process.wait(60)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
                if publisher is not None:
                    publisher.kill()
        print(log_path.read_text(errors="replace")[-2500:], flush=True)
        path = folder / f"{name}.iq"
        iq[name] = path.read_bytes() if path.exists() else b""
    size = base.TRANSMISSION_FRAME
    middle = iq["eti"][20 * size:30 * size]
    base.expect("odr-dabmod modulates what we publish over ZeroMQ into the signal it makes from the ETI file",
                len(middle) == 10 * size and base.found_in(middle, iq["zmq"]) is not None,
                f"({len(iq['eti'])} and {len(iq['zmq'])} bytes of I/Q)")

    print("\n".join(base.rows))
    (folder / "summary.md").write_text("\n".join(base.rows) + "\n", encoding="utf-8")
    for failure in base.failures:
        print(f"FORMATS_CHECK=FAIL {failure}")
    if not base.failures:
        print("FORMATS_CHECK=PASS")
    return 1 if base.failures else 0


if __name__ == "__main__":
    sys.exit(main())
