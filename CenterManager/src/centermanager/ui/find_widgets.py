# -*- coding: utf-8 -*-
"""Look through the widgets of a page."""
from __future__ import annotations

import gc
from typing import TypeVar

from PySide6.QtCore import QObject

_Kind = TypeVar("_Kind", bound=QObject)


def widgets_in(parent: QObject, kind: type[_Kind]) -> list[_Kind]:
    """``parent.findChildren(kind)``, without Python tidying up meanwhile.

    A closed dialog stays a child of its page until Python's garbage collector deletes it.
    If that happens while Qt goes through the children, Qt follows a pointer to a widget
    that is gone, and the program ends without a word.
    """
    paused = gc.isenabled()
    gc.disable()
    try:
        return parent.findChildren(kind)
    finally:
        if paused:
            gc.enable()


__all__ = ["widgets_in"]
