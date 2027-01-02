# -*- coding: utf-8 -*-
"""ChangePasswordDialog - force password change independent of ORM persistence."""
import logging
from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLineEdit, QPushButton, QLabel, QMessageBox
)

from centermanager.services.permission_service import AuthenticationError
from centermanager.ui.background import run_in_background

logger = logging.getLogger(__name__)


class ChangePasswordDialog(QDialog):
    password_changed = Signal(object)

    def __init__(self, user: Any, permission_service) -> None:
        super().__init__()
        self._user = user
        self._permission_service = permission_service
        self._waiting = False
        self.setWindowTitle("Change Password")
        self.setMinimumWidth(400)
        self.setModal(True)
        self._setup_ui()
        self._connect_signals()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        msg = QLabel("You are required to change your password before continuing.")
        msg.setWordWrap(True)
        msg.setStyleSheet("font-size: 14px; color: #333;")
        layout.addWidget(msg)
        layout.addSpacing(8)
        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.current_password_edit = QLineEdit()
        self.current_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.current_password_edit.setPlaceholderText("Enter current password")
        form.addRow("Current Password:", self.current_password_edit)
        self.new_password_edit = QLineEdit()
        self.new_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_password_edit.setPlaceholderText("Enter new password (min 6 characters)")
        form.addRow("New Password:", self.new_password_edit)
        self.confirm_password_edit = QLineEdit()
        self.confirm_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm_password_edit.setPlaceholderText("Confirm new password")
        form.addRow("Confirm Password:", self.confirm_password_edit)
        layout.addLayout(form)
        self.error_label = QLabel()
        self.error_label.setStyleSheet("color: #d32f2f; font-size: 12px;")
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        layout.addSpacing(8)
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.save_btn = QPushButton("Change Password")
        self.save_btn.setFixedWidth(140)
        self.save_btn.setDefault(True)
        btn_layout.addWidget(self.save_btn)
        layout.addLayout(btn_layout)

    def _connect_signals(self) -> None:
        self.save_btn.clicked.connect(self._change_password)
        self.new_password_edit.returnPressed.connect(self.save_btn.click)
        self.confirm_password_edit.returnPressed.connect(self.save_btn.click)

    def _change_password(self) -> None:
        current = self.current_password_edit.text()
        new_password = self.new_password_edit.text()
        confirm = self.confirm_password_edit.text()
        if len(new_password) < 6:
            self._show_error("New password must be at least 6 characters.")
            return
        if new_password != confirm:
            self._show_error("Passwords do not match.")
            return
        if new_password == current:
            self._show_error("New password must be different from current password.")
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
            self.save_btn, self.current_password_edit, self.new_password_edit,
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
            self._show_error(str(error))
            return
        logger.error("Error changing password", exc_info=error)
        QMessageBox.critical(self, "Error", f"Could not change password: {error}")

    def _show_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(True)
        self.current_password_edit.setFocus()
