# -*- coding: utf-8 -*-
"""The profile of an account, to look at."""
from __future__ import annotations

from collections.abc import Generator
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialogButtonBox, QFormLayout, QLabel, QMessageBox, QPlainTextEdit, QVBoxLayout, QWidget,
)

from centermanager.models.user import User
from centermanager.services.permission_service import PermissionService
from centermanager.ui.admin_workspace.admin_words import permission_text, role_text, user_state
from centermanager.ui.background_action import act
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.ui.remote_errors import shown_by_main_window


def show_user_detail(service: PermissionService, user_id: int, parent: QWidget) -> None:
    act(parent, lambda: _show(service, user_id, parent))


def _show(service: PermissionService, user_id: int, parent: QWidget) -> Generator:
    try:
        user = yield lambda: service.get_user(user_id)
    except Exception as exc:
        if not shown_by_main_window(exc):
            raise
        return
    if user is None:
        QMessageBox.warning(
            parent, "Không mở được tài khoản",
            "Tài khoản này không còn trong dữ liệu. Có thể người khác vừa xóa.",
        )
        return
    UserDetailDialog(user, parent).exec()


class UserDetailDialog(AppDialog):
    def __init__(self, user: User, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tài khoản")
        self.resize(460, 560)
        layout = QVBoxLayout(self)
        form = QFormLayout()
        last_login = f"{user.last_login:%d/%m/%Y %H:%M}" if user.last_login else "—"
        for name, value in (
            ("Tên đăng nhập", user.username),
            ("Họ tên", user.full_name),
            ("Email", user.email or "—"),
            ("Điện thoại", user.phone or "—"),
            ("Vai trò", role_text(user.role)),
            ("Tình trạng", user_state(user)),
            ("Đăng nhập gần nhất", last_login),
            ("Số lần nhập sai mật khẩu", str(user.login_attempts)),
            ("Phải đổi mật khẩu", "Có" if user.force_password_change else "Không"),
        ):
            label = QLabel(value, self)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            form.addRow(name, label)
        layout.addLayout(form)
        permissions = [permission_text(name) for name in sorted(user.permissions)]
        layout.addWidget(set_role(QLabel(f"Quyền ({len(permissions)})", self), "strong"))
        self.permissions = QPlainTextEdit("\n".join(permissions) or "Chưa có quyền nào", self)
        self.permissions.setReadOnly(True)
        layout.addWidget(self.permissions, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


__all__ = ["UserDetailDialog", "show_user_detail"]
