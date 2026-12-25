# =============================================================================
# SYNWAVE - src/synwave_tools/frames.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""What the ETI and EDI analyzers share: a logical frame, the checks over a series of them and the report."""
from __future__ import annotations

from synwave_tools.fic import CAPACITY_UNITS, FIB_BYTES, UEP_TABLE, Ensemble, eep_capacity_units

TICKS_PER_SECOND = 16_384_000      # unit of the time stamps
TICKS_PER_FRAME = TICKS_PER_SECOND * 24 // 1000
LABEL_FRAMES = 84                  # about two seconds: by then every label and MCI must have been seen
NOTE = "Analysis of a data stream. It says nothing about radio signals or hardware."


# Plain classes: `dataclasses` alone would take longer to import than a short stream takes to analyze.
class Stream:
    __slots__ = ("scid", "sad", "tpl", "data")

    def __init__(self, scid: int, sad: int, tpl: int, data: bytes) -> None:
        self.scid, self.sad, self.tpl, self.data = scid, sad, tpl, data


class Frame:
    """One logical frame. `count` is the frame count as carried (modulo 250 in ETI, modulo 5000 in EDI), `seconds` those
    since 2000 (EDI only), `mnsc` the multiplex network signalling channel, `sync` the synchronisation word (ETI only)."""

    __slots__ = ("count", "count_modulus", "frame_phase", "mode_id", "stat", "fic", "streams", "tsta", "seconds", "utco",
                 "mnsc", "sync")

    def __init__(self, count: int, count_modulus: int, frame_phase: int, mode_id: int, stat: int, fic: bytes,
                 streams: list | None = None, tsta: int | None = None, seconds: int | None = None, utco: int = 0,
                 mnsc: int | None = None, sync: int | None = None) -> None:
        self.count, self.count_modulus, self.frame_phase = count, count_modulus, frame_phase
        self.mode_id, self.stat, self.fic = mode_id, stat, fic
        self.streams = [] if streams is None else streams
        self.tsta, self.seconds, self.utco, self.mnsc, self.sync = tsta, seconds, utco, mnsc, sync


class Issues:
    """Problems by code and message, with how often and where first. Severity is error, warning or info."""

    def __init__(self) -> None:
        self.found: dict[str, dict] = {}

    def add(self, severity: str, code: str, message: str, frame: int | None = None, count: int = 1) -> None:
        entry = self.found.get((code, message))
        if entry is None:
            entry = self.found[code, message] = {"severity": severity, "code": code, "message": message, "count": 0,
                                        "first_frame": frame}
        entry["count"] += count

    def count(self, severity: str) -> int:
        return sum(1 for entry in self.found.values() if entry["severity"] == severity)


class Checker:
    """Feed it the logical frames in order, then ask for `report()`."""

    def __init__(self, issues: Issues | None = None) -> None:
        self.issues = issues or Issues()
        self.ensemble = Ensemble()
        self.frames = 0
        self.previous: Frame | None = None
        self.streams: dict[int, dict] = {}
        self.stamped = 0
        self.first_time: tuple | None = None
        self.last_time: tuple | None = None

    def gap(self) -> None:
        """Frames are known to be missing before the next one: do not report its counters again."""
        self.previous = None

    def feed(self, frame: Frame) -> None:
        number = self.frames
        self.frames += 1
        add = self.issues.add
        if frame.stat != 0xFF:
            add("warning", "stat", f"the frame carries the error status 0x{frame.stat:02X}", number)
        self._sequence(frame, number)
        self._time(frame, number)
        self._streams(frame, number)
        self._fic(frame, number)
        self.previous = frame

    def _sequence(self, frame: Frame, number: int) -> None:
        before = self.previous
        if before is None:
            return
        if frame.count != (before.count + 1) % frame.count_modulus:
            self.issues.add("error", "frame-count", "the frame count does not follow the previous one", number)
        if frame.frame_phase != (before.frame_phase + 1) % 8:
            self.issues.add("error", "frame-phase", "the frame phase does not follow the previous one", number)
        if frame.mode_id != before.mode_id:
            self.issues.add("error", "mode-changed", "the transmission mode changed", number)

    def _time(self, frame: Frame, number: int) -> None:
        if frame.tsta is None:
            return
        if frame.tsta >= TICKS_PER_SECOND:
            self.issues.add("error", "tist-range", "a time stamp is a second or more", number)
            return
        self.stamped += 1
        now = (frame.seconds, frame.tsta, frame.utco)
        self.first_time = self.first_time or now
        self.last_time = now
        before = self.previous
        if before is None or before.tsta is None:
            return
        if frame.seconds is None or before.seconds is None:
            wrong = (frame.tsta - before.tsta) % TICKS_PER_SECOND != TICKS_PER_FRAME
        else:
            step = (frame.seconds - before.seconds) * TICKS_PER_SECOND + frame.tsta - before.tsta
            wrong = step != TICKS_PER_FRAME
        if wrong:
            self.issues.add("warning", "tist-step", "a time stamp is not 24 ms after the previous one", number)

    def _streams(self, frame: Frame, number: int) -> None:
        ids = [s.scid for s in frame.streams]
        if len(ids) != len(set(ids)):
            self.issues.add("error", "duplicate-sub-channel", "a sub-channel appears twice in a frame", number)
        for stream in frame.streams:
            shape = (stream.sad, stream.tpl, len(stream.data))
            known = self.streams.get(stream.scid)
            if known is None:
                known = self.streams[stream.scid] = {"shape": shape, "frames": 0, "silent": 0}
            elif known["shape"] != shape:
                self.issues.add("warning", "stream-changed", "address, protection or size of a sub-channel changed", number)
                known["shape"] = shape
            known["frames"] += 1
            if not any(stream.data):
                known["silent"] += 1

    def _fic(self, frame: Frame, number: int) -> None:
        for at in range(0, len(frame.fic), FIB_BYTES):
            self.ensemble.feed(frame.fic[at:at + FIB_BYTES])
            for code, message in self.ensemble.problems:
                self.issues.add("warning" if code == "configuration-changed" else "error", code, message, number)
            count = self.ensemble.cif_count
            if count is not None and count % frame.count_modulus != frame.count:
                self.issues.add("warning", "cif-count-mismatch", "FIG 0/0 and the frame count disagree", number)

    def _finish(self) -> list[dict]:
        """Checks of the whole series. Returns the description of the sub-channels."""
        add = self.issues.add
        ensemble = self.ensemble
        long_enough = self.frames >= LABEL_FRAMES
        severity = "error" if long_enough else "info"
        if not self.frames:
            add("error", "no-frames", "no frame could be read")
            return []
        if ensemble.eid is None:
            add(severity, "no-ensemble-information", "no FIG 0/0 was found")
        if ensemble.label is None:
            add(severity, "no-ensemble-label", "the ensemble label was not found")
        elif ensemble.eid is not None and ensemble.eid_of_label != ensemble.eid:
            add("error", "ensemble-id", "the ensemble label names another ensemble identifier")
        table = []
        used: list[tuple[int, int, int]] = []
        for ident in sorted(set(self.streams) | set(ensemble.sub_channels)):
            stream, info = self.streams.get(ident), ensemble.sub_channels.get(ident)
            row: dict = {"id": ident}
            if stream is None:
                add("error", "sub-channel-without-data", f"FIG 0/1 describes sub-channel {ident}, the frames do not carry it")
            else:
                sad, tpl, size = stream["shape"]
                row.update(start=sad, tpl=tpl, bytes_per_frame=size, bitrate_kbps=size * 8 // 24,
                           frames=stream["frames"], silent_frames=stream["silent"])
                if stream["silent"] == stream["frames"]:
                    add("info", "silent-sub-channel", f"sub-channel {ident} carries only zeros")
            if info is None:
                add(severity, "sub-channel-not-described", f"the frames carry sub-channel {ident}, FIG 0/1 does not describe it")
            else:
                row["fig"] = info
                if info["form"] == "long":
                    used.append((info["start"], info["size"], ident))
                elif not info["table_switch"]:
                    used.append((info["start"], UEP_TABLE[info["table_index"]][2], ident))
            if stream is not None and info is not None:
                self._compare(ident, row, info)
            table.append(row)
        end = 0
        for start, size, ident in sorted(used):
            if start < end:
                add("error", "capacity-overlap", f"sub-channel {ident} overlaps another one")
            end = max(end, start + size)
        if end > CAPACITY_UNITS:
            add("error", "capacity-exceeded", "the sub-channels need more than 864 capacity units")
        if not ensemble.services:
            add(severity, "no-services", "no service was found")
        for sid, service in sorted(ensemble.services.items()):
            if "components" not in service:
                add(severity, "service-not-described", f"service {sid:04X} has no FIG 0/2")
            if "label" not in service:
                add(severity, "no-service-label", f"service {sid:04X} has no label")
            for part in service.get("components", []):
                if "sub_channel" in part and part["sub_channel"] not in ensemble.sub_channels:
                    add(severity, "component-without-sub-channel", f"service {sid:04X} uses an unknown sub-channel")
        return table

    def _compare(self, ident: int, row: dict, info: dict) -> None:
        add = self.issues.add
        if info["start"] != row["start"]:
            add("error", "start-address", f"sub-channel {ident}: FIG 0/1 and the frame give different start addresses")
        if info["form"] != "long":
            if info["table_switch"]:
                return  # no table is defined for this switch
            bitrate, level, _ = UEP_TABLE[info["table_index"]]
            if bitrate != row["bitrate_kbps"]:
                add("error", "sub-channel-size", f"sub-channel {ident}: the size in FIG 0/1 does not match the bytes per frame")
            if row["tpl"] != 0x10 | (level - 1):
                add("error", "protection", f"sub-channel {ident}: the protection of the frame and of FIG 0/1 differ")
            return
        units = eep_capacity_units(row["bitrate_kbps"], info["option"], info["level"])
        if units != info["size"]:
            add("error", "sub-channel-size", f"sub-channel {ident}: the size in FIG 0/1 does not match the bytes per frame")
        if row["tpl"] != 0x20 | info["option"] << 2 | (info["level"] - 1):
            add("error", "protection", f"sub-channel {ident}: the protection of the frame and of FIG 0/1 differ")

    def report(self, kind: str, extra: dict | None = None) -> dict:
        sub_channels = self._finish()
        ensemble = self.ensemble
        order = {"error": 0, "warning": 1, "info": 2}
        time = {"stamped_frames": self.stamped}
        for name, value in (("first", self.first_time), ("last", self.last_time)):
            if value is not None:
                seconds, tsta, utco = value
                time[name] = {"tsta": tsta}
                if seconds is not None:
                    time[name].update(seconds_since_2000=seconds, tai_utc=utco + 32)
        out = {
            "tool": "synwave-tools", "format": kind, "note": NOTE,
            "result": "FAIL" if self.issues.count("error") else "PASS",
            "errors": self.issues.count("error"), "warnings": self.issues.count("warning"), "frames": self.frames,
            "ensemble": {"eid": ensemble.eid, "label": ensemble.label, "short_label": ensemble.short_label,
                         **ensemble.information},
            "sub_channels": sub_channels,
            "services": [{"sid": sid, **service} for sid, service in sorted(ensemble.services.items())],
            "time": time,
            "fig_counts": dict(sorted(ensemble.fig_counts.items())),
            "issues": sorted(self.issues.found.values(), key=lambda e: (order[e["severity"]], e["code"])),
        }
        out.update(extra or {})
        return out


def printable(text: str) -> str:
    """Labels come from the stream: control characters must not reach the terminal."""
    return "".join(c if c.isprintable() else " " for c in text)


def text_report(report: dict) -> str:
    ensemble = report["ensemble"]
    eid = "unknown" if ensemble["eid"] is None else f"{ensemble['eid']:04X}"
    lines = [f"{report['format']}: {report['frames']} frames ({report['frames'] * 24 / 1000:.3f} s)",
             f"ensemble {eid} {printable(ensemble['label'] or '(no label)')}", "", "sub-channels:"]
    for row in report["sub_channels"]:
        info = row.get("fig", {})
        protection = (f"EEP level {info['level']}-{'AB'[info['option']] if info['option'] < 2 else '?'}, {info['size']} CU"
                      if info.get("form") == "long" else "UEP" if info else "not described")
        lines.append(f"  {row['id']:2}  start {row.get('start', '-')!s:>4}  {row.get('bitrate_kbps', '-')!s:>4} kbit/s  {protection}"
                     f"  silent {row.get('silent_frames', '-')}/{row.get('frames', '-')}")
    lines.append("services:")
    for service in report["services"]:
        parts = ", ".join(str(p.get("sub_channel", f"SCId {p.get('service_component')}")) for p in service.get("components", []))
        lines.append(f"  {service['sid']:04X}  {printable(service.get('label', '(no label)')):16}  sub-channels: {parts or '-'}")
    lines.append(f"time stamps: {report['time']['stamped_frames']} of {report['frames']} frames")
    lines.append("FIGs: " + ", ".join(f"{name} x{count}" for name, count in report["fig_counts"].items()))
    for name, value in report.get("transport", {}).items():
        lines.append(f"{name.replace('_', ' ')}: {value}")
    lines.append("")
    for issue in report["issues"]:
        where = "" if issue["first_frame"] is None else f", first at frame {issue['first_frame']}"
        lines.append(f"{issue['severity'].upper():7} {issue['code']}: {issue['message']} (x{issue['count']}{where})")
    lines.append(f"{report['format'].upper()}={report['result']} errors={report['errors']} warnings={report['warnings']}")
    lines.append(report["note"])
    return "\n".join(lines)
