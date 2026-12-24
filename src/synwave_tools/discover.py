# =============================================================================
# SYNWAVE - src/synwave_tools/discover.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Looks for EDI servers on TCP in the local network and says which multiplex each one sends.

    python -m synwave_tools.discover 192.168.1.10-20:12000-12003 [...]

It only connects when it is run, only to the addresses given, and only to private or loopback ones.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from concurrent.futures import ThreadPoolExecutor

from synwave_tools import convert, transport
from synwave_tools.frames import LABEL_FRAMES, Checker, printable
from synwave_tools.receiver import services

MAX_TARGETS = 1024


def _range(text: str) -> range:
    first, _, last = text.partition("-")
    return range(int(first), int(last or first) + 1)


def targets(specs: list[str]) -> list[tuple[str, int]]:
    """Every (address, port) of specifications like 192.168.1.10-20:12000,12005."""
    out: list[tuple[str, int]] = []
    for spec in specs:
        host, _, ports = spec.rpartition(":")
        base, _, last = (host or "127.0.0.1").partition("-")
        first = ipaddress.IPv4Address(base)
        if not (first.is_private or first.is_loopback or first.is_link_local):
            raise ValueError(f"{base} is not an address of a local network")
        end = int(last) if last else int(base.rsplit(".", 1)[1])
        numbers = []
        for part in ports.split(","):
            numbers += _range(part)
        start = int(base.rsplit(".", 1)[1])
        if not (start <= end <= 255) or not numbers or not all(0 < n < 65536 for n in numbers):
            raise ValueError(f"not a range of addresses and ports: {spec}")
        if len(out) + (end - start + 1) * len(numbers) > MAX_TARGETS:
            raise ValueError(f"more than {MAX_TARGETS} places to look at")
        out += [(str(first + step), number) for step in range(end - start + 1) for number in numbers]
    return out


def probe(host: str, port: int, timeout: float = 1.0, frames: int = 2 * LABEL_FRAMES) -> dict | None:
    """What an EDI server sends, or None when there is none."""
    checker = Checker()
    try:
        source = transport.open_source(f"tcp://{host}:{port}", timeout)
    except OSError:
        return None
    try:
        if source.peek(2) not in (b"AF", b"PF"):
            return None
        stream = convert.read(source, checker)
        for number, _ in enumerate(stream):
            table = services(checker.ensemble, checker.streams)
            if number >= frames or (number >= LABEL_FRAMES and checker.ensemble.label
                                    and table and all(s["label"] for s in table)):
                break
        stream.close()
    except OSError:
        return None
    finally:
        source.close()
    if not checker.frames:
        return None
    return {"address": host, "port": port, "eid": checker.ensemble.eid, "label": checker.ensemble.label,
            "services": services(checker.ensemble, checker.streams)}


def discover(specs: list[str], timeout: float = 1.0) -> list[dict]:
    places = targets(specs)
    with ThreadPoolExecutor(max_workers=32) as pool:
        found = pool.map(lambda place: probe(*place, timeout=timeout), places)
        return [entry for entry in found if entry is not None]


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m synwave_tools.discover",
                                     description="Find EDI servers (TCP) in the local network.")
    parser.add_argument("places", nargs="+", metavar="HOSTS:PORTS", help="for example 192.168.1.10-20:12000-12003")
    parser.add_argument("--timeout", type=float, default=1.0, help="seconds to wait for each one")
    parser.add_argument("--json", action="store_true", help="machine readable")
    options = parser.parse_args(arguments)
    try:
        found = discover(options.places, options.timeout)
    except (OSError, ValueError) as error:
        print(f"DISCOVER=ERROR {error}", file=sys.stderr)
        return 2
    if options.json:
        print(json.dumps(found, indent=2))
    else:
        for entry in found:
            eid = "unknown" if entry["eid"] is None else f"{entry['eid']:04X}"
            print(f"{entry['address']}:{entry['port']}  ensemble {eid} {printable(entry['label'] or '(no label)')}, "
                  f"{len(entry['services'])} services")
            for service in entry["services"]:
                print(f"    {service['sid']:04X}  {printable(service.get('label') or '(no label)')}")
        print(f"DISCOVER=PASS found={len(found)}")
    return 0 if found else 1


if __name__ == "__main__":
    sys.exit(main())
