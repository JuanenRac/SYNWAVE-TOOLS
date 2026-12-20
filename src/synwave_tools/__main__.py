# =============================================================================
# SYNWAVE - src/synwave_tools/__main__.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""python -m synwave_tools <folder>: what the SYNWAVE checkouts in a folder say about themselves."""
from __future__ import annotations

import sys
from pathlib import Path

from synwave_tools.manifests import scan


def main(arguments: list[str]) -> int:
    rows, problems = scan(Path(arguments[0] if arguments else ".."))
    for name, version, maturity in rows:
        print(f"{name:28} {version:10} {maturity}")
    for problem in problems:
        print(f"PROBLEM {problem}")
    print(f"{len(rows)} repositories, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
