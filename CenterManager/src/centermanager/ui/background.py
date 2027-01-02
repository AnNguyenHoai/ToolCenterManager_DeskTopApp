# -*- coding: utf-8 -*-
"""Work that would freeze the window, in a thread of its own.

For the sign-in, for what a page reads (``page_loading``), for what the user does on it
(``background_action``) and for files in server mode, those made from what services return
included (TECH-110c).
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
# What closing the app would cut off: one text for each. Only the GUI thread touches it.
_unfinished: dict[object, str] = {}


# Actions of the user that hold their window until the server has answered.
_waiting_actions: set[object] = set()


def set_waiting(action: object, waiting: bool) -> None:
    if waiting:
        _waiting_actions.add(action)
    else:
        _waiting_actions.discard(action)


def action_is_waiting() -> bool:
    """Whether a page must leave its rows alone, because an action speaks of them."""
    return bool(_waiting_actions)


def unfinished_work() -> list[str]:
    """What the user has started and is still running, as the screens call it."""
    return list(_unfinished.values())


def abandon_unfinished_work() -> None:
    """The user closes the app in spite of it, so its end is not reported any more."""
    _unfinished.clear()


def run_in_background(
    owner: QWidget,
    work: Callable[[], Any],
    done: Callable[[Any], None],
    failed: Callable[[Exception], None],
    *,
    started_by_user: Optional[str] = None,
    orphaned: Optional[Callable[[Optional[Exception], Any], None]] = None,
    name: str = "file-transfer",
) -> threading.Thread:
    """Run ``work`` in a thread, then ``done`` or ``failed`` on the GUI thread.

    If ``owner`` has been deleted in the meantime, only ``orphaned`` is called, with
    the error or None and the result; it must not use the widget.

    ``started_by_user`` says what is going on, for the question before the app closes.
    Leave it out for what a screen loads by itself, such as a photo: nothing is lost there.
    """
    global _gui_thread
    if _gui_thread is None or not isValid(_gui_thread):
        _gui_thread = _GuiThread(QApplication.instance())
    gui_thread = _gui_thread
    task = object()

    def deliver(error: Optional[Exception], result: Any) -> None:
        if started_by_user is not None and _unfinished.pop(task, None) is None:
            return  # abandoned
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
    thread = threading.Thread(target=run, name=name, daemon=True)
    thread.start()
    if started_by_user is not None:
        _unfinished[task] = started_by_user  # `deliver` cannot run before this returns.
    return thread


__all__ = [
    "abandon_unfinished_work", "action_is_waiting", "run_in_background", "set_waiting",
    "unfinished_work",
]
