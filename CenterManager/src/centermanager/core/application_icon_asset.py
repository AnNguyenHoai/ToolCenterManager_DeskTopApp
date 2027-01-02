# -*- coding: utf-8 -*-
"""The pixels of the AnTechKids application icon.

``app-icon.ico`` is made from ``logo-mark.png``. This module reads it without Qt or Pillow,
so the window and the Windows executable show the same pixels.
"""
from __future__ import annotations

import struct
from pathlib import Path


APPLICATION_ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)

_ICON_FILE = Path(__file__).resolve().parents[1] / "ui" / "assets" / "app-icon.ico"


def render_application_icon_rgba(size: int) -> bytes:
    """One of ``APPLICATION_ICON_SIZES`` as top-down RGBA bytes."""
    raw = _ICON_FILE.read_bytes()
    count = struct.unpack_from("<HHH", raw, 0)[2]
    for index in range(count):
        entry = struct.unpack_from("<BBBBHHII", raw, 6 + index * 16)
        if (entry[0] or 256) == size:
            return _rgba_of_dib(raw, entry[7], size)
    raise ValueError(f"The application icon has no {size} x {size} picture")


def _rgba_of_dib(raw: bytes, offset: int, size: int) -> bytes:
    """A 32-bit DIB holds its rows from the bottom up, each pixel as BGRA."""
    header_size = struct.unpack_from("<I", raw, offset)[0]
    bits = struct.unpack_from("<H", raw, offset + 14)[0]
    if bits != 32:
        raise ValueError("The application icon must hold 32-bit pictures")
    start, stride = offset + header_size, size * 4
    pixels = bytearray()
    for row in reversed(range(size)):
        pixels += raw[start + row * stride:start + (row + 1) * stride]
    pixels[0::4], pixels[2::4] = pixels[2::4], pixels[0::4]
    return bytes(pixels)


__all__ = ["APPLICATION_ICON_SIZES", "render_application_icon_rgba"]
