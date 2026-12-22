# =============================================================================
# SYNWAVE - tools/screenshots.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Takes the screenshots of the README in docs/screenshots by running the software: see .github/workflows/screenshots.yml."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from termshot import draw, run  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "screenshots"


def main() -> None:
    family = Path(os.environ.get("SYNWAVE_FAMILY_DIR", ROOT.parent)).resolve()
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    # Run from the folder that holds the checkouts, so no local path appears in the picture.
    output = run("python -m synwave_tools .", env=env, cwd=family)
    draw(OUT / "manifest-scan.png", [("python -m synwave_tools .", output)], 40)


if __name__ == "__main__":
    main()
