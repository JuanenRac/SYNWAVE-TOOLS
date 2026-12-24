# =============================================================================
# SYNWAVE - src/synwave_tools/pad.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""Programme associated data of a DAB+ programme: X-PAD and F-PAD (ETSI EN 300 401 clause 7.4), the dynamic label with
its DL Plus command (ETSI TS 102 980) and the MOT slideshow (ETSI EN 301 234 in header mode, TS 101 499).
"""
from __future__ import annotations

from synwave_tools.crc import crc16
from synwave_tools.fic import _text

SUB_FIELD_SIZES = (4, 6, 8, 12, 16, 24, 32, 48)
LENGTH_INDICATOR, DLS_START, DLS_MORE, MOT_START, MOT_MORE = 1, 2, 3, 12, 13
_CONTINUATION = {DLS_START: DLS_MORE, DLS_MORE: DLS_MORE, MOT_START: MOT_MORE, MOT_MORE: MOT_MORE}
MAX_BODY = 1 << 20  # bytes of one MOT object kept in memory
MAX_OBJECTS = 8  # MOT objects being put together at once
TAG_NAMES = {1: "ITEM.TITLE", 4: "ITEM.ARTIST"}  # other content types are shown by number
IMAGES = {0: ("gif", b"GIF8"), 1: ("jpg", b"\xff\xd8\xff"), 2: ("bmp", b"BM"), 3: ("png", b"\x89PNG")}


def data_stream_element(unit: bytes) -> bytes | None:
    """The PAD field of an access unit: the data of a data_stream_element that is its first element, if it has one."""
    if len(unit) < 2 or unit[0] >> 5 != 4:
        return None
    size, at = unit[1], 2
    if size == 255:
        if len(unit) < 3:
            return None
        size, at = size + unit[2], 3
    return unit[at:at + size] if size >= 2 and at + size <= len(unit) else None


def _crc_ok(group) -> bool:
    return len(group) >= 4 and crc16(group[:-2]) == (group[-2] << 8 | group[-1])


def _safe_name(name: str) -> str:
    kept = "".join(c if c.isascii() and (c.isalnum() or c in "._-") else "_" for c in name)
    return kept.strip("._")[:80]


class PadDecoder:
    """Takes PAD fields in order. `labels` and `slides` hold what was received; `errors` counts what was thrown away."""

    def __init__(self) -> None:
        self.fields = 0
        self.labels: list[dict] = []
        self.slides: list[dict] = []
        self.errors: dict[str, int] = {}
        self.cleared = 0
        self._seen: set[tuple[int, bytes]] = set()
        self.gap()

    def gap(self) -> None:
        """Fields were lost: whatever was half received is dropped."""
        self._buffers: dict[int, bytearray] = {}  # application (start type) -> data group being received
        self._last: tuple[int, int] | None = None  # (application type, length) of the last sub-field
        self._field = 0  # bytes of the last variable size X-PAD field, contents indicators included
        self._mot_length: int | None = None
        self._segments: dict[int, bytes] = {}
        self._segment_end: int | None = None
        self._toggle: int | None = None
        self._charset = 0
        self._current: dict | None = None
        self._objects: dict[int, dict] = {}

    def _error(self, code: str) -> None:
        self.errors[code] = self.errors.get(code, 0) + 1

    def feed(self, pad: bytes) -> None:
        if len(pad) < 2:
            return
        self.fields += 1
        first, second = pad[-2], pad[-1]
        indicator = (first >> 4) & 0x03
        if first >> 6 or indicator == 0:
            return
        xpad = pad[:-2][::-1]
        with_list = bool(second & 0x02)
        if indicator == 1:  # short X-PAD: 4 bytes
            if len(xpad) < 4:
                self._error("xpad-length")
            elif with_list:
                self._sub_field(xpad[0] & 0x1F, xpad[1:4])
            else:
                self._continue(xpad[:4])
        elif indicator == 2:
            if with_list:
                self._variable(xpad)
            else:
                # Without contents indicators the whole field, as long as the one before, continues the last data group.
                self._continue(xpad[:self._field] if self._last else b"")
        else:
            self._error("xpad-indicator")

    def _variable(self, xpad: bytes) -> None:
        contents, at = [], 0
        while at < len(xpad) and len(contents) < 4:
            byte = xpad[at]
            at += 1
            if byte & 0x1F == 0:  # end marker
                break
            contents.append((byte & 0x1F, SUB_FIELD_SIZES[byte >> 5]))
        for application, size in contents:
            if at + size > len(xpad):
                self._error("xpad-length")
                return
            self._sub_field(application, xpad[at:at + size])
            at += size
        self._field = at

    def _continue(self, data: bytes) -> None:
        if self._last and data:
            application = _CONTINUATION.get(self._last[0])
            if application is not None:
                self._sub_field(application, data)

    def _sub_field(self, application: int, data: bytes) -> None:
        self._last = (application, len(data))
        if application == LENGTH_INDICATOR:
            if _crc_ok(data[:4]):
                self._mot_length = (data[0] & 0x3F) << 8 | data[1]
            else:
                self._error("length-indicator-crc")
        elif application == DLS_START:
            self._buffers[DLS_START] = bytearray(data)
            self._dynamic_label()
        elif application == DLS_MORE:
            if DLS_START in self._buffers:
                self._buffers[DLS_START] += data
                self._dynamic_label()
        elif application == MOT_START:
            if self._mot_length is None:
                self._error("mot-without-length")
                self._buffers.pop(MOT_START, None)
                return
            self._buffers[MOT_START] = bytearray(data)
            self._expected, self._mot_length = self._mot_length, None
            self._mot_group()
        elif application == MOT_MORE:
            if MOT_START in self._buffers:
                self._buffers[MOT_START] += data
                self._mot_group()

    def _mot_group(self) -> None:
        buffer = self._buffers[MOT_START]
        if len(buffer) >= self._expected:
            group = bytes(self._buffers.pop(MOT_START)[:self._expected])
            self._data_group(group)

    # Dynamic label --------------------------------------------------------------------------------

    def _dynamic_label(self) -> None:
        buffer = self._buffers[DLS_START]
        if len(buffer) < 2:
            return
        command = bool(buffer[0] & 0x10)
        if command:
            size = (buffer[1] & 0x0F) + 1 if buffer[0] & 0x0F == 2 else 0
        else:
            size = (buffer[0] & 0x0F) + 1
        if len(buffer) < size + 4:
            return
        group = bytes(self._buffers.pop(DLS_START)[:size + 4])
        if not _crc_ok(group):
            self._error("dls-crc")
        elif command:
            self._command(group[0], group[1], group[2:-2])
        else:
            self._segment(group[0], group[1], group[2:-2])

    def _segment(self, first: int, second: int, text: bytes) -> None:
        toggle = first >> 7
        if toggle != self._toggle:
            self._toggle, self._segments, self._segment_end = toggle, {}, None
        if first & 0x40:
            number, self._charset = 0, second >> 4
        else:
            number = (second >> 4) & 0x07
        self._segments[number] = text
        if first & 0x20:
            self._segment_end = number
        if self._segment_end is None or any(i not in self._segments for i in range(self._segment_end + 1)):
            return
        raw = b"".join(self._segments[i] for i in range(self._segment_end + 1))
        if self._charset == 15:
            label = raw.decode("utf-8", "replace")
        elif self._charset == 6:
            label = raw.decode("utf-16-be", "replace")
        else:
            label = _text(raw, self._charset)
        entry = {"text": label, "charset": self._charset, "toggle": toggle, "tags": [], "item_toggle": None,
                 "item_running": None}
        last = self.labels[-1] if self.labels else None
        if last is not None and (last["text"], last["toggle"]) == (label, toggle):
            self._current = last
        else:
            self.labels.append(entry)
            self._current = entry

    def _command(self, first: int, second: int, body: bytes) -> None:
        kind = first & 0x0F
        if kind == 1:  # clear display
            self.cleared += 1
            self._current, self._toggle = None, None
        elif kind == 2:
            label = self._current
            if label is None or second >> 7 != label["toggle"] or not body or body[0] >> 4:
                return  # a command for another label, or a command this reader does not know
            count = (body[0] & 0x03) + 1
            if len(body) != 1 + 3 * count:
                self._error("dl-plus-length")
                return
            tags = []
            for at in range(1, len(body), 3):
                content, start, more = body[at] & 0x7F, body[at + 1] & 0x7F, body[at + 2] & 0x7F
                if content == 0:
                    continue  # dummy tag
                if start + more >= len(label["text"]):
                    self._error("dl-plus-range")
                    continue
                tags.append({"content_type": content, "name": TAG_NAMES.get(content, str(content)),
                             "text": label["text"][start:start + more + 1]})
            label.update(tags=tags, item_toggle=bool(body[0] & 0x08), item_running=bool(body[0] & 0x04))
        else:
            self._error("dls-command")

    # MOT ------------------------------------------------------------------------------------------

    def _data_group(self, group: bytes) -> None:
        if not group or not group[0] & 0x40 or not _crc_ok(group):
            self._error("mot-crc")
            return
        flags, kind, at = group[0], group[0] & 0x0F, 2
        body = group[:-2]
        try:
            if flags & 0x80:
                at += 2  # extension field
            last, number = True, 0
            if flags & 0x20:
                last, number = bool(body[at] & 0x80), (body[at] & 0x7F) << 8 | body[at + 1]
                at += 2
            ident = None
            if flags & 0x10:
                access = body[at]
                if access & 0x10:
                    ident = body[at + 1] << 8 | body[at + 2]
                at += 1 + (access & 0x0F)
            size = (body[at] & 0x1F) << 8 | body[at + 1]
            data = body[at + 2:at + 2 + size]
        except IndexError:
            self._error("mot-group")
            return
        if kind not in (3, 4) or ident is None or len(data) != size:
            self._error("mot-unsupported")  # directory mode, scrambling and other forms are not read
            return
        if ident not in self._objects:
            while len(self._objects) >= MAX_OBJECTS:
                self._objects.pop(next(iter(self._objects)))
            self._objects[ident] = {3: {}, 4: {}, "last": {}}
        entry = self._objects[ident]
        if sum(len(part) for part in entry[kind].values()) + size > MAX_BODY:
            self._error("mot-too-large")
            return
        entry[kind][number] = data
        if last:
            entry["last"][kind] = number
        self._complete(ident)

    def _complete(self, ident: int) -> None:
        entry = self._objects[ident]
        parts = {}
        for kind in (3, 4):
            end = entry["last"].get(kind)
            if end is None or any(i not in entry[kind] for i in range(end + 1)):
                return
            parts[kind] = b"".join(entry[kind][i] for i in range(end + 1))
        del self._objects[ident]
        head, body = parts[3], parts[4]
        if len(head) < 7:
            self._error("mot-header")
            return
        core = int.from_bytes(head[:7], "big")
        body_size, header_size = core >> 28, (core >> 15) & 0x1FFF
        content, subtype = (core >> 9) & 0x3F, core & 0x1FF
        if header_size != len(head) or body_size != len(body):
            self._error("mot-size")
            return
        key = (ident, body)
        if key in self._seen:
            return
        self._seen.add(key)
        name = self._content_name(head[7:])
        extension, magic = IMAGES.get(subtype, ("bin", b"")) if content == 2 else ("bin", b"")
        if magic and not body.startswith(magic):
            self._error("mot-content")
        stem = _safe_name(name.rsplit(".", 1)[0] if "." in name else name) or "picture"
        self.slides.append({"transport_id": ident, "name": name, "content_type": content, "content_subtype": subtype,
                            "bytes": len(body), "file": f"slide-{len(self.slides) + 1:03d}-{stem}.{extension}",
                            "data": body})

    def _content_name(self, extension: bytes) -> str:
        at = 0
        while at < len(extension):
            indicator, parameter = extension[at] >> 6, extension[at] & 0x3F
            at += 1
            if indicator == 3:
                if at >= len(extension):
                    break
                size = extension[at] & 0x7F
                if extension[at] & 0x80:
                    if at + 1 >= len(extension):
                        break
                    size = size << 8 | extension[at + 1]
                    at += 1
                at += 1
            else:
                size = (0, 1, 4)[indicator]
            value = extension[at:at + size]
            at += size
            if parameter == 0x0C and value:  # ContentName: a character set byte and the name
                charset = value[0] >> 4
                return value[1:].decode("utf-8" if charset == 15 else "latin-1", "replace")
        return ""
