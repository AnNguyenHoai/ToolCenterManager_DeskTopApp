# -*- coding: utf-8 -*-
"""Signing in to the server: a large window, or a card over the page that is open."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QDialog, QStackedLayout, QWidget

from centermanager.client import RemoteHTTPError, ServerUnavailable, sign_outs
from centermanager.ui.background import run_in_background
from centermanager.ui.change_password_dialog import ChangePasswordDialog
from centermanager.ui.design_system.desktop import use_app_style
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.ui.design_system.motion import fade_out
from centermanager.ui.design_system.tokens import COLORS, COMPONENT_METRICS
from centermanager.ui.remote_errors import UPDATE_REQUIRED_TEXT, UPGRADE_REQUIRED
from centermanager.ui.sign_in_page import (
    LARGE_WINDOW_FLAGS, LARGE_WINDOW_MINIMUM, SIGNING_IN_TEXT, SignInForm, SignInPage,
)
from centermanager.ui.waiting_screen import WaitingScreen

if TYPE_CHECKING:
    from centermanager.client import PreparedSession, RemotePermissionService

logger = logging.getLogger(__name__)

LOADING_TEXT = "Đang tải dữ liệu…"
NO_USERNAME_TEXT = "Nhập tên đăng nhập."
NO_PASSWORD_TEXT = "Nhập mật khẩu."
WRONG_PASSWORD_TEXT = "Sai tên đăng nhập hoặc mật khẩu."
NO_SERVER_TEXT = "Không kết nối được tới máy chủ. Kiểm tra mạng rồi đăng nhập lại."
UNEXPECTED_TEXT = "Chưa đăng nhập được. Hãy thử lại; nếu vẫn lỗi, hãy báo quản trị viên."
_TEXT_OF_STATUS = {
    401: WRONG_PASSWORD_TEXT,
    422: WRONG_PASSWORD_TEXT,
    423: "Tài khoản đã bị khóa. Hãy báo quản trị viên.",
    UPGRADE_REQUIRED: UPDATE_REQUIRED_TEXT,
    429: "Đã đăng nhập quá nhiều lần liên tiếp. Hãy đợi một phút rồi thử lại.",
}


class SignInAttempt:
    """One request to sign in, from another thread, that the user may give up.

    Its session either gets used or is ended on the server, whenever the answer comes.
    """

    def __init__(self, prepare: Callable[[], PreparedSession]) -> None:
        self._prepare = prepare
        self._lock = threading.Lock()
        self._given_up = False
        self._session: Optional[PreparedSession] = None

    def run(self) -> None:
        session = self._prepare()
        with self._lock:
            if not self._given_up:
                self._session = session
                return
        session.end()

    def take(self) -> PreparedSession:
        with self._lock:
            session, self._session = self._session, None
        assert session is not None
        return session

    def give_up(self) -> None:
        with self._lock:
            self._given_up = True
            session, self._session = self._session, None
        if session is not None:
            sign_outs.start(session.end)


class _Shade(QWidget):
    """Darkens the open page while the card over it asks for the password."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        shade = QColor(COLORS["sign_in_end"])
        shade.setAlpha(110)
        painter.fillRect(self.rect(), shade)
        painter.end()


class _AgainForm(SignInForm):
    """For the user whose session has ended; the cancel button always stands there."""

    def resting_widget(self) -> QWidget:
        return self.cancel_btn


class RemoteLoginDialog(AppDialog):
    """Signs in without freezing, then stays until the main window is there."""

    # Result of exec() when the user wants another server; no QDialog.DialogCode.
    CHANGE_SERVER = 2

    def __init__(
        self,
        permission_service: RemotePermissionService,
        *,
        username: Optional[str] = None,
        server_name: Optional[str] = None,
        open_window: Optional[Callable[[], QWidget]] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        """With ``username``, only that account can continue the open window ``parent``.

        With ``server_name``, the page shows the server and offers to change it.
        ``open_window`` builds and shows the window for the user who has signed in; an
        error of it ends the dialog and is kept in ``failure``.
        """
        super().__init__(parent)
        use_app_style()
        self._permission_service = permission_service
        self._open_window = open_window
        self._attempt: Optional[SignInAttempt] = None
        self._thread: Optional[threading.Thread] = None
        self._shade: Optional[_Shade] = None
        self.failure: Optional[Exception] = None
        self.is_large = username is None

        self.setWindowTitle("AnTechKids - Đăng nhập")
        self.setModal(True)
        if self.is_large:
            self._fill_large_window(server_name)
        else:
            self._fill_card(username)
        self.login_btn.clicked.connect(self._sign_in)
        self.cancel_btn.clicked.connect(self._cancel)

    def _fill_large_window(self, server_name: Optional[str]) -> None:
        self.setWindowFlags(LARGE_WINDOW_FLAGS)
        self.setMinimumSize(*LARGE_WINDOW_MINIMUM)
        self.page = SignInPage(self, server_name=server_name)
        self.server_label = self.page.server_label
        self.change_server_button = self.page.change_server_button
        self.page.change_server_clicked.connect(lambda: self.done(self.CHANGE_SERVER))
        outside = QStackedLayout(self)
        outside.setContentsMargins(0, 0, 0, 0)
        outside.addWidget(self.page)
        self._take_form(SignInForm(self.page.card))
        self.waiting_screen = WaitingScreen(self.page.card, in_card=True)
        self.page.add(self._form)
        self.page.add(self.waiting_screen)
        self._show_part = self.page.show_in_card
        QWidget.setTabOrder(self.cancel_btn, self.change_server_button)
        self.username_edit.setFocus()

    def _fill_card(self, username: str) -> None:
        self.setFixedSize(
            COMPONENT_METRICS["sign_in_card_width"], COMPONENT_METRICS["sign_in_card_height"] - 20
        )
        self._take_form(_AgainForm(
            self, title="Đăng nhập lại",
            subtitle="Phiên đã hết. Nội dung đang nhập vẫn còn nguyên.",
        ))
        self.waiting_screen = WaitingScreen(self, in_card=True)
        parts = QStackedLayout(self)
        parts.addWidget(self._form)
        parts.addWidget(self.waiting_screen)
        self._show_part = parts.setCurrentWidget
        self._form.set_waiting(False)
        self.username_edit.setText(username)
        self.username_edit.setReadOnly(True)
        self.password_edit.setFocus()

    def _take_form(self, form: SignInForm) -> None:
        self._form = form
        self.username_edit = form.username_edit
        self.password_edit = form.password_edit
        self.show_password_button = form.show_password_button
        self.login_btn = form.login_btn
        self.spinner = form.login_btn.spinner
        self.cancel_btn = form.cancel_btn
        self.error_label = form.error_label
        self.download_label = form.download_label

    def showEvent(self, event) -> None:
        if not self.is_large and self.parentWidget() is not None and self._shade is None:
            self._shade = _Shade(self.parentWidget().window())
        super().showEvent(event)

    # ----- Signing in -----

    def is_waiting(self) -> bool:
        """Whether the server has been asked and has not answered yet."""
        return self._attempt is not None

    def _sign_in(self) -> None:
        if self.is_waiting():
            return
        username, password = self.username_edit.text().strip(), self.password_edit.text()
        if not username:
            self._show_error(NO_USERNAME_TEXT)
            self.username_edit.setFocus()
            return
        if not password:
            self._show_error(NO_PASSWORD_TEXT)
            self.password_edit.setFocus()
            return
        attempt = SignInAttempt(
            lambda: self._permission_service.prepare_session(username, password)
        )

        def answered(_none) -> None:
            if self._attempt is attempt:
                self._attempt = None
                self._go_on_as(attempt.take())

        def failed(error: Exception) -> None:
            if self._attempt is attempt:
                self._attempt = None
                self._show_form()
                self._show_error(self._error_text(error))

        self._attempt = attempt
        self._set_waiting(True)
        self._thread = run_in_background(self, attempt.run, answered, failed, name="sign-in")

    def _go_on_as(self, session: PreparedSession) -> None:
        # Here and not in the other thread: the current user belongs to one thread.
        user = self._permission_service.use_session(session)
        if user.force_password_change:
            # It changes the password on the server, and signs in again with the new one.
            if ChangePasswordDialog(user, self._permission_service, parent=self).exec() != (
                ChangePasswordDialog.DialogCode.Accepted
            ):
                self._permission_service.sign_out()
                self._show_form()
                return
            user = self._permission_service.get_current_user()
        if self._open_window is None:
            self.accept()
            return
        self.waiting_screen.say(LOADING_TEXT, greeting=f"Xin chào, {user.full_name}")
        self._show_part(self.waiting_screen)
        # Building the window keeps this thread busy, so the screen is painted before.
        QTimer.singleShot(0, self._show_window)

    def _show_window(self) -> None:
        if not self.isVisible():
            return  # closed in the meantime
        self.repaint()
        try:
            window = self._open_window()
        except Exception as exc:
            # Qt would print it and leave this screen open for ever.
            self.failure = exc
            self.reject()
            return
        fade_out(self, over=window)
        self.accept()

    # ----- Giving up -----

    def _cancel(self) -> None:
        if self.is_waiting():
            self._give_up()
            self._show_form()
        else:
            self.reject()

    def _give_up(self) -> None:
        if self._attempt is not None:
            self._attempt.give_up()
            self._attempt = None
            sign_outs.expect(self._thread)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape and (self.is_waiting() or self.is_large):
            if self.is_waiting():
                self._cancel()
            return  # A key pressed by chance does not close the app.
        super().keyPressEvent(event)

    def done(self, result: int) -> None:
        self._give_up()
        if self._shade is not None:
            self._shade.hide()
            self._shade.deleteLater()
            self._shade = None
        super().done(result)

    # ----- What the form shows -----

    def _set_waiting(self, waiting: bool) -> None:
        self._form.set_waiting(waiting)
        if self.is_large:
            self.change_server_button.setEnabled(not waiting)

    def _show_form(self) -> None:
        self._set_waiting(False)
        self._show_part(self._form)
        self.password_edit.setFocus()
        self.password_edit.selectAll()

    def _show_error(self, message: str) -> None:
        self._form.show_error(message, offer_download=message == UPDATE_REQUIRED_TEXT)

    @staticmethod
    def _error_text(error: Exception) -> str:
        # RemotePermissionService keeps the HTTP error as the cause.
        cause = error.__cause__ if isinstance(error.__cause__, RemoteHTTPError) else error
        if isinstance(cause, ServerUnavailable):
            return NO_SERVER_TEXT
        if isinstance(cause, RemoteHTTPError):
            known = _TEXT_OF_STATUS.get(cause.status_code)
            if known is not None:
                return known
            return (
                f"Máy chủ gặp lỗi (mã {cause.status_code}). "
                "Hãy thử lại; nếu vẫn lỗi, hãy báo quản trị viên."
            )
        logger.error("Sign-in failed: %s", type(error).__name__, exc_info=error)
        return UNEXPECTED_TEXT


__all__ = [
    "LOADING_TEXT", "NO_PASSWORD_TEXT", "NO_SERVER_TEXT", "NO_USERNAME_TEXT", "RemoteLoginDialog",
    "SIGNING_IN_TEXT", "SignInAttempt", "WRONG_PASSWORD_TEXT",
]
