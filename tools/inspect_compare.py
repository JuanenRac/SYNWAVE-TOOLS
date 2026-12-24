#!/usr/bin/env python3
# =============================================================================
# SYNWAVE - tools/inspect_compare.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Compares what the inspector reads in an ETI(NI) file with what another analyzer, etisnoop, prints for it.

    python tools/inspect_compare.py OUR.json THEIR.txt

OUR.json is `python -m synwave_tools.inspector stream.eti --json --figs`, THEIR.txt is `etisnoop -i stream.eti`. Only
the text the other program prints is used: it is run as it is, in the workflow `Reference compare`, and none of it is
part of this repository. Every FIG is matched in order; for each the values both sides name are compared. Exit code 1
with any difference.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path


def number(text: str) -> int:
    return int(text, 0)


def blocks(text: str) -> list[tuple[str, str]]:
    """(FIG name, its lines) of the output of the other analyzer, in the order printed."""
    out: list[tuple[str, list[str]]] = []
    inside = False
    for line in text.splitlines():
        found = re.match(r"\s+FIG: (\d+/\d+)\s*$", line)
        if found:
            out.append((found.group(1), []))
            inside = True
        elif re.match(r"\s*(FIB: \d+|Stream Data:|---)", line):
            inside = False
        elif inside:
            out[-1][1].append(line)
    return [(name, "\n".join(lines)) for name, lines in out]


def every(pattern: str, text: str) -> list[str]:
    return re.findall(pattern, text, re.MULTILINE)


def values(pattern: str, text: str, label: str) -> list[tuple[str, int]]:
    return [(label, number(found)) for found in every(pattern, text)]


def theirs(name: str, text: str) -> list:
    """The values of one FIG as the other analyzer names them."""
    hexa = r"(0x[0-9A-Fa-f]+|\d+)"

    def take(key: str, label: str) -> list:
        return values(rf"^\s*{key}: {hexa}", text, label)

    if name == "0/0":
        return take("Ensemble ID", "eid") + take("Change flag", "change") + take("Alarm flag", "alarm")
    if name == "0/1":
        return (take("Subch", "sub") + take("start_addr", "start") + take("subch size", "size")
                + take("table index", "index"))
    if name == "0/2":
        return take("Service ID", "sid") + take("SubChannel ID", "sub") + values(r"ASCTy: .*\((\d+)\)", text, "ascty")
    if name == "0/3":
        return take("SCId", "scid") + take("DSCTy", "dscty") + take("SubChId", "sub") + take("Packet address", "address")
    if name == "0/5":
        return take("SubChId", "sub") + take("SCId", "scid") + take("Language", "language")
    if name == "0/6":
        return take("LSN", "lsn") + values(rf"DAB SId: {hexa}", text, "sid")
    if name == "0/7":
        return take("Services", "services") + take("Count", "count")
    if name == "0/8":
        return take("SId", "sid") + take("SCIdS", "scids")
    if name == "0/9":
        return take("Ensemble ECC", "ecc") + take("International Table Id", "table")
    if name == "0/10":
        return [("time", ":".join(str(int(part)) for part in re.split(r"[:.]", found)))
                for found in every(r"UTC Time: ([\d:.]+)", text)]
    if name == "0/13":
        return take("SId", "sid") + take("SCIdS", "scids") + take("User Application", "application") + take(
            "XPAD_AppTy", "xpad")
    if name == "0/14":
        return take("SubChId", "sub") + take("FEC scheme", "fec")
    if name == "0/17":
        return take("SId", "sid") + take("Int code", "type")
    if name == "0/18":
        return take("SId", "sid") + take("Asu flags", "flags") + [
            ("cluster", number(item)) for found in every(r"Cluster Ids: \[(.*)\]", text) for item in found.split(",")]
    if name == "0/19":
        return take("Cluster Id", "cluster") + take("Asw flags", "flags") + take("SubChId", "sub")
    if name == "0/21":
        return take("ID field", "id") + values(r"^\s*(\d+) kHz", text, "khz") + [
            ("khz", round(float(found) * 1000)) for found in every(r"^\s*([\d.]+) MHz", text)]
    if name in ("0/24", "0/25"):
        return take("SId", "sid") + [("eid", number(item)) for found in every(r"EIds: \[(.*)\]", text)
                                     for item in found.split(",")]
    if name == "0/26":
        return take("Cluster Id Current Ensemble", "cluster") + take("EId Other Ensemble", "eid") + take(
            "Cluster Id Other Ensemble", "other")
    if name.startswith("1/"):
        # Code 0x1F (preferred word break) is printed as U+0082 there and read as a soft hyphen here.
        return [("label", found.rstrip("⁇ ").replace("\x82", "\xad"))
                for found in every(r'^\s*Label(?: bytes)?: "(.*)"', text)]
    if name.startswith("2/"):
        return [("label", found.rstrip()) for found in every(r'^\s*Label: "(.*)"', text)]
    return []


def ours(item: dict, extended: dict) -> list:
    """The same values from one FIG of the inspector."""
    name, out = item["fig"], []
    if name.startswith("1/"):
        return [("label", item.get("label", ""))]
    if name.startswith("2/"):
        return [("label", extended[name])] if item.get("segment") and name in extended else []
    for entry in item.get("entries", []):
        def take(key: str, label: str) -> None:
            if key in entry:
                out.append((label, int(entry[key])))

        if name == "0/0":
            take("eid", "eid"), take("change", "change"), take("alarm", "alarm")
        elif name == "0/1":
            take("sub_channel", "sub"), take("start", "start"), take("size", "size"), take("table_index", "index")
        elif name == "0/2":
            take("sid", "sid")
            for part in entry["components"]:
                if "sub_channel" in part:
                    out.append(("sub", part["sub_channel"]))
                    if part["transport"] == 0:
                        out.append(("ascty", part["type"]))
        elif name == "0/3":
            take("service_component", "scid"), take("type", "dscty"), take("sub_channel", "sub")
            take("packet_address", "address")
        elif name == "0/5":
            take("sub_channel", "sub"), take("service_component", "scid"), take("language", "language")
        elif name == "0/6":
            take("linkage_set", "lsn")
            out += [("sid", one["id"]) for one in entry["ids"] if "ecc" not in one]
        elif name == "0/7":
            take("services", "services"), take("count", "count")
        elif name in ("0/8", "0/13"):
            take("sid", "sid"), take("scids", "scids")
            out += [("application", one["type"]) for one in entry.get("applications", [])]
        elif name == "0/9":
            take("ecc", "ecc"), take("international_table", "table")
        elif name == "0/10":
            clock = [entry["hours"], entry["minutes"]] + (
                [entry["seconds"], entry["milliseconds"]] if "seconds" in entry else [])
            out.append(("time", ":".join(map(str, clock))))
        elif name == "0/14":
            take("sub_channel", "sub"), take("fec_scheme", "fec")
        elif name == "0/17":
            take("sid", "sid"), take("programme_type", "type")
        elif name == "0/18":
            take("sid", "sid"), take("flags", "flags")
            out += [("cluster", one) for one in entry["clusters"]]
        elif name == "0/19":
            take("cluster", "cluster"), take("flags", "flags"), take("sub_channel", "sub")
        elif name == "0/21":
            for one in entry["lists"]:
                out.append(("id", one["id"]))
                out += [("khz", f["khz"]) for f in one.get("frequencies", [])]
        elif name in ("0/24", "0/25"):
            take("sid", "sid")
            out += [("eid", one) for one in entry["ensembles"]]
        elif name == "0/26":
            take("cluster", "cluster"), take("eid", "eid"), take("other_cluster", "other")
    return out


def compare(report: dict, text: str) -> tuple[dict, list[str]]:
    """Number of values compared for each FIG, and the differences."""
    extended = {label["fig"]: label["label"] for label in report["labels"] if label["fig"].startswith("2/")}
    mine: dict[str, list] = {}
    for item in report["figs"]:
        mine.setdefault(item["fig"], []).append(item)
    other: dict[str, list] = {}
    for name, body in blocks(text):
        other.setdefault(name, []).append(body)
    compared: dict[str, int] = {}
    differences: list[str] = []
    for name in sorted(set(mine) | set(other)):
        a, b = mine.get(name, []), other.get(name, [])
        if len(a) != len(b):
            differences.append(f"FIG {name}: we read {len(a)}, the reference {len(b)}")
        compared.setdefault(name, 0)
        shown = 0
        for position, (item, body) in enumerate(zip(a, b)):
            left, right = ours(item, extended), theirs(name, body)
            # Only what both sides name is compared.
            common = {key for key, _ in left} & {key for key, _ in right}
            left = sorted((pair for pair in left if pair[0] in common), key=repr)
            right = sorted((pair for pair in right if pair[0] in common), key=repr)
            compared[name] += len(right)
            if left != right and shown < 3:
                shown += 1
                differences.append(f"FIG {name} number {position}: we {left}, the reference {right}")
    return compared, differences


def main(arguments: list[str]) -> int:
    report = json.loads(Path(arguments[0]).read_text(encoding="utf-8"))
    compared, differences = compare(report, Path(arguments[1]).read_text(encoding="utf-8", errors="replace"))
    for name, count in compared.items():
        print(f"  FIG {name:6} values compared: {count}")
    for difference in differences:
        print(f"  DIFFERENT {difference}")
    total = sum(compared.values())
    print(f"INSPECT_COMPARE={'FAIL' if differences or not total else 'PASS'} values={total} differences={len(differences)}")
    return 1 if differences or not total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
