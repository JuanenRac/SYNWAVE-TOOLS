# =============================================================================
# SYNWAVE - src/synwave_tools/frequency_plan.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Where the carriers of a profile and their unwanted products fall, for a converter variant.

    python -m synwave_tools.frequency_plan profile.json [--variants variants.json] [--json]

The profile is {"variant": name, "carriers": [{"mode": "FM" | "DAB", "frequency_mhz": number}]}.
The converter figures of the variants are not kept in this repository: they are read from a private file given with
--variants or in SYNWAVE_FREQUENCY_PLAN (format in docs/USAGE.md).
It is arithmetic over those figures: there is no measurement behind it, so a plan is never "validated", and
it arms and transmits nothing. BLOCK refuses the plan; WARNING names a product to measure.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
from pathlib import Path

CONFIG_VARIABLE = "SYNWAVE_FREQUENCY_PLAN"
# Public broadcast allocations: lowest, highest and channel width (MHz).
BANDS = {"FM": (87.5, 108.0, 0.2), "DAB": (174.0, 240.0, 1.536)}
PROTECTED = {"aeronautical": (108.0, 137.0)}


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value) <= sys.float_info.max


def _finding(level: str, product: str, frequency: float, detail: str) -> dict:
    return {"level": level, "product": product, "frequency_mhz": round(frequency, 3), "detail": detail}


def _positive(value: object) -> bool:
    return _number(value) and value > 0


def _variant(config: object, name: object) -> tuple[dict, float]:
    """The figures of one variant and the usable share of the sample rate; a missing figure is an error."""
    variants = config.get("variants") if isinstance(config, dict) else None
    if not isinstance(variants, dict):
        raise ValueError("the variants file needs a variants object")
    share = config.get("useful_share")
    if not _positive(share) or share > 1:
        raise ValueError("useful_share must be above 0 and at most 1")
    if not isinstance(name, str) or name not in variants:
        raise ValueError("unknown variant")
    variant = variants[name]
    if (not isinstance(variant, dict) or not _positive(variant.get("dac_mhz")) or not _positive(variant.get("rate_msps"))
            or "lo_mhz" not in variant or not isinstance(variant.get("both_bands"), bool)):
        raise ValueError(f"variant {name} needs dac_mhz, rate_msps, lo_mhz and both_bands")
    # A variant without an analogue oscillator (lo_mhz null) shifts around a digital centre.
    if not _positive(variant["lo_mhz"] if variant["lo_mhz"] is not None else variant.get("centre_mhz")):
        raise ValueError(f"variant {name} needs lo_mhz, or centre_mhz when lo_mhz is null")
    return variant, share


def _carriers(profile: object) -> list[tuple[str, float]]:
    if not isinstance(profile, dict):
        raise ValueError("the profile must be an object")
    carriers = profile.get("carriers")
    if not isinstance(carriers, list) or not carriers:
        raise ValueError("carriers must be a list with at least one carrier")
    found = []
    for carrier in carriers:
        if (not isinstance(carrier, dict) or carrier.get("mode") not in BANDS
                or not _number(carrier.get("frequency_mhz")) or carrier["frequency_mhz"] <= 0):
            raise ValueError("each carrier needs a mode (FM or DAB) and a frequency_mhz")
        found.append((carrier["mode"], float(carrier["frequency_mhz"])))
    return found


def plan(profile: object, config: object) -> dict:
    carriers = _carriers(profile)
    variant, share = _variant(config, profile.get("variant"))
    lo = variant["lo_mhz"]
    centre_of_shift = lo if lo is not None else variant["centre_mhz"]
    findings: list[dict] = []
    edges = []
    for mode, frequency in carriers:
        low, high, width = BANDS[mode]
        edges.append((frequency - width / 2, frequency + width / 2))
        if not low <= frequency - width / 2 or not frequency + width / 2 <= high:
            findings.append(_finding("BLOCK", "carrier", frequency, f"outside the {mode} band {low}-{high} MHz"))
    modes = {mode for mode, _ in carriers}
    if len(modes) > 1 and not variant["both_bands"]:
        findings.append(_finding("BLOCK", "mode", carriers[0][1], "this variant cannot emit FM and DAB together"))
    for (first, a), (second, b) in itertools.combinations(carriers, 2):
        if abs(a - b) < (BANDS[first][2] + BANDS[second][2]) / 2 - 1e-9:
            findings.append(_finding("BLOCK", "overlap", b, f"overlaps the carrier at {a} MHz"))

    # With an analogue oscillator the digital signal is centred on the group of carriers, otherwise on the fixed centre.
    lowest, highest = min(e[0] for e in edges), max(e[1] for e in edges)
    digital = (lowest + highest) / 2 if lo is not None else centre_of_shift
    reach = max(digital - lowest, highest - digital)
    usable = variant["rate_msps"] * share / 2
    if reach > usable + 1e-9:
        findings.append(_finding("BLOCK", "bandwidth", digital, f"needs +/-{reach:.2f} MHz of +/-"
                                 f"{usable:.2f} MHz"))

    def landing(product: str, frequency: float, source: str) -> None:
        for mode, carrier in carriers:
            if abs(frequency - carrier) < BANDS[mode][2] / 2 + 1e-9:
                findings.append(_finding("WARNING", product, frequency, f"of {source} falls on the carrier at {carrier} MHz"))
                return
        for name, (low, high) in PROTECTED.items():
            if low <= frequency < high:
                findings.append(_finding("WARNING", product, frequency, f"of {source} falls in the {name} band"))
                return
        for mode, (low, high, _) in BANDS.items():
            if mode not in modes and low <= frequency <= high:
                findings.append(_finding("WARNING", product, frequency, f"of {source} falls in the {mode} band"))

    rows = []
    for mode, frequency in carriers:
        baseband = frequency - centre_of_shift
        row = {"mode": mode, "frequency_mhz": frequency, "baseband_mhz": round(baseband, 3),
               "offset_from_centre_mhz": round(frequency - digital, 3)}
        if lo is not None:
            # A real DAC output repeats around the converter clock; the modulator leaves an image around twice the LO.
            row["image_mhz"] = round(2 * lo - frequency, 3)
            row["dac_replica_mhz"] = round(variant["dac_mhz"] - abs(baseband), 3)
            landing("modulator image", 2 * lo - frequency, f"{frequency} MHz")
            landing("second harmonic of the baseband", abs(2 * frequency - lo), f"{frequency} MHz")
        else:
            row["dac_replica_mhz"] = round(variant["dac_mhz"] - frequency, 3)
        landing("second harmonic", 2 * frequency, f"{frequency} MHz")
        rows.append(row)
    if lo is not None:
        landing("local oscillator leak", lo, "the converter")
    for (_, a), (_, b) in itertools.combinations(carriers, 2):
        landing("sum", a + b, f"{a} and {b} MHz")
    for (_, a), (_, b) in itertools.permutations(carriers, 2):
        landing("third order intermodulation", 2 * a - b, f"{a} and {b} MHz")

    unique = [item for index, item in enumerate(findings) if item not in findings[:index]]
    levels = {item["level"] for item in unique}
    return {"result": "BLOCK" if "BLOCK" in levels else "WARNING" if levels else "PASS", "validated": False,
            "note": "no measurement data: calculation only", "carriers": rows, "findings": unique}


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Frequency plan of a transmission profile (calculation only).")
    parser.add_argument("profile")
    parser.add_argument("--variants", default=os.environ.get(CONFIG_VARIABLE), help=f"private variants file (or {CONFIG_VARIABLE})")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(arguments)
    try:
        if not options.variants:
            raise ValueError(f"no variants file: give --variants or set {CONFIG_VARIABLE}")
        report = plan(json.loads(Path(options.profile).read_text(encoding="utf-8")),
                      json.loads(Path(options.variants).read_text(encoding="utf-8")))
    except (OSError, ValueError) as error:
        print(f"FREQUENCY_PLAN=ERROR {error}")
        return 2
    if options.json:
        print(json.dumps(report, indent=2))
    else:
        for row in report["carriers"]:
            print("  ".join(f"{key}={value}" for key, value in row.items()))
        for item in report["findings"]:
            print(f"{item['level']:7} {item['product']} at {item['frequency_mhz']} MHz: {item['detail']}")
        print(f"FREQUENCY_PLAN={report['result']} ({report['note']})")
    return 1 if report["result"] == "BLOCK" else 0


if __name__ == "__main__":
    sys.exit(main())
