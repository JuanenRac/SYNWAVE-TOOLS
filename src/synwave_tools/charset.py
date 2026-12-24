# =============================================================================
# SYNWAVE - src/synwave_tools/charset.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Character sets of the labels of a DAB ensemble (ETSI EN 300 401 clause 5.2.2, table of ETSI TS 101 756)."""
from __future__ import annotations

# Complete EBU Latin based repertoire, one row of sixteen codes each. A zero byte only pads a label.
_ROWS = (
    "\x00ĘĮŲĂĖĎȘȚĊ\n\x0bĠĹŻŃ",
    "ąęįųăėďșțċŇĚġĺż\u00ad",
    " !\"#ł%&'()*+,-./",
    "0123456789:;<=>?",
    "@ABCDEFGHIJKLMNO",
    "PQRSTUVWXYZ[Ů]Ł_",
    "Ąabcdefghijklmno",
    "pqrstuvwxyz«ů»ĽĦ",
    "áàéèíìóòúùÑÇŞß¡Ÿ",
    "âäêëîïôöûüñçşğıÿ",
    "ĶŅ©ĢĞěňőŐ€£$ĀĒĪŪ",
    "ķņĻģļİńűŰ¿ľ°āēīū",
    "ÁÀÉÈÍÌÓÒÚÙŘČŠŽÐĿ",
    "ÂÄÊËÎÏÔÖÛÜřčšžđŀ",
    "ÃÅÆŒŷÝÕØÞŊŔĆŚŹŤð",
    "ãåæœŵýõøþŋŕćśźťħ",
)
EBU_LATIN = "".join(_ROWS)
NAMES = {0: "EBU Latin", 6: "UCS-2", 15: "UTF-8"}


def decode(raw: bytes, charset: int) -> str:
    """The text of a label field, without its padding. An unknown character set gives replacement marks."""
    if charset == 0:
        return "".join(EBU_LATIN[b] for b in raw if b).rstrip()
    if charset == 6:
        return raw[: len(raw) // 2 * 2].decode("utf-16-be", "replace").replace("\x00", "").rstrip()
    if charset == 15:
        return raw.decode("utf-8", "replace").replace("\x00", "").rstrip()
    return "�" * len(raw.rstrip(b"\x00"))


def short(label: str, flags: int) -> str:
    """The short label that the character flag field picks from the label."""
    return "".join(c for i, c in enumerate(label[:16]) if flags & (0x8000 >> i)).rstrip()
