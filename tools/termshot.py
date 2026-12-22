# =============================================================================
# SYNWAVE - tools/termshot.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Runs commands and draws what they really printed as a terminal picture (needs Pillow)."""
from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

COLUMNS = 104
FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", "C:/Windows/Fonts/consola.ttf")


def run(command: str, env: dict[str, str] | None = None, cwd: Path | None = None) -> str:
    """The standard output and error of a shell command; a command that fails stops the capture."""
    done = subprocess.run(["bash", "-c", command], capture_output=True, text=True, encoding="utf-8", env=env, cwd=cwd, timeout=120)
    if done.returncode != 0:
        raise SystemExit(f"{command!r} ended with {done.returncode}: {done.stdout}{done.stderr}")
    return (done.stdout + done.stderr).rstrip("\n")


def lines_of(text: str, limit: int) -> list[str]:
    """The output wrapped to the width of the picture; what does not fit is counted, never silently dropped."""
    wrapped: list[str] = []
    for line in text.split("\n"):
        wrapped += textwrap.wrap(line, COLUMNS, replace_whitespace=False, drop_whitespace=False, subsequent_indent="    ") or [""]
    if len(wrapped) > limit:
        wrapped = wrapped[:limit] + [f"... ({len(wrapped) - limit} more lines)"]
    return wrapped


def draw(path: Path, blocks: list[tuple[str, str]], limit: int = 40) -> None:
    """One picture: for each (command as typed, output) the prompt line and the output under it."""
    font = ImageFont.truetype(next(name for name in FONTS if Path(name).is_file()), 15)
    rows: list[tuple[str, str]] = []
    for command, output in blocks:
        rows += [("#FF8A94", line) for line in lines_of("$ " + command, limit)]
        rows += [("#D8DDE4", line) for line in lines_of(output, limit)] + [("#D8DDE4", "")]
    width = int(font.getlength("m") * COLUMNS) + 40
    image = Image.new("RGB", (width, 20 * len(rows) + 24), "#0B0B0D")
    pen = ImageDraw.Draw(image)
    for number, (colour, line) in enumerate(rows):
        pen.text((20, 16 + 20 * number), line, font=font, fill=colour)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.quantize(64).save(path, optimize=True)
    print(f"{path.name}: {path.stat().st_size} bytes")
