# =============================================================================
# SYNWAVE - src/synwave_tools/native.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The player's way to `synwave-rx`, the native receiver: it decodes one service and gives the sound as WAV on its standard
output, and says the dynamic label, the slideshow pictures and the level on standard error. Data streams only, no radio.

The program is the file named by the SYNWAVE_RX environment variable (empty: none), or `synwave-rx` of the PATH."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from synwave_tools import eti
from synwave_tools.receiver import edi_pieces

HEADER_BYTES = 44       # of the WAV that synwave-rx writes
BLOCK = 16384           # about 85 ms of 48 kHz stereo
ENOUGH_LEVEL = 0.5      # seconds of sound between two level lines
_PEAK = re.compile(r"(-?\d+(?:\.\d+)?) peak")
_PICTURE = re.compile(r"picture: ([\w.\-]+) \(\d+ bytes\)$", re.ASCII)


def find_program() -> str | None:
    named = os.environ.get("SYNWAVE_RX")
    if named is not None:
        return named if named and Path(named).is_file() else None
    return shutil.which("synwave-rx")


def pieces(source, kind: str | None):
    """What the input has, in blocks `synwave-rx` can be given: whole datagrams, whole EDI pieces or ETI(NI) frames, so that a
    stream taken up in the middle starts at the beginning of one of them. `kind` is "edi", "eti" or None (look)."""
    if source.datagrams:
        yield from iter(source.some, b"")
        return
    if kind is None:
        kind = "edi" if source.peek(2) in (b"AF", b"PF") else "eti"
    if kind == "edi":
        class Blocks:  # edi_pieces reads blocks: give it what is there, not after a full block
            def read(self, _size):
                return source.some()

        # What comes before the first mark is handed on too by edi_pieces: synwave-rx would take it for ETI(NI).
        yield from (piece for piece in edi_pieces(Blocks()) if piece[:2] in (b"AF", b"PF"))
    else:
        yield from iter(lambda: source.read(eti.FRAME_BYTES), b"")


class Decoding:
    """One `synwave-rx` playing a service. `source` is the path of a file, or a `transport.Source` whose data is handed on
    through standard input. `on_news(name, value)` is called from another thread with "label", "picture" (the bytes),
    "level" (peak of each channel in dBFS) and "no_aac"."""

    def __init__(self, program: str, service: str, source, kind: str | None, on_news) -> None:
        self.folder = tempfile.TemporaryDirectory(prefix="synwave-rx-")
        self.on_news = on_news
        self.said: list[str] = []
        self.stopping = threading.Event()
        path = os.path.abspath(source) if isinstance(source, str) else None
        command = [program, path or "-", "--service", service, "--wav", "-", "--out", self.folder.name,
                   "--meter", str(ENOUGH_LEVEL)]
        try:
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL if path else subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        except OSError:
            self.folder.cleanup()
            raise
        self.threads = [threading.Thread(target=self._news, daemon=True)]
        if path is None:
            self.threads.append(threading.Thread(target=self._feed, args=(source, kind), daemon=True))
        for thread in self.threads:
            thread.start()

    def _feed(self, source, kind: str | None) -> None:
        try:
            for data in pieces(source, kind):
                if self.stopping.is_set():
                    break
                self.process.stdin.write(data)
                self.process.stdin.flush()
        except (OSError, ValueError):
            pass  # the receiver has ended, or the source was closed
        finally:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass

    def _news(self) -> None:
        for raw in self.process.stderr:
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            if line.startswith("label: "):
                self.on_news("label", line[len("label: "):])
            elif line.startswith("level "):
                peaks = [float(value) for value in _PEAK.findall(line)]
                if peaks:
                    self.on_news("level", peaks)
            elif found := _PICTURE.match(line):
                path = Path(self.folder.name) / found[1]
                try:
                    data = path.read_bytes()
                    path.unlink()  # a stream without end must not fill the disk
                except OSError:
                    continue
                self.on_news("picture", data)
            else:
                if "no-aac-decoder" in line:
                    self.on_news("no_aac", True)
                self.said = [*self.said[-20:], line]

    def header(self) -> bytes:
        """The header of the WAV, once there is sound; less than HEADER_BYTES when there will be none."""
        return self.process.stdout.read(HEADER_BYTES)

    def sound(self):
        """The samples as they are decoded."""
        while data := self.process.stdout.read1(BLOCK):
            yield data

    def finish(self) -> None:
        """Waits for the program to end by itself and for all it said."""
        self.process.wait()
        self.threads[0].join()

    def close(self, wait: float = 5.0) -> None:
        self.stopping.set()
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        for thread in self.threads:
            thread.join(wait)  # the feeder of a live input ends with its next block
        self.process.stdout.close()
        self.process.stderr.close()
        self.folder.cleanup()
