# -*- coding: utf-8 -*-
"""LoginDialog - authentication UI independent of persistence implementation."""
import logging
from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QVBoxLayout

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.ui.design_system.desktop import place_first_window, use_app_style
from centermanager.ui.sign_in_page import (
    LARGE_WINDOW_FLAGS, LARGE_WINDOW_MINIMUM, SignInForm, SignInPage,
)
from centermanager.ui.sign_in_words import sign_in_words
from centermanager.services.permission_service import AuthenticationError
from centermanager.core.current_user import set_current_user

logger = logging.getLogger(__name__)


class LoginDialog(AppDialog):
    # Service-backed authentication returns a lightweight principal rather than
    # an ORM User. Keep the UI contract persistence-agnostic.
    login_successful = Signal(object)

    def __init__(self, permission_service, defer_forced_password_change: bool = False) -> None:
        super().__init__()
        self._permission_service = permission_service
        self._defer_forced_password_change = defer_forced_password_change
        self._user: Optional[Any] = None

        use_app_style()
        self.setWindowTitle("AnTechKids - Đăng nhập")
        self.setModal(True)
        self.setWindowFlags(LARGE_WINDOW_FLAGS)
        self.setMinimumSize(*LARGE_WINDOW_MINIMUM)
        self._setup_ui()
        self._connect_signals()
        place_first_window(self)

    def _setup_ui(self) -> None:
        self.page = SignInPage(self)
        outside = QVBoxLayout(self)
        outside.setContentsMargins(0, 0, 0, 0)
        outside.addWidget(self.page)
        form = self._form = SignInForm(self.page.card)
        self.page.add(form)
        self.username_edit = form.username_edit
        self.password_edit = form.password_edit
        self.login_btn = form.login_btn
        self.cancel_btn = form.cancel_btn
        self.error_label = form.error_label
        self.username_edit.setFocus()

    def _connect_signals(self) -> None:
        self.login_btn.clicked.connect(self._login)
        self.cancel_btn.clicked.connect(self.reject)

    def _login(self) -> None:
        username = self.username_edit.text().strip()
        password = self.password_edit.text()
        if not username:
            self._show_error("Nhập tên đăng nhập.")
            self.username_edit.setFocus()
            return
        if not password:
            self._show_error("Nhập mật khẩu.")
            self.password_edit.setFocus()
            return
        try:
            logger.info("Attempting login for user: %s", username)
            user = self._permission_service.authenticate_user(username, password)
            self.error_label.setVisible(False)
            self._user = user
            if user.force_password_change and not self._defer_forced_password_change:
                from centermanager.ui.change_password_dialog import ChangePasswordDialog
                change_dialog = ChangePasswordDialog(user, self._permission_service, parent=self)
                if change_dialog.exec() == ChangePasswordDialog.DialogCode.Accepted:
                    user = self._permission_service.get_user(user.id)
                    if user is None:
                        raise AuthenticationError("Authenticated user is no longer available.")
                    self._user = user
                    set_current_user(user)
                    self.login_successful.emit(user)
                    self.accept()
                else:
                    self.password_edit.clear()
                    self.password_edit.setFocus()
                    return
            else:
                # Production startup defers a required password mutation until
                # the collaboration/WRITE authority is initialized. Credential
                # verification still happens here; only the authoritative
                # mutation/publication is deferred.
                set_current_user(user)
                logger.info(
                    "User logged in: %s (role: %s, password_change_deferred=%s)",
                    username,
                    user.role.name if getattr(user, "role", None) else "none",
                    bool(user.force_password_change and self._defer_forced_password_change),
                )
                self.login_successful.emit(user)
                self.accept()
        except AuthenticationError as exc:
            self._show_error(self._login_error_text(exc))
        except Exception as exc:
            logger.exception("Login error for user %s: %s", username, exc)
            self._show_error(self._login_error_text(exc))

    def _login_error_text(self, exc: Exception) -> str:
        if isinstance(exc, AuthenticationError):
            return sign_in_words(exc)
        return f"Chưa đăng nhập được: {exc}"

    def _show_error(self, message: str) -> None:
        self._form.show_error(message)

    def keyPressEvent(self, event) -> None:
        # A key pressed by chance does not close the app.
        if event.key() != Qt.Key.Key_Escape:
            super().keyPressEvent(event)

    def get_user(self) -> Optional[Any]:
        return self._user
