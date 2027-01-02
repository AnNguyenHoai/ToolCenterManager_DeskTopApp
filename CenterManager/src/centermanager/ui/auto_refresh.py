# -*- coding: utf-8 -*-
"""Read the open page again when somebody else has changed what it shows (D-018).

A page declares in ``SHOWN_AREAS`` which areas of the data it shows. A page or dialog
in which the user enters something also has ``has_unsaved_input()`` and is never read
again over it: it offers the new data with a line instead.
"""
from __future__ import annotations

import logging
import math
import time
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QWidget
from shiboken6 import isValid

from centermanager.events.server_events import ServerDataChanged
from centermanager.ui.background import action_is_waiting
from centermanager.ui.find_widgets import top_level_widgets
from centermanager.ui.view_state import ViewState

if TYPE_CHECKING:
    from centermanager.ui.remote_main_window import RemoteMainWindow

logger = logging.getLogger(__name__)

# Between two automatic refreshes, whatever happens on the server.
SECONDS_BETWEEN = 5.0
# How often to look whether the user has finished what the refresh waits for.
_LOOK_AGAIN_MS = 250


def has_unsaved_input(page: QWidget) -> bool:
    check = getattr(page, "has_unsaved_input", None)
    return check is not None and check()


class AutoRefresh(QObject):
    """Refreshes the visible page of the main window; the others read when opened."""

    def __init__(self, window: RemoteMainWindow, event_bus) -> None:
        super().__init__(window)
        self._window = window
        # Pages that show old data; only the visible one and pages with unsaved input stay.
        self._outdated: list[QWidget] = []
        self._last = -math.inf
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._refresh_if_possible)
        self._event_bus = event_bus
        event_bus.register(ServerDataChanged, self._on_changed)

    def stop(self) -> None:
        self._event_bus.unregister(ServerDataChanged, self._on_changed)
        self._timer.stop()
        self._outdated.clear()

    def page_was_loaded(self, page: QWidget) -> None:
        """The user has asked for the new data."""
        self._outdated = [item for item in self._outdated if item is not page]

    def _on_changed(self, event: ServerDataChanged) -> None:
        for dialog in self._open_dialogs():
            # Never read again over a dialog; those with an own line are open for long.
            if event.areas & getattr(dialog, "SHOWN_AREAS", frozenset()):
                dialog.new_data_line.announce()
        page = self._window.visible_page()
        if event.areas & getattr(page, "SHOWN_AREAS", frozenset()) and page not in self._outdated:
            self._outdated.append(page)
        if self._outdated and not self._timer.isActive():
            self._timer.start(0)

    @staticmethod
    def _open_dialogs() -> list[QDialog]:
        return [
            item for item in top_level_widgets()
            if isinstance(item, QDialog) and item.isVisible()
        ]

    def _user_is_busy(self) -> bool:
        loader = self._window.page_loader
        return self._user_is_acting() or (loader is not None and loader.is_loading())

    def _user_is_acting(self) -> bool:
        return (
            self._window.isMinimized()
            or bool(self._open_dialogs())
            or QApplication.activePopupWidget() is not None
            or action_is_waiting()
            or QApplication.mouseButtons() != Qt.MouseButton.NoButton
        )

    def _refresh_if_possible(self) -> None:
        visible = self._window.visible_page()
        self._outdated = [
            page for page in self._outdated
            if isValid(page) and (page is visible or has_unsaved_input(page))
        ]
        outdated = visible in self._outdated
        unsaved = outdated and has_unsaved_input(visible)
        if unsaved:
            self._window.new_data_line.announce()
        else:
            self._window.new_data_line.hide()
        if not self._outdated:
            return
        wait = self._last + SECONDS_BETWEEN - time.monotonic()
        if not outdated or unsaved or self._user_is_busy():
            self._timer.start(_LOOK_AGAIN_MS)
        elif wait > 0:
            self._timer.start(math.ceil(wait * 1000))
        else:
            self._refresh(visible)

    def _try_again(self, page: QWidget) -> None:
        if isValid(page) and page not in self._outdated:
            self._outdated.append(page)
        self._timer.start(_LOOK_AGAIN_MS)

    def _refresh(self, page: QWidget) -> None:
        self._last = time.monotonic()
        self.page_was_loaded(page)
        loader = self._window.page_loader
        view = ViewState(page) if loader is None else None
        try:
            if loader is not None:
                with loader.quietly(
                    may_fill=lambda: not (self._user_is_acting() or has_unsaved_input(page)),
                    given_up=lambda: self._try_again(page),
                ):
                    self._window.reload_current_page()
            else:
                self._window.reload_current_page()
        except Exception:
            # Nobody has asked for this, so the page reports it when the user does.
            logger.exception("The automatic refresh failed")
        if view is not None:
            view.restore()
        if self._outdated:
            self._timer.start(_LOOK_AGAIN_MS)


__all__ = ["SECONDS_BETWEEN", "AutoRefresh", "has_unsaved_input"]
