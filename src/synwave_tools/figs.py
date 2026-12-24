# =============================================================================
# SYNWAVE - src/synwave_tools/figs.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Decodes one Fast Information Group (ETSI EN 300 401 clauses 5.2, 6 and 8; tables of ETSI TS 101 756).

`decode(kind, data)` takes the type and the data field of a FIG and returns a plain dictionary. It keeps no state.
A field that the FIG does not have is not in the dictionary. A FIG cut short gives `"truncated": True` with what was
read before; a FIG that is not decoded here gives its bytes in `"raw"`.
"""
from __future__ import annotations

from synwave_tools import charset

PROGRAMME_TYPES = (  # international table 1
    "No programme type", "News", "Current Affairs", "Information", "Sport", "Education", "Drama", "Culture", "Science",
    "Talk", "Pop Music", "Rock Music", "Easy Listening", "Light Classical", "Classical Music", "Other Music", "Weather",
    "Finance", "Children's", "Factual", "Religion", "Phone In", "Travel", "Leisure", "Jazz and Blues", "Country Music",
    "National Music", "Oldies Music", "Folk Music", "Documentary")
ANNOUNCEMENTS = ("Alarm", "Road Traffic flash", "Transport flash", "Warning or Service", "News flash",
                 "Area weather flash", "Event announcement", "Special event", "Programme Information", "Sport report",
                 "Financial report")
LANGUAGES = dict(enumerate((
    "Unknown", "Albanian", "Breton", "Catalan", "Croatian", "Welsh", "Czech", "Danish", "German", "English", "Spanish",
    "Esperanto", "Estonian", "Basque", "Faroese", "French", "Frisian", "Irish", "Gaelic", "Galician", "Icelandic",
    "Italian", "Sami", "Latin", "Latvian", "Luxembourgian", "Lithuanian", "Hungarian", "Maltese", "Dutch", "Norwegian",
    "Occitan", "Polish", "Portuguese", "Romanian", "Romansh", "Serbian", "Slovak", "Slovene", "Finnish", "Swedish",
    "Turkish", "Flemish", "Walloon")))
USER_APPLICATIONS = {0x002: "MOT Slideshow", 0x003: "MOT Broadcast Web Site", 0x004: "TPEG", 0x005: "DGPS",
                     0x006: "TMC", 0x007: "SPI", 0x008: "DAB Java", 0x009: "DMB", 0x00A: "IPDC", 0x00B: "Voice",
                     0x00C: "Middleware", 0x00D: "Filecasting", 0x44A: "Journaline"}
AUDIO_TYPES = {0: "MPEG layer II", 1: "MPEG layer II background", 2: "MPEG layer II multichannel", 63: "DAB+"}
DATA_TYPES = {0: "unspecified data", 1: "TMC", 5: "transparent data channel", 24: "MPEG-2 transport stream",
              59: "embedded IP", 60: "MOT", 61: "proprietary"}


class _Reader:
    """Bytes of a FIG, read in order. Reading past the end raises IndexError."""

    def __init__(self, data: bytes) -> None:
        self.data, self.at = data, 0

    def more(self) -> bool:
        return self.at < len(self.data)

    def take(self, size: int) -> bytes:
        if self.at + size > len(self.data):
            raise IndexError
        self.at += size
        return self.data[self.at - size:self.at]

    def number(self, size: int) -> int:
        return int.from_bytes(self.take(size), "big")


def announcement_names(flags: int) -> list[str]:
    return [name for bit, name in enumerate(ANNOUNCEMENTS) if flags >> bit & 1]


def date_of(mjd: int) -> str:
    """Calendar date of a modified Julian day."""
    days = mjd + 2400001 + 68569
    centuries = 4 * days // 146097
    days -= (146097 * centuries + 3) // 4
    year = 4000 * (days + 1) // 1461001
    days = days - 1461 * year // 4 + 31
    month = 80 * days // 2447
    day = days - 2447 * month // 80
    days = month // 11
    return f"{100 * (centuries - 49) + year + days:04d}-{month + 2 - 12 * days:02d}-{day:02d}"


def decode(kind: int, data: bytes) -> dict:
    if not data:
        return {"fig": str(kind), "raw": "", "truncated": True}
    if kind == 0:
        return _type0(data)
    if kind in (1, 2):
        return _label(kind, data)
    return {"fig": str(kind), "raw": data.hex()}


def _type0(data: bytes) -> dict:
    head = data[0]
    extension, pd, oe, cn = head & 0x1F, bool(head & 0x20), bool(head & 0x40), bool(head & 0x80)
    out: dict = {"fig": f"0/{extension}", "cn": int(cn), "oe": int(oe), "pd": int(pd)}
    function = _TYPE0.get(extension)
    reader = _Reader(data[1:])
    if function is None:
        out["raw"] = data[1:].hex()
        return out
    entries: list = []
    out["entries"] = entries
    try:
        while reader.more():
            entries.append(function(reader, pd))
    except IndexError:
        out["truncated"] = True
    return out


def _fig0_0(r: _Reader, pd: bool) -> dict:
    eid, word = r.number(2), r.number(2)
    change = word >> 14
    out = {"eid": eid, "change": change, "alarm": bool(word & 0x2000),
           "cif_high": (word >> 8) & 0x1F, "cif_low": word & 0xFF}
    if change and r.more():
        out["occurrence_change"] = r.number(1)
    return out


def _fig0_1(r: _Reader, pd: bool) -> dict:
    word, first = r.number(2), r.number(1)
    out = {"sub_channel": word >> 10, "start": word & 0x3FF}
    if first & 0x80:
        out.update(form="long", option=(first >> 4) & 0x07, level=((first >> 2) & 0x03) + 1,
                   size=(first & 0x03) << 8 | r.number(1))
    else:
        out.update(form="short", table_switch=(first >> 6) & 1, table_index=first & 0x3F)
    return out


def _fig0_2(r: _Reader, pd: bool) -> dict:
    sid = r.number(4 if pd else 2)
    head = r.number(1)
    components = []
    for _ in range(head & 0x0F):
        first, second = r.number(1), r.number(1)
        transport = first >> 6
        part = {"transport": transport, "primary": bool(second & 0x02), "ca": bool(second & 0x01)}
        if transport == 3:
            part["service_component"] = (first & 0x3F) << 6 | second >> 2
        else:
            names = AUDIO_TYPES if transport == 0 else DATA_TYPES
            part.update(type=first & 0x3F, type_name=names.get(first & 0x3F, "unknown"), sub_channel=second >> 2)
        components.append(part)
    return {"sid": sid, "local": bool(head & 0x80), "ca_id": (head >> 4) & 0x07, "components": components}


def _fig0_3(r: _Reader, pd: bool) -> dict:
    word = r.number(2)
    second, third = r.number(1), r.number(2)
    out = {"service_component": word >> 4, "data_groups": not second & 0x80, "type": second & 0x3F,
           "type_name": DATA_TYPES.get(second & 0x3F, "unknown"), "sub_channel": third >> 10,
           "packet_address": third & 0x3FF}
    if word & 0x01:
        out["ca_organisation"] = r.number(2)
    return out


def _fig0_5(r: _Reader, pd: bool) -> dict:
    first = r.number(1)
    if first & 0x80:
        out: dict = {"service_component": (first & 0x0F) << 8 | r.number(1)}
    else:
        out = {"fidc" if first & 0x40 else "sub_channel": first & 0x3F}
    language = r.number(1)
    out.update(language=language, language_name=LANGUAGES.get(language, "unknown"))
    return out


def _fig0_6(r: _Reader, pd: bool) -> dict:
    word = r.number(2)
    out = {"linkage_set": word & 0x0FFF, "active": bool(word & 0x4000), "hard": bool(word & 0x2000),
           "international": bool(word & 0x1000), "ids": []}
    if not word & 0x8000 or not r.more():  # only the key: a change event indication
        return out
    head = r.number(1)
    out["qualifier"] = ("DAB", "FM with RDS", "reserved", "DRM or AMSS")[(head >> 5) & 0x03]
    for _ in range(head & 0x0F):
        if pd:
            out["ids"].append({"id": r.number(4)})
        elif out["international"]:
            out["ids"].append({"ecc": r.number(1), "id": r.number(2)})
        else:
            out["ids"].append({"id": r.number(2)})
    return out


def _fig0_7(r: _Reader, pd: bool) -> dict:
    word = r.number(2)
    return {"services": word >> 10, "count": word & 0x3FF}


def _fig0_8(r: _Reader, pd: bool) -> dict:
    sid = r.number(4 if pd else 2)
    head, first = r.number(1), r.number(1)
    out = {"sid": sid, "scids": head & 0x0F}
    if first & 0x80:
        out["service_component"] = (first & 0x0F) << 8 | r.number(1)
    else:
        out["fidc" if first & 0x40 else "sub_channel"] = first & 0x3F
    if head & 0x80:
        r.take(1)
    return out


def _fig0_9(r: _Reader, pd: bool) -> dict:
    first, ecc, table = r.number(1), r.number(1), r.number(1)
    out = {"local_time_offset_half_hours": (first & 0x1F) * (-1 if first & 0x20 else 1), "ecc": ecc,
           "international_table": table}
    if first & 0x80:  # extended field: services whose country code differs from that of the ensemble
        services = []
        while r.more():
            head, other = r.number(1), r.number(1)
            count = head >> 6
            services.append({"ecc": other, "sids": [r.number(2) for _ in range(count)]})
        out["services"] = services
    return out


def _fig0_10(r: _Reader, pd: bool) -> dict:
    word = r.number(4)
    mjd, hours, minutes = (word >> 14) & 0x1FFFF, (word >> 6) & 0x1F, word & 0x3F
    out = {"mjd": mjd, "date": date_of(mjd), "hours": hours, "minutes": minutes, "leap_second": bool(word & 0x2000),
           "confidence": bool(word & 0x1000), "utc": f"{hours:02d}:{minutes:02d}"}
    if word & 0x800:
        rest = r.number(2)
        out.update(seconds=rest >> 10, milliseconds=rest & 0x3FF, utc=f"{out['utc']}:{rest >> 10:02d}.{rest & 0x3FF:03d}")
    return out


def _fig0_13(r: _Reader, pd: bool) -> dict:
    sid = r.number(4 if pd else 2)
    head = r.number(1)
    applications = []
    for _ in range(head & 0x0F):
        word = r.number(2)
        kind, size = word >> 5, word & 0x1F
        body = r.take(size)
        applications.append({"type": kind, "name": USER_APPLICATIONS.get(kind, "unknown"), "data": body.hex()})
    return {"sid": sid, "scids": head >> 4, "applications": applications}


def _fig0_14(r: _Reader, pd: bool) -> dict:
    first = r.number(1)
    return {"sub_channel": first >> 2, "fec_scheme": first & 0x03}


def _fig0_17(r: _Reader, pd: bool) -> dict:
    sid, flags, code = r.number(2), r.number(1), r.number(1)
    out = {"sid": sid, "dynamic": bool(flags & 0x80)}
    if flags & 0x20:  # language byte of the older editions of the standard
        out["language"] = code
        code = r.number(1)
    out.update(programme_type=code & 0x1F,
               programme_type_name=PROGRAMME_TYPES[code & 0x1F] if code & 0x1F < len(PROGRAMME_TYPES) else "reserved")
    if flags & 0x10:
        out["complementary_type"] = r.number(1) & 0x1F
    return out


def _fig0_18(r: _Reader, pd: bool) -> dict:
    sid, flags, head = r.number(2), r.number(2), r.number(1)
    return {"sid": sid, "flags": flags, "types": announcement_names(flags),
            "clusters": [r.number(1) for _ in range(head & 0x1F)]}


def _fig0_19(r: _Reader, pd: bool) -> dict:
    cluster, flags, last = r.number(1), r.number(2), r.number(1)
    out = {"cluster": cluster, "flags": flags, "types": announcement_names(flags), "new": bool(last & 0x80),
           "sub_channel": last & 0x3F}
    if last & 0x40:
        out["region"] = r.number(1) & 0x3F
    return out


def _fig0_21(r: _Reader, pd: bool) -> dict:
    word = r.number(2)
    block = _Reader(r.take(word & 0x1F))
    lists = []
    while block.more():
        identifier, head = block.number(2), block.number(1)
        rm, size = head >> 4, head & 0x07
        entry = {"id": identifier, "range_modulation": rm, "continuity": bool(head & 0x08)}
        body = _Reader(block.take(size))
        if rm == 0:
            entry["system"] = "DAB"
            entry["frequencies"] = []
            while body.more():
                value = body.number(3)
                entry["frequencies"].append({"control": value >> 19, "khz": (value & 0x7FFFF) * 16})
        elif rm == 8:
            entry["system"] = "FM with RDS"
            entry["frequencies"] = [{"khz": 87500 + 100 * code} for code in body.take(size)]
        elif rm in (6, 14):
            entry["system"] = "DRM" if rm == 6 else "AMSS"
            entry["id_extension"] = body.number(1)
            entry["frequencies"] = []
            while body.more():
                value = body.number(2)
                entry["frequencies"].append({"khz": (value & 0x7FFF) * (10 if value & 0x8000 else 1)})
        else:
            entry["system"] = "reserved"
            entry["raw"] = body.take(size).hex()
        lists.append(entry)
    return {"region": word >> 5, "lists": lists}


def _fig0_24(r: _Reader, pd: bool) -> dict:
    sid = r.number(4 if pd else 2)
    head = r.number(1)
    return {"sid": sid, "ca_id": (head >> 4) & 0x07, "ensembles": [r.number(2) for _ in range(head & 0x0F)]}


def _fig0_25(r: _Reader, pd: bool) -> dict:
    sid, flags, head = r.number(2), r.number(2), r.number(1)
    return {"sid": sid, "flags": flags, "types": announcement_names(flags),
            "ensembles": [r.number(2) for _ in range(head & 0x0F)]}


def _fig0_26(r: _Reader, pd: bool) -> dict:
    cluster, flags, last = r.number(1), r.number(2), r.number(1)
    out = {"cluster": cluster, "flags": flags, "types": announcement_names(flags), "new": bool(last & 0x80),
           "region": last & 0x3F, "eid": r.number(2), "other_cluster": r.number(1)}
    if last & 0x40:
        out["other_region"] = r.number(1) & 0x3F
    return out


_TYPE0 = {0: _fig0_0, 1: _fig0_1, 2: _fig0_2, 3: _fig0_3, 5: _fig0_5, 6: _fig0_6, 7: _fig0_7, 8: _fig0_8,
          9: _fig0_9, 10: _fig0_10, 13: _fig0_13, 14: _fig0_14, 17: _fig0_17, 18: _fig0_18, 19: _fig0_19,
          21: _fig0_21, 24: _fig0_24, 25: _fig0_25, 26: _fig0_26}


def _identifier(extension: int, r: _Reader) -> dict | None:
    """What a label names: the ensemble, a service, a service component or a user application."""
    if extension == 0:
        return {"eid": r.number(2)}
    if extension == 1:
        return {"sid": r.number(2)}
    if extension == 5:
        return {"sid": r.number(4)}
    if extension in (4, 6):
        head = r.number(1)
        out = {"scids": head & 0x0F, "sid": r.number(4 if head & 0x80 else 2)}
        if extension == 6:
            out["xpad_application"] = r.number(1) & 0x1F
        return out
    return None


def _label(kind: int, data: bytes) -> dict:
    """FIG type 1 (one label of 16 bytes) and FIG type 2 (one segment of an extended label)."""
    head = data[0]
    extension = head & 0x07
    # Bit 3 marks another ensemble in FIG 1; in FIG 2 it chooses between text control and character flag field.
    out: dict = {"fig": f"{kind}/{extension}", "oe": int(kind == 1 and bool(head & 0x08))}
    r = _Reader(data[1:])
    try:
        identifier = _identifier(extension, r)
        if identifier is None:
            out["raw"] = data[1:].hex()
            return out
        out.update(identifier)
        if kind == 1:
            out["charset"] = head >> 4
            raw, flags = r.take(16), r.number(2)
            if r.more():
                out["wrong_length"] = True
            label = charset.decode(raw, head >> 4)
            out.update(label=label, short_label=charset.short(label, flags), flags=flags)
        else:
            out.update(toggle=head >> 7, segment=(head >> 4) & 0x07)
            if out["segment"] == 0:
                first = r.number(1)
                out.update(encoding=(first >> 7) & 1, segments=((first >> 4) & 0x07) + 1)
                if head & 0x08:
                    out["text_control"] = first & 0x0F
                else:
                    out["flags"] = r.number(2)
            out["bytes"] = r.data[r.at:].hex()
    except IndexError:
        out["truncated"] = True
    return out
