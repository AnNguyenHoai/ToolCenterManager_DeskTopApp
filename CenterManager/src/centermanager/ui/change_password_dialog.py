# -*- coding: utf-8 -*-
"""ChangePasswordDialog - force password change independent of ORM persistence."""
import logging
from typing import Any, Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QLineEdit, QPushButton, QLabel, QMessageBox, QWidget
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.sign_in_words import sign_in_words
from centermanager.services.permission_service import AuthenticationError
from centermanager.ui.background import run_in_background

logger = logging.getLogger(__name__)


class ChangePasswordDialog(AppDialog):
    password_changed = Signal(object)

    def __init__(
        self, user: Any, permission_service, *, required: bool = True,
        parent: Optional[QWidget] = None,
    ) -> None:
        """``required``: the user cannot go on without a new password."""
        super().__init__(parent)
        self._user = user
        self._permission_service = permission_service
        self._waiting = False
        self.setWindowTitle("Đổi mật khẩu")
        self.setMinimumWidth(420)
        self.setModal(True)
        self._setup_ui(required)
        self._connect_signals()

    def _setup_ui(self, required: bool) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*[SPACING["xl"]] * 4)
        layout.setSpacing(SPACING["sm"])
        msg = QLabel(
            "Bạn cần đổi mật khẩu trước khi dùng tiếp." if required
            else "Lần đăng nhập sau dùng mật khẩu mới."
        )
        msg.setWordWrap(True)
        layout.addWidget(msg)
        self.current_password_edit = self._field(layout, "Mật khẩu hiện tại")
        self.new_password_edit = self._field(layout, "Mật khẩu mới (ít nhất 6 ký tự)")
        self.confirm_password_edit = self._field(layout, "Nhập lại mật khẩu mới")
        self.error_label = set_role(QLabel(), "error")
        self.error_label.setWordWrap(True)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        layout.addSpacing(SPACING["sm"])
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.cancel_btn = QPushButton("Hủy")
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)
        btn_layout.addWidget(self.cancel_btn)
        self.save_btn = set_role(QPushButton("Đổi mật khẩu"), "primary")
        self.save_btn.setDefault(True)
        btn_layout.addWidget(self.save_btn)
        layout.addLayout(btn_layout)

    def _field(self, layout: QVBoxLayout, label: str) -> QLineEdit:
        name = set_role(QLabel(label), "strong")
        edit = QLineEdit()
        edit.setEchoMode(QLineEdit.EchoMode.Password)
        edit.setAccessibleName(label)
        name.setBuddy(edit)
        layout.addWidget(name)
        layout.addWidget(edit)
        return edit

    def _connect_signals(self) -> None:
        self.save_btn.clicked.connect(self._change_password)

    def _change_password(self) -> None:
        current = self.current_password_edit.text()
        new_password = self.new_password_edit.text()
        confirm = self.confirm_password_edit.text()
        if len(new_password) < 6:
            self._show_error("Mật khẩu mới phải có ít nhất 6 ký tự.")
            return
        if new_password != confirm:
            self._show_error("Hai lần nhập mật khẩu mới không giống nhau.")
            return
        if new_password == current:
            self._show_error("Mật khẩu mới phải khác mật khẩu hiện tại.")
            return
        if hasattr(type(self._permission_service), "prepare_password_change"):
            self._change_on_server(current, new_password)
            return
        try:
            self._go_on_as(self._permission_service.change_password(
                self._user.id, current, new_password
            ))
        except Exception as exc:
            self._show_failure(exc)

    def _change_on_server(self, current: str, new_password: str) -> None:
        """It takes several calls, which would freeze the window."""
        service, user_id = self._permission_service, self._user.id
        text = self.save_btn.text()
        self._set_waiting("Đang đổi…")

        def changed(session) -> None:
            self._set_waiting(None, text)
            # Here and not in the other thread: the current user belongs to one thread.
            self._go_on_as(service.use_session(session))

        def failed(error: Exception) -> None:
            self._set_waiting(None, text)
            self._show_failure(error)

        run_in_background(
            self, lambda: service.prepare_password_change(user_id, current, new_password),
            changed, failed, name="change-password",
        )

    def _set_waiting(self, waiting_text: Optional[str], text: str = "") -> None:
        self._waiting = waiting_text is not None
        self.save_btn.setText(waiting_text or text)
        for widget in (
            self.save_btn, self.cancel_btn, self.current_password_edit, self.new_password_edit,
            self.confirm_password_edit,
        ):
            widget.setEnabled(not self._waiting)

    def reject(self) -> None:
        if not self._waiting:  # What became of the change would be unknown.
            super().reject()

    def _go_on_as(self, user) -> None:
        self._user = user
        logger.info("Password changed for user %s", user.username)
        self.password_changed.emit(user)
        self.accept()

    def _show_failure(self, error: Exception) -> None:
        if isinstance(error, AuthenticationError):
            self._show_error(sign_in_words(error))
            return
        logger.error("Error changing password", exc_info=error)
        QMessageBox.critical(self, "Chưa đổi được mật khẩu", f"Chưa đổi được mật khẩu: {error}")

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.current_password_edit.setFocus()
