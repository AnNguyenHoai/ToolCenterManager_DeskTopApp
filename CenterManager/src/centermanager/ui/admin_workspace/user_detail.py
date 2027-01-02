# -*- coding: utf-8 -*-
"""The profile of an account, to look at."""
from __future__ import annotations

from collections.abc import Generator

from PySide6.QtWidgets import QMessageBox, QWidget

from centermanager.services.permission_service import PermissionService
from centermanager.ui.background_action import act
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
    role = user.role.display_name if user.role else "No role"
    permissions = sorted(user.permissions)
    details = (f"Username: {user.username}\nName: {user.full_name}\nEmail: {user.email or '-'}\nPhone: {user.phone or '-'}\n\n"
               f"Role: {role}\nStatus: {'Locked' if user.is_locked else ('Active' if user.is_active else 'Inactive')}\n"
               f"Last login: {user.last_login.strftime('%d/%m/%Y %H:%M') if user.last_login else '-'}\n"
               f"Login attempts: {user.login_attempts}\nPassword change required: {'Yes' if user.force_password_change else 'No'}\n\n"
               f"Permissions ({len(permissions)}):\n" + "\n".join(permissions or ['No permissions']))
    QMessageBox.information(parent, "User Profile", details)


__all__ = ["show_user_detail"]
