# src/centermanager/ui/admin_workspace/user_form_dialog.py
# -*- coding: utf-8 -*-
"""
UserFormDialog - Create or edit user.
"""
import logging
from typing import Optional

from PySide6.QtWidgets import (
    QVBoxLayout, QFormLayout, QLineEdit, QComboBox,
    QPushButton, QHBoxLayout, QMessageBox, QLabel, QWidget
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.admin_workspace.admin_words import role_text
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.core.based_on import based_on
from centermanager.models.role import RoleDefinitions
from centermanager.models.user import User
from centermanager.services.permission_service import PermissionService
from centermanager.ui.admin_workspace.temporary_password_dialog import TemporaryPasswordDialog
from centermanager.ui.background_action import in_background
from centermanager.ui.edit_access import server_mode
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine, found

logger = logging.getLogger(__name__)


class UserFormDialog(AppDialog):
    def __init__(
        self,
        permission_service: PermissionService,
        user_id: Optional[int] = None,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._service = permission_service
        self._user_id = user_id
        self._is_edit = user_id is not None
        self._user: Optional[User] = None

        self.setWindowTitle("Sửa tài khoản" if self._is_edit else "Thêm tài khoản")
        self.setMinimumWidth(400)
        self.setModal(True)

        self._roles_loaded = False
        self._setup_ui()
        if server_mode() and not self._roles_loaded:
            close_unloaded(self)
        elif self._is_edit:
            self._load_user()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setSpacing(12)

        form = QFormLayout()
        form.setSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        # Username
        self.username_edit = QLineEdit()
        self.username_edit.setPlaceholderText("Không trùng với tài khoản khác")
        if self._is_edit:
            self.username_edit.setReadOnly(True)
        form.addRow("Tên đăng nhập *", self.username_edit)

        # Full Name
        self.full_name_edit = QLineEdit()
        form.addRow("Họ tên *", self.full_name_edit)

        # Email
        self.email_edit = QLineEdit()
        form.addRow("Email", self.email_edit)

        # Phone
        self.phone_edit = QLineEdit()
        form.addRow("Điện thoại", self.phone_edit)

        # Role
        self.role_combo = QComboBox()
        try:
            roles = self._service.get_all_roles()
            for role in roles:
                self.role_combo.addItem(role_text(role), role.name)
            self._roles_loaded = True
        except Exception:
            logger.exception("Could not read the roles")
            self.role_combo.addItem("Lễ tân", "reception")
        form.addRow("Vai trò *", self.role_combo)

        # For new user, show temporary password field
        self.temp_password_edit = QLineEdit()
        self.temp_password_edit.setPlaceholderText("Để trống thì app tự đặt")
        self.temp_password_edit.setEchoMode(QLineEdit.EchoMode.Password)
        if self._is_edit:
            self.temp_password_edit.setVisible(False)
        else:
            form.addRow("Mật khẩu tạm", self.temp_password_edit)
            info = QLabel(
                "App tự tạo hồ sơ nhân viên cho tài khoản mới. "
                "Tài khoản quản trị viên thì không có hồ sơ nhân viên."
            )
            info.setWordWrap(True)
            set_role(info, "quiet")
            form.addRow("", info)

        layout.addLayout(form)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)

        # Buttons
        btn_layout = QHBoxLayout()
        btn_layout.addStretch()
        self.save_btn = QPushButton("Lưu")
        set_role(self.save_btn, "primary")
        self.cancel_btn = QPushButton("Hủy")
        btn_layout.addWidget(self.cancel_btn)
        btn_layout.addWidget(self.save_btn)
        layout.addLayout(btn_layout)

        self.save_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self.reject)

    def _load_user(self) -> None:
        try:
            user = self._service.get_user(self._user_id)
            if user is None:
                QMessageBox.warning(self, "Lỗi", "Không tìm thấy tài khoản này.")
                close_unloaded(self)
                return
            self._show_user(user)
        except Exception as e:
            logger.exception("Error loading user")
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Lỗi", "Chưa tải được tài khoản.")
            close_unloaded(self)

    def _reload(self) -> None:
        self._show_user(found(self._service.get_user(self._user_id)))

    def _show_user(self, user: User) -> None:
        self._user = user
        self.username_edit.setText(user.username)
        self.full_name_edit.setText(user.full_name)
        self.email_edit.setText(user.email or "")
        self.phone_edit.setText(user.phone or "")
        if user.role and self.role_combo.findData(user.role.name) < 0:
            # Created after this form was opened; another one must not take its place.
            self.role_combo.addItem(role_text(user.role), user.role.name)
        role_index = self.role_combo.findData(user.role.name) if user.role else 0
        self.role_combo.setCurrentIndex(role_index)

    @in_background("Đang lưu…", button="save_btn")
    def _save(self) -> None:
        username = self.username_edit.text().strip()
        full_name = self.full_name_edit.text().strip()
        email = self.email_edit.text().strip() or None
        phone = self.phone_edit.text().strip() or None
        role_name = self.role_combo.currentData()

        if not username:
            QMessageBox.warning(self, "Chưa lưu", "Hãy nhập tên đăng nhập.")
            return
        if not full_name:
            QMessageBox.warning(self, "Chưa lưu", "Hãy nhập họ tên.")
            return
        if not role_name:
            QMessageBox.warning(self, "Chưa lưu", "Hãy chọn vai trò.")
            return

        self.unsaved_line.clear()
        try:
            if self._is_edit:
                with based_on(self._user):
                    yield lambda: self._service.update_user(
                        user_id=self._user_id,
                        full_name=full_name,
                        email=email,
                        phone=phone,
                        role_name=role_name
                    )
                QMessageBox.information(self, "Đã lưu", "Đã lưu tài khoản.")
            else:
                temp_password = self.temp_password_edit.text().strip() or None
                user = yield lambda: self._service.create_user_with_temp_password(
                    username=username,
                    full_name=full_name,
                    email=email,
                    phone=phone,
                    role_name=role_name,
                    temp_password=temp_password,
                )
                if temp_password is None and server_mode():
                    self._show_new_password(username, role_name, getattr(user, "_temporary_password", ""))
                elif temp_password is None:
                    if role_name == RoleDefinitions.ADMIN:
                        message = (
                            f"Đã tạo tài khoản {username} cho quản trị viên.\n\n"
                            f"Mật khẩu tạm: {getattr(user, '_temporary_password', '')}\n"
                            "Tài khoản này không có hồ sơ nhân viên."
                        )
                    else:
                        message = (
                            f"Đã tạo tài khoản {username} và hồ sơ nhân viên.\n\n"
                            f"Mật khẩu tạm: {getattr(user, '_temporary_password', '')}\n"
                            "Hãy gửi mật khẩu này cho nhân viên."
                        )
                    QMessageBox.information(self, "Đã tạo tài khoản", message)
                elif role_name == RoleDefinitions.ADMIN:
                    QMessageBox.information(
                        self,
                        "Đã tạo tài khoản",
                        f"Đã tạo tài khoản {username} cho quản trị viên. Tài khoản này không có hồ sơ nhân viên."
                    )
                else:
                    QMessageBox.information(
                        self,
                        "Đã tạo tài khoản",
                        f"Đã tạo tài khoản {username} và hồ sơ nhân viên."
                    )
            self.accept()
        except ValueError as e:
            QMessageBox.warning(self, "Chưa lưu", str(e))
        except Exception as e:
            logger.exception("Error saving user")
            if not self.unsaved_line.explain(e):
                QMessageBox.critical(self, "Lỗi", f"Chưa lưu được: {str(e)}")

    def _show_new_password(self, username: str, role_name: str, password: str) -> None:
        if role_name == RoleDefinitions.ADMIN:
            message = f"Đã tạo tài khoản {username} cho quản trị viên. Tài khoản này không có hồ sơ nhân viên."
        else:
            message = (
                f"Đã tạo tài khoản {username} và hồ sơ nhân viên. "
                "Hãy gửi mật khẩu tạm này cho nhân viên."
            )
        TemporaryPasswordDialog("Đã tạo tài khoản", message, password, self).exec()

