# -*- coding: utf-8 -*-
"""Look through the widgets of a page, or the windows of the app.

A closed dialog lives until Python's garbage collector deletes it. Qt answers these
questions with plain pointers, and turning them into Python objects can start the
collector: if it deletes one of these very widgets, the next pointer leads to a widget
that is gone, and the program ends without a word. So it waits meanwhile.
"""
from __future__ import annotations

import gc
from collections.abc import Callable, Iterable
from typing import TypeVar

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QApplication, QWidget

_Kind = TypeVar("_Kind", bound=QObject)


class _Found(list):
    """Keeps the windows of its widgets, so that none is deleted while it is gone through."""

    def __init__(self, widgets: Iterable[QObject]) -> None:
        super().__init__(widgets)
        self._windows = {item.window() for item in self if isinstance(item, QWidget)}


def _undisturbed(ask: Callable[[], Iterable[QObject]]) -> _Found:
    paused = gc.isenabled()
    gc.disable()
    try:
        return _Found(ask())
    finally:
        if paused:
            gc.enable()


def widgets_in(parent: QObject, kind: type[_Kind], *name: str) -> list[_Kind]:
    """``parent.findChildren(kind)``, or ``(kind, name)``, safe from the collector."""
    return _undisturbed(lambda: parent.findChildren(kind, *name))


def top_level_widgets() -> list[QWidget]:
    """``QApplication.topLevelWidgets()``, safe from the collector."""
    return _undisturbed(QApplication.topLevelWidgets)


__all__ = ["top_level_widgets", "widgets_in"]
