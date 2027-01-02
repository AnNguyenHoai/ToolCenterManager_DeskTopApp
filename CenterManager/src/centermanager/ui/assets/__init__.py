# -*- coding: utf-8 -*-
"""Pictures of the interface; the packaged app carries them next to this module."""
from pathlib import Path

_FOLDER = Path(__file__).resolve().parent

LOGO = "logo-antechkids.png"
LOGO_MARK = "logo-mark.png"


def asset_path(name: str) -> str:
    """With forward slashes, as a stylesheet needs them on Windows too."""
    return (_FOLDER / name).as_posix()


__all__ = ["LOGO", "LOGO_MARK", "asset_path"]
