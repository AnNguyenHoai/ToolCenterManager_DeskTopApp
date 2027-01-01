# -*- coding: utf-8 -*-
"""Sign-in dialog for server mode."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedLayout,
    QVBoxLayout,
    QWidget,
)

from centermanager.client import RemoteHTTPError, ServerUnavailable, sign_outs
from centermanager.core.application_identity import DOWNLOAD_PAGE
from centermanager.ui.background import run_in_background
from centermanager.ui.change_password_dialog import ChangePasswordDialog
from centermanager.ui.design_system.motion import Spinner, fade_out
from centermanager.ui.remote_errors import UPDATE_REQUIRED_TEXT, UPGRADE_REQUIRED
from centermanager.ui.waiting_screen import CENTER_NAME, WaitingScreen

if TYPE_CHECKING:
    from centermanager.client import PreparedSession, RemotePermissionService

logger = logging.getLogger(__name__)

SIGNING_IN_TEXT = "Đang đăng nhập…"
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


class RemoteLoginDialog(QDialog):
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
    ) -> None:
        """With ``username``, only that account can continue the open window.

        With ``server_name``, the dialog shows the server and offers to change it.
        ``open_window`` builds and shows the window for the user who has signed in; an
        error of it ends the dialog and is kept in ``failure``.
        """
        super().__init__()
        self._permission_service = permission_service
        self._open_window = open_window
        self._attempt: Optional[SignInAttempt] = None
        self._thread: Optional[threading.Thread] = None
        self.failure: Optional[Exception] = None

        self.setWindowTitle("CenterManager - Đăng nhập")
        self.setMinimumSize(400, 330)
        self.setModal(True)
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowType.WindowContextHelpButtonHint)
        self._form = self._build_form()
        self.waiting_screen = WaitingScreen(self)
        self._pages = QStackedLayout(self)
        self._pages.addWidget(self._form)
        self._pages.addWidget(self.waiting_screen)
        if server_name is not None:
            self._add_server_line(server_name)
        if username is not None:
            self.username_edit.setText(username)
            self.username_edit.setReadOnly(True)
            self.password_edit.setFocus()

    def _build_form(self) -> QWidget:
        form = QWidget(self)
        layout = QVBoxLayout(form)
        layout.setSpacing(12)
        header = QLabel(CENTER_NAME)
        header.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.setStyleSheet("font-size: 24px; font-weight: bold; color: #1976d2;")
        layout.addWidget(header)
        subheader = QLabel("Đăng nhập để tiếp tục")
        subheader.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subheader.setStyleSheet("font-size: 13px; color: #666;")
        layout.addWidget(subheader)

        fields = QFormLayout()
        fields.setSpacing(8)
        fields.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.username_edit = self._field("Nhập tên đăng nhập")
        self.password_edit = self._field("Nhập mật khẩu")
        self.password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        fields.addRow("Tên đăng nhập:", self.username_edit)
        fields.addRow("Mật khẩu:", self.password_edit)
        layout.addLayout(fields)

        # What is going on and what went wrong share one place, so nothing jumps.
        self.spinner = Spinner(18)
        self.status_label = QLabel(SIGNING_IN_TEXT)
        self.status_label.setStyleSheet("color: #666;")
        self._status = QWidget()
        status = QHBoxLayout(self._status)
        status.setContentsMargins(0, 0, 0, 0)
        status.addWidget(self.spinner)
        status.addWidget(self.status_label, 1)
        self._status.hide()
        self.error_label = QLabel()
        self.error_label.setTextFormat(Qt.TextFormat.PlainText)
        self.error_label.setStyleSheet("color: #d32f2f; font-size: 12px;")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        self.download_label = QLabel(f'<a href="{DOWNLOAD_PAGE}">Mở trang tải bản mới</a>')
        self.download_label.setOpenExternalLinks(True)
        self.download_label.setVisible(False)
        layout.addWidget(self._status)
        layout.addWidget(self.error_label)
        layout.addWidget(self.download_label)
        layout.addStretch()

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.login_btn = QPushButton("Đăng nhập")
        self.login_btn.setMinimumWidth(100)
        self.login_btn.setDefault(True)  # Enter in a field presses it
        self.cancel_btn = QPushButton("Hủy")
        self.cancel_btn.setMinimumWidth(100)
        self.cancel_btn.setAutoDefault(False)
        buttons.addWidget(self.login_btn)
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)
        self.login_btn.clicked.connect(self._sign_in)
        self.cancel_btn.clicked.connect(self._cancel)
        self.username_edit.setFocus()
        return form

    @staticmethod
    def _field(placeholder: str) -> QLineEdit:
        edit = QLineEdit()
        edit.setPlaceholderText(placeholder)
        edit.setFixedHeight(32)
        return edit

    def _add_server_line(self, server_name: str) -> None:
        self.server_label = QLabel(f"Máy chủ: {server_name}")
        self.server_label.setTextFormat(Qt.TextFormat.PlainText)
        self.server_label.setWordWrap(True)
        self.change_server_button = QPushButton("Đổi máy chủ")
        self.change_server_button.setAutoDefault(False)  # Enter signs in
        self.change_server_button.clicked.connect(lambda: self.done(self.CHANGE_SERVER))
        line = QHBoxLayout()
        line.addWidget(self.server_label, 1)
        line.addWidget(self.change_server_button)
        self._form.layout().addLayout(line)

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
            if ChangePasswordDialog(user, self._permission_service).exec() != (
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
        self._pages.setCurrentWidget(self.waiting_screen)
        # Building the window keeps this thread busy, so the screen is painted before.
        QTimer.singleShot(0, self._show_window)

    def _show_window(self) -> None:
        if not self.isVisible():
            return  # closed in the meantime
        self.waiting_screen.repaint()
        try:
            window = self._open_window()
        except Exception as exc:
            # Qt would print it and leave this screen open for ever.
            self.failure = exc
            self.reject()
            return
        fade_out(self.waiting_screen, over=window)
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
        if event.key() == Qt.Key.Key_Escape and self.is_waiting():
            self._cancel()
            return
        super().keyPressEvent(event)

    def done(self, result: int) -> None:
        self._give_up()
        super().done(result)

    # ----- What the form shows -----

    def _set_waiting(self, waiting: bool) -> None:
        if waiting:
            self.error_label.setVisible(False)
            self.download_label.setVisible(False)
        self._status.setVisible(waiting)
        self.username_edit.setEnabled(not waiting)
        self.password_edit.setEnabled(not waiting)
        self.login_btn.setEnabled(not waiting)
        if hasattr(self, "change_server_button"):
            self.change_server_button.setEnabled(not waiting)

    def _show_form(self) -> None:
        self._set_waiting(False)
        self._pages.setCurrentWidget(self._form)
        self.password_edit.setFocus()
        self.password_edit.selectAll()

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.download_label.setVisible(message == UPDATE_REQUIRED_TEXT)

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
