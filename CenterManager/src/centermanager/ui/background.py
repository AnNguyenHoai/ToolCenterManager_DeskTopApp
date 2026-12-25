# -*- coding: utf-8 -*-
"""Work that would freeze the window, in a thread of its own.

Only for files in server mode, those made from what services return included (TECH-110c):
every other service call stays on the GUI thread.
"""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any, Optional

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

logger = logging.getLogger(__name__)


class _GuiThread(QObject):
    """Runs what other threads hand over; lives as long as the application."""

    _handed_over = Signal(object)

    def __init__(self, parent: QObject) -> None:
        super().__init__(parent)
        self._handed_over.connect(self._run, Qt.ConnectionType.QueuedConnection)

    def call(self, function: Callable[[], None]) -> None:
        try:
            self._handed_over.emit(function)
        except RuntimeError:
            logger.info("A background task ended after the application")

    def _run(self, function: Callable[[], None]) -> None:
        function()


_gui_thread: Optional[_GuiThread] = None


def run_in_background(
    owner: QWidget,
    work: Callable[[], Any],
    done: Callable[[Any], None],
    failed: Callable[[Exception], None],
    *,
    orphaned: Optional[Callable[[Optional[Exception], Any], None]] = None,
) -> None:
    """Run ``work`` in a thread, then ``done`` or ``failed`` on the GUI thread.

    If ``owner`` has been deleted in the meantime, only ``orphaned`` is called, with
    the error or None and the result; it must not use the widget.
    """
    global _gui_thread
    if _gui_thread is None or not isValid(_gui_thread):
        _gui_thread = _GuiThread(QApplication.instance())
    gui_thread = _gui_thread

    def deliver(error: Optional[Exception], result: Any) -> None:
        if not isValid(owner):
            if orphaned is not None:
                orphaned(error, result)
        elif error is not None:
            failed(error)
        else:
            done(result)

    def run() -> None:
        error, result = None, None
        try:
            result = work()
        except Exception as exc:
            error = exc
        gui_thread.call(lambda: deliver(error, result))

    # A daemon: closing the app does not wait for a slow transfer.
    threading.Thread(target=run, name="file-transfer", daemon=True).start()


__all__ = ["run_in_background"]
