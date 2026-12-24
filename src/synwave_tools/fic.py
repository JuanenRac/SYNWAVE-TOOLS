# =============================================================================
# SYNWAVE - src/synwave_tools/fic.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Reads the Fast Information Channel of a DAB ensemble (ETSI EN 300 401 clauses 5.2, 6 and 8).

A FIB is 30 data bytes and a CRC. Its FIGs of type 0 describe the multiplex and those of type 1 carry the labels.
FIGs that are not decoded here are only counted.
"""
from __future__ import annotations

from synwave_tools import charset as charsets
from synwave_tools.crc import crc16

FIB_BYTES = 32
CAPACITY_UNITS = 864
# Unequal error protection: (kbit/s, protection level, capacity units) of table indices 0 to 63.
_UEP_ROWS = {32: (16, 21, 24, 29, 35), 48: (24, 29, 35, 42, 52), 56: (29, 35, 42, 52), 64: (32, 42, 48, 58, 70),
             80: (40, 52, 58, 70, 84), 96: (48, 58, 70, 84, 104), 112: (58, 70, 84, 104), 128: (64, 84, 96, 116, 140),
             160: (80, 104, 116, 140, 168), 192: (96, 116, 140, 168, 208), 224: (116, 140, 168, 208, 232),
             256: (128, 168, 192, 232, 280), 320: (160, 208, 280), 384: (192, 280, 416)}
_UEP_LEVELS = {320: (5, 4, 2), 384: (5, 3, 1)}  # the other bit rates go from level 5 downwards
UEP_TABLE = tuple((rate, level, units) for rate, sizes in _UEP_ROWS.items()
                  for level, units in zip(_UEP_LEVELS.get(rate, (5, 4, 3, 2, 1)), sizes))
_EEP_CU = {0: ((12, 8, 6, 4), 8), 1: ((27, 21, 18, 15), 32)}  # option: (CU per step for levels 1 to 4, kbit/s step)


def eep_capacity_units(bitrate_kbps: int, option: int, level: int) -> int | None:
    """Capacity units of an equal error protection sub-channel; None when the combination does not exist."""
    if option not in _EEP_CU or not 1 <= level <= 4:
        return None
    units, step = _EEP_CU[option]
    if bitrate_kbps <= 0 or bitrate_kbps % step:
        return None
    return bitrate_kbps // step * units[level - 1]


def _text(raw: bytes, charset: int) -> str:
    """Dynamic labels as the audio reader shows them: ASCII as it is, any other code as a replacement mark."""
    raw = raw.rstrip(b"\x00")
    if charset == 15:
        return raw.decode("utf-8", "replace").rstrip()
    return "".join(chr(b) if 0x20 <= b <= 0x7E else "\ufffd" for b in raw).rstrip()


class Ensemble:
    """What the FIBs seen so far say. `problems` lists (code, message) of the last FIB fed."""

    def __init__(self) -> None:
        self.eid: int | None = None
        self.eid_of_label: int | None = None
        self.label: str | None = None
        self.short_label: str | None = None
        self.sub_channels: dict[int, dict] = {}
        self.services: dict[int, dict] = {}
        self.information: dict[str, object] = {}
        self.fig_counts: dict[str, int] = {}
        self.cif_count: int | None = None  # of the FIG 0/0 of the last FIB fed, if it had one
        self.change_flags = 0
        self.problems: list[tuple[str, str]] = []

    def feed(self, fib: bytes) -> None:
        self.problems = []
        self.cif_count = None
        if len(fib) != FIB_BYTES or crc16(fib[:30]) != int.from_bytes(fib[30:], "big"):
            self.problems.append(("fib-crc", "a FIB has a wrong CRC"))
            return
        at = 0
        while at < 30 and fib[at] != 0xFF:
            kind, length = fib[at] >> 5, fib[at] & 0x1F
            if length == 0 or at + 1 + length > 30:
                self.problems.append(("fig-length", "a FIG runs past the end of its FIB"))
                return
            data = fib[at + 1:at + 1 + length]
            at += 1 + length
            try:
                self._fig(kind, data)
            except IndexError:
                self.problems.append(("fig-truncated", f"a FIG of type {kind} is cut short"))

    def _count(self, name: str) -> None:
        self.fig_counts[name] = self.fig_counts.get(name, 0) + 1

    def _fig(self, kind: int, data: bytes) -> None:
        if kind == 0:
            extension, long_sid, other = data[0] & 0x1F, bool(data[0] & 0x20), bool(data[0] & 0x40)
            self._count(f"0/{extension}")
            # FIGs about other ensembles and those of the next configuration (C/N) do not describe this one.
            if not other and not (data[0] & 0x80 and extension in (1, 2, 3, 8, 13, 14)):
                self._fig0(extension, long_sid, data[1:])
        elif kind == 1:
            extension = data[0] & 0x07
            self._count(f"1/{extension}")
            if not data[0] & 0x08:  # OE: a label of another ensemble
                self._label(extension, data[0] >> 4, data[1:])
        else:
            self._count(str(kind))

    def _fig0(self, extension: int, long_sid: bool, body: bytes) -> None:
        sid_size = 4 if long_sid else 2
        at = 0
        if extension == 0:
            self.eid = body[0] << 8 | body[1]
            self.change_flags = body[2] >> 6
            self.information["alarm"] = bool(body[2] & 0x20)
            high, low = body[2] & 0x1F, body[3]
            if high >= 20 or low >= 250:
                self.problems.append(("cif-count", "FIG 0/0 has a CIF count out of range"))
            else:
                self.cif_count = high * 250 + low
        elif extension == 1:
            while at < len(body):
                ident = body[at] >> 2
                entry = {"start": (body[at] & 0x03) << 8 | body[at + 1]}
                first = body[at + 2]
                if first & 0x80:
                    entry.update(form="long", option=(first >> 4) & 0x07, level=((first >> 2) & 0x03) + 1,
                                 size=(first & 0x03) << 8 | body[at + 3])
                    at += 4
                else:
                    entry.update(form="short", table_switch=(first >> 6) & 1, table_index=first & 0x3F)
                    at += 3
                self._keep(self.sub_channels, ident, entry, "sub-channel")
        elif extension == 2:
            while at < len(body):
                sid = int.from_bytes(body[at:at + sid_size], "big")
                count = body[at + sid_size] & 0x0F
                at += sid_size + 1
                components = []
                for _ in range(count):
                    first, second = body[at], body[at + 1]
                    at += 2
                    transport = first >> 6
                    part = {"transport": transport, "primary": bool(second & 0x02)}
                    if transport in (0, 1):
                        part.update(type=first & 0x3F, sub_channel=second >> 2)
                    else:
                        part.update(service_component=(first & 0x3F) << 6 | second >> 2)
                    components.append(part)
                self._keep(self.services.setdefault(sid, {}), "components", components, f"service {sid:04X}")
        elif extension == 5:
            while at < len(body):
                if body[at] & 0x80:
                    at += 3
                else:
                    self.information.setdefault("languages", {})[body[at] & 0x3F] = body[at + 1]
                    at += 2
        elif extension == 9:
            offset = (body[0] & 0x1F) * (-1 if body[0] & 0x20 else 1)
            self.information.update(local_time_offset_half_hours=offset, ecc=body[1], international_table=body[2])
        elif extension == 10:
            word = int.from_bytes(body[:4], "big")
            if len(body) < (6 if word & 0x800 else 4):
                raise IndexError
            stamp = {"mjd": (word >> 14) & 0x1FFFF, "hours": (word >> 6) & 0x1F, "minutes": word & 0x3F}
            if word & 0x800:
                rest = body[4] << 8 | body[5]
                stamp.update(seconds=rest >> 10, milliseconds=rest & 0x3FF)
            self.information["date_time"] = stamp
        elif extension == 17:
            while at < len(body):
                sid = body[at] << 8 | body[at + 1]
                self.services.setdefault(sid, {})["programme_type"] = body[at + 3] & 0x1F
                at += 4

    def _keep(self, table: dict, key, value, what: str) -> None:
        if key in table and table[key] != value:
            self.problems.append(("configuration-changed", f"the description of a {what} changed within the stream"))
        table[key] = value

    def _label(self, extension: int, charset: int, body: bytes) -> None:
        sizes = {0: 2, 1: 2, 5: 4}
        if extension == 4:
            size = 1 + (4 if body[0] & 0x80 else 2)
        elif extension in sizes:
            size = sizes[extension]
        else:
            return
        if len(body) != size + 18:
            self.problems.append(("label-length", "a label FIG has the wrong length"))
            return
        label = charsets.decode(body[size:size + 16], charset)
        flags = body[size + 16] << 8 | body[size + 17]
        if bin(flags).count("1") > 8:
            self.problems.append(("label-flags", "a short label asks for more than 8 characters"))
        short = charsets.short(label, flags)
        if extension == 0:
            self.eid_of_label = body[0] << 8 | body[1]
            self.label, self.short_label = label, short
        elif extension in (1, 5):
            service = self.services.setdefault(int.from_bytes(body[:size], "big"), {})
            service["label"], service["short_label"] = label, short
