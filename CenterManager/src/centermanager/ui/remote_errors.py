# -*- coding: utf-8 -*-
"""One place that tells the user what went wrong between the app and the server.

Screens still report their own domain errors. Problems with the session or the
connection come here, whichever screen made the call, and only here.
"""
from __future__ import annotations

import threading
from typing import Optional, Protocol

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QDialog

from centermanager.client import (
    RemoteHTTPError,
    ServerUnavailable,
    SessionExpired,
    WriteOutcomeUnknown,
)
from centermanager.core.application_identity import DOWNLOAD_PAGE
from centermanager.ui.edit_access import server_mode
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT

SESSION_EXPIRED_TEXT = "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
CONNECTION_LOST_TEXT = "Mất kết nối tới máy chủ. Kiểm tra mạng rồi bấm Thử lại."
UPDATE_REQUIRED_TEXT = (
    "Phiên bản CenterManager này đã cũ, máy chủ không còn hỗ trợ. "
    f"Vui lòng cập nhật: tải và cài bản mới tại {DOWNLOAD_PAGE} rồi mở lại."
)
NOT_LOADED_TITLE = "Chưa tải được dữ liệu"
NOT_LOADED_TEXT = "Danh sách sẽ hiện lại khi kết nối được với máy chủ."
UPGRADE_REQUIRED = 426


def server_error_text(status_code: int) -> str:
    return (
        f"Máy chủ gặp lỗi (mã {status_code}). "
        "Bấm Thử lại; nếu vẫn lỗi, hãy báo quản trị viên."
    )


def connection_error_text(error: Optional[BaseException]) -> Optional[str]:
    """Text for a session, connection or server problem; None for other errors."""
    if isinstance(error, SessionExpired):
        return SESSION_EXPIRED_TEXT
    if isinstance(error, WriteOutcomeUnknown):
        return OUTCOME_UNKNOWN_TEXT
    # ServerUnavailable is also a RemoteHTTPError, so it is tested first.
    if isinstance(error, ServerUnavailable):
        return CONNECTION_LOST_TEXT
    if isinstance(error, RemoteHTTPError):
        if error.status_code == UPGRADE_REQUIRED:
            return UPDATE_REQUIRED_TEXT
        if error.status_code >= 500:
            return server_error_text(error.status_code)
    return None


def shown_by_main_window(error: Optional[BaseException]) -> bool:
    """Whether the main window tells the user about ``error`` already.

    A screen then opens no message of its own, so one problem is one message.
    """
    return server_mode() and connection_error_text(error) is not None


def close_unloaded(dialog: QDialog) -> None:
    """Close a dialog that could not load its record.

    Its constructor loads the record, and ``exec`` opens a dialog that was
    rejected before: an empty form would then be offered for saving.
    """
    if dialog.isVisible():
        dialog.reject()
    else:
        QTimer.singleShot(0, dialog.reject)


def show_not_loaded(table) -> None:
    """Empty a DataTable whose rows could not be read; the main window says why.

    Rows of the previous filter or period would pass for the ones asked for.
    """
    table.set_server_data([], 0, page=1)
    table.set_error(NOT_LOADED_TEXT, title=NOT_LOADED_TITLE)


class RemoteErrorView(Protocol):
    """What the main window offers to show these problems."""

    def ask_to_sign_in_again(self) -> None: ...
    def show_connection_problem(self, text: str) -> None: ...
    def clear_connection_problem(self) -> None: ...
    def show_outcome_unknown(self, text: str) -> None: ...
    def show_update_required(self, text: str) -> None: ...


class RemoteErrorPresenter(QObject):
    """CallObserver that shows each problem once, after the failed call returned.

    One screen makes several calls, so problems are collected until the event
    loop runs again. That also keeps dialogs out of the middle of a service call.

    Service calls run on the GUI thread, so after a lost connection the other calls
    of the same user action are refused: each would freeze the window once more. Files
    are sent, fetched and made in other threads, whose outcomes are handed over first.
    """

    _outage_met = Signal()
    # What a call in another thread led to: its error, or None.
    _met_elsewhere = Signal(object)

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._view: Optional[RemoteErrorView] = None
        self._banner_shown = False
        self._sign_in = False
        self._outcome_unknown = False
        self._update_required = False
        self._problem: Optional[str] = None
        self._outage = False
        # A queued call runs before the clicks that wait in the event loop, so
        # the next user action is sent normally.
        self._outage_met.connect(self._end_outage, Qt.ConnectionType.QueuedConnection)
        self._gui_thread = threading.get_ident()
        self._met_elsewhere.connect(self._take_over, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(0)
        self._timer.timeout.connect(self._show_collected)

    def attach(self, view: RemoteErrorView) -> None:
        """Start showing problems, including those met while the window was built."""
        self._view = view
        if self._has_collected():
            self._timer.start()

    def detach(self) -> None:
        """The user is leaving: nothing that fails from now on concerns anybody."""
        self._view = None
        self._timer.stop()

    def may_send(self) -> bool:
        return not self._outage

    def _take_over(self, error: Optional[Exception]) -> None:
        if error is None:
            self.call_succeeded()
        else:
            self.call_failed(error)

    def call_succeeded(self) -> None:
        if threading.get_ident() != self._gui_thread:
            self._met_elsewhere.emit(None)
            return
        # A page that loads half of its data has still met a problem.
        if self._banner_shown and self._problem is None and self._view is not None:
            self._banner_shown = False
            self._view.clear_connection_problem()

    def call_failed(self, error: Exception) -> None:
        if threading.get_ident() != self._gui_thread:
            self._met_elsewhere.emit(error)
            return
        text = connection_error_text(error)
        if text is None:
            return
        if isinstance(error, ServerUnavailable) and not self._outage:
            self._outage = True
            self._outage_met.emit()
        if isinstance(error, SessionExpired):
            self._sign_in = True
        elif isinstance(error, WriteOutcomeUnknown):
            self._outcome_unknown = True
        elif text == UPDATE_REQUIRED_TEXT:
            self._update_required = True
        else:
            self._problem = text
        if self._view is not None:
            self._timer.start()

    def _end_outage(self) -> None:
        self._outage = False

    def _has_collected(self) -> bool:
        return bool(
            self._sign_in or self._outcome_unknown
            or self._update_required or self._problem
        )

    def _show_collected(self) -> None:
        view = self._view
        if view is None:
            return
        sign_in, unknown, update, problem = (
            self._sign_in, self._outcome_unknown, self._update_required, self._problem
        )
        self._sign_in = self._outcome_unknown = self._update_required = False
        self._problem = None
        if problem is not None:
            self._banner_shown = True
            view.show_connection_problem(problem)
        if update:
            view.show_update_required(UPDATE_REQUIRED_TEXT)
        if unknown:
            view.show_outcome_unknown(OUTCOME_UNKNOWN_TEXT)
        if sign_in:
            view.ask_to_sign_in_again()


__all__ = [
    "CONNECTION_LOST_TEXT", "NOT_LOADED_TEXT", "NOT_LOADED_TITLE", "RemoteErrorPresenter", "RemoteErrorView",
    "SESSION_EXPIRED_TEXT", "UPDATE_REQUIRED_TEXT", "UPGRADE_REQUIRED", "close_unloaded",
    "connection_error_text", "server_error_text", "show_not_loaded",
    "shown_by_main_window",
]
