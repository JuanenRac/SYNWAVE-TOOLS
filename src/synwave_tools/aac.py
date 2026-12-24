# =============================================================================
# SYNWAVE - src/synwave_tools/aac.py
# Copyright (C) 2026 JuanenRac (Electro Hobby 3D) <electrohobby3d@gmail.com>
# GPL-3.0-or-later - see LICENSE
# =============================================================================
"""The AAC sound of DAB+ through libfaad2 (FAAD2, GPL-2.0-or-later), a library of the system.

Nothing of it is part of this repository: it is loaded when it is installed (Debian and Ubuntu: `apt install libfaad2`),
and the SYNWAVE_FAAD environment variable can name its file. Without it the receiver still reads labels and pictures.
AAC may need a patent licence where you use it.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import os

from synwave_tools.loas import audio_specific_config

_NAMES = ("libfaad.so.2", "libfaad-2.dll", "libfaad2.dll", "faad.dll", "libfaad.2.dylib")
_S16 = 1  # FAAD_FMT_16BIT


class _Configuration(ctypes.Structure):
    _fields_ = [("defObjectType", ctypes.c_ubyte), ("defSampleRate", ctypes.c_ulong), ("outputFormat", ctypes.c_ubyte),
                ("downMatrix", ctypes.c_ubyte), ("useOldADTSFormat", ctypes.c_ubyte),
                ("dontUpSampleImplicitSBR", ctypes.c_ubyte)]


class _FrameInfo(ctypes.Structure):
    # Only the first fields are read; the room after them holds what each version of the library adds.
    _fields_ = [("bytesconsumed", ctypes.c_ulong), ("samples", ctypes.c_ulong), ("channels", ctypes.c_ubyte),
                ("error", ctypes.c_ubyte), ("samplerate", ctypes.c_ulong), ("rest", ctypes.c_ubyte * 512)]


class AacError(ValueError):
    pass


def load():
    """The library, or None when this computer does not have it."""
    named = os.environ.get("SYNWAVE_FAAD")
    candidates = [named] if named else [ctypes.util.find_library("faad"), *_NAMES]
    for name in candidates:
        if not name:
            continue
        try:
            library = ctypes.CDLL(name)
            library.NeAACDecOpen.restype = ctypes.c_void_p
        except (OSError, AttributeError):
            continue
        handle = ctypes.c_void_p
        library.NeAACDecClose.argtypes = [handle]
        library.NeAACDecGetCurrentConfiguration.argtypes = [handle]
        library.NeAACDecGetCurrentConfiguration.restype = ctypes.POINTER(_Configuration)
        library.NeAACDecSetConfiguration.argtypes = [handle, ctypes.POINTER(_Configuration)]
        library.NeAACDecSetConfiguration.restype = ctypes.c_ubyte
        library.NeAACDecInit2.argtypes = [handle, ctypes.c_char_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong),
                                          ctypes.POINTER(ctypes.c_ubyte)]
        library.NeAACDecInit2.restype = ctypes.c_byte
        library.NeAACDecDecode.argtypes = [handle, ctypes.POINTER(_FrameInfo), ctypes.c_char_p, ctypes.c_ulong]
        library.NeAACDecDecode.restype = ctypes.c_void_p
        return library
    return None


class Decoder:
    """One programme: access units in, signed 16 bit samples out, channels interleaved."""

    def __init__(self, library, dac_rate_hz: int, sbr: bool, stereo: bool) -> None:
        self.library = library
        self.settings = (dac_rate_hz, sbr, stereo)
        self.handle = library.NeAACDecOpen()
        if not self.handle:
            raise AacError("libfaad2 could not open a decoder")
        configuration = library.NeAACDecGetCurrentConfiguration(self.handle)
        configuration.contents.outputFormat = _S16
        library.NeAACDecSetConfiguration(self.handle, configuration)
        asc = audio_specific_config(dac_rate_hz, sbr, stereo)
        rate, channels = ctypes.c_ulong(), ctypes.c_ubyte()
        if library.NeAACDecInit2(self.handle, asc, len(asc), ctypes.byref(rate), ctypes.byref(channels)) < 0:
            self.close()
            raise AacError("this libfaad2 does not take the settings of DAB+ (frames of 960 samples)")

    def decode(self, unit: bytes) -> tuple[bytes, int, int] | None:
        """(samples, sample rate, channels) of one access unit; None when it gave no sound."""
        info = _FrameInfo()
        data = unit + bytes(64)  # the library may look a little past the end
        samples = self.library.NeAACDecDecode(self.handle, ctypes.byref(info), data, len(unit))
        if info.error:
            raise AacError("libfaad2 cannot decode an access unit")
        if not samples or not info.samples or not info.channels:
            return None
        return ctypes.string_at(samples, 2 * info.samples), info.samplerate, info.channels

    def close(self) -> None:
        if self.handle:
            self.library.NeAACDecClose(self.handle)
            self.handle = None
