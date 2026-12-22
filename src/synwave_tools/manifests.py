# =============================================================================
# SYNWAVE - src/synwave_tools/manifests.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Reads the manifest of every SYNWAVE checkout of a folder."""
from __future__ import annotations

import json
from pathlib import Path


def scan(folder: Path) -> tuple[list[tuple[str, str, str]], list[str]]:
    """(name, version, maturity) of each repository, and what is wrong with the others."""
    rows: list[tuple[str, str, str]] = []
    problems: list[str] = []
    for checkout in sorted(folder.glob("SYNWAVE-*")):
        if not checkout.is_dir():
            continue
        try:
            manifest = json.loads((checkout / "synwave.project.json").read_text(encoding="utf-8"))
            if not isinstance(manifest, dict):
                raise TypeError("the manifest is not an object")
            # Any JSON value can sit in a field: shown as text, so the table never breaks on a number or a null.
            name, version, maturity = str(manifest["name"]), str(manifest["version"]), str(manifest["maturity"])
            rows.append((name, version, maturity))
            if name != checkout.name:
                problems.append(f"{checkout.name}: the manifest says {name}")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            problems.append(f"{checkout.name}: {error.__class__.__name__}")
    return rows, problems
