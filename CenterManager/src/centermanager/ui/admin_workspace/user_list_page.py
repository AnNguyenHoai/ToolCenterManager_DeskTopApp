# -*- coding: utf-8 -*-
"""UserListPage - Admin user management with collaboration support."""
import logging
from typing import Optional, List

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QMessageBox, QMenu,
    QComboBox
)
from PySide6.QtGui import QAction

from centermanager.core.data_areas import DataArea
from centermanager.models.user import User
from centermanager.services.permission_service import PermissionService, UserNotFoundError, UserLifecycleError
from centermanager.ui.design_system import SearchBar
from centermanager.ui.design_system.foundation import Button
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.page_loading import Read, at_once, refresh_page, show_change
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable, LoadingWidget
from centermanager.ui.shared.row_actions import RowAction, add_row_actions
from centermanager.ui.shared.sorting import sorted_records
from centermanager.ui.admin_workspace.temporary_password_dialog import TemporaryPasswordDialog
from centermanager.ui.admin_workspace.user_detail import show_user_detail
from centermanager.ui.admin_workspace.user_form_dialog import UserFormDialog
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.edit_access import server_mode
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.admin_workspace.admin_words import role_text, user_state
from centermanager.ui.admin_workspace.access import can_write, notify
from centermanager.models.permission import PermissionDefinitions
from centermanager.ui.background_action import in_background, opening

logger = logging.getLogger(__name__)


def _security(user: User) -> str:
    if user.is_locked:
        return "Bị khóa"
    return "Phải đổi mật khẩu" if user.force_password_change else "Bình thường"


_SORT_VALUES = {
    "username": lambda user: user.username,
    "full_name": lambda user: user.full_name,
    "role": lambda user: role_text(user.role) if user.role else None,
    "status": user_state,
    "last_login": lambda user: user.last_login,
    "security": _security,
}


class UserListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.ADMINISTRATION})

    user_selected = Signal(int)

    def __init__(self, permission_service: PermissionService,
                 collaboration_manager: CollaborationManager,
                 notification_service: NotificationService,
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = permission_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._write_enabled = can_write(self._collaboration_manager)
        self._users: List[User] = []
        self._filtered: List[User] = []
        self._roles = []
        self._sort_key: Optional[str] = None
        self._sort_ascending = True
        self._setup_ui()
        if not server_mode():  # There a page loads when it is opened.
            self.refresh()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.head_bar = HeadBar()
        self.add_btn = self.head_bar.add(Button("Thêm tài khoản"))
        self.add_btn.clicked.connect(self._show_add_dialog)
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))

        toolbar_layout = QHBoxLayout()
        toolbar_layout.setContentsMargins(0, 0, 0, SPACING["sm"])
        toolbar_layout.setSpacing(SPACING["sm"])
        self.search_bar = SearchBar("Tìm theo tên đăng nhập, họ tên, email")
        self.search_bar.text_changed.connect(self._on_search)
        toolbar_layout.addWidget(self.search_bar)
        self.role_filter = QComboBox(); self.role_filter.addItem("Mọi vai trò", None)
        self.role_filter.currentIndexChanged.connect(self._apply_filters); toolbar_layout.addWidget(self.role_filter)
        self.status_filter = QComboBox(); self.status_filter.addItem("Mọi tình trạng", None)
        self.status_filter.addItem("Đang dùng", "active"); self.status_filter.addItem("Ngừng dùng", "inactive"); self.status_filter.addItem("Bị khóa", "locked")
        self.status_filter.currentIndexChanged.connect(self._apply_filters); toolbar_layout.addWidget(self.status_filter)
        self.password_filter = QComboBox(); self.password_filter.addItem("Mọi mật khẩu", None)
        self.password_filter.addItem("Phải đổi mật khẩu", True); self.password_filter.addItem("Không phải đổi", False)
        self.password_filter.currentIndexChanged.connect(self._apply_filters); toolbar_layout.addWidget(self.password_filter)
        toolbar_layout.addStretch()
        layout.addLayout(toolbar_layout)
        columns = [
            {"key": "full_name", "label": "Họ tên", "sortable": True, "strong": True}, {"key": "username", "label": "Tên đăng nhập", "sortable": True},
            {"key": "role", "label": "Vai trò", "sortable": True}, {"key": "status", "label": "Tình trạng", "sortable": True},
            {"key": "last_login", "label": "Đăng nhập gần nhất", "sortable": True}, {"key": "security", "label": "Mật khẩu", "sortable": True},
        ]
        self.data_table = DataTable(columns, page_size=20)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        layout.addWidget(self.data_table)
        self.loading = LoadingWidget(); self.loading.setVisible(False); layout.addWidget(self.loading)

    def page_reads(self):
        yield [Read(self._service, "get_all_users"), Read(self._service, "get_all_roles")]

    def refresh(self) -> None:
        self.loading.setVisible(True)
        try:
            self._users = self._service.get_all_users(); roles = self._service.get_all_roles(); current_role = self.role_filter.currentData()
            self.role_filter.blockSignals(True); self.role_filter.clear(); self.role_filter.addItem("Mọi vai trò", None)
            for role in roles: self.role_filter.addItem(role_text(role), role.id)
            idx = self.role_filter.findData(current_role); self.role_filter.setCurrentIndex(max(0, idx)); self.role_filter.blockSignals(False)
            self._apply_filters()
        except Exception as exc:
            logger.exception("Failed to refresh user list")
            if shown_by_main_window(exc):
                self._users = []; self._filtered = []
                show_not_loaded(self.data_table)
            else:
                QMessageBox.critical(self, "Lỗi", "Chưa tải được danh sách tài khoản.")
        finally:
            self.loading.setVisible(False)

    def _apply_filters(self, *_args) -> None:
        search = self.search_bar.text().strip().lower(); role_id = self.role_filter.currentData(); status = self.status_filter.currentData(); password_change = self.password_filter.currentData(); filtered = []
        for u in self._users:
            if search and not (search in u.username.lower() or search in u.full_name.lower() or (u.email and search in u.email.lower())): continue
            if role_id is not None and u.role_id != role_id: continue
            actual_status = "locked" if u.is_locked else ("active" if u.is_active else "inactive")
            if status is not None and actual_status != status: continue
            if password_change is not None and bool(u.force_password_change) != password_change: continue
            filtered.append(u)
        if self._sort_key is not None:
            filtered = sorted_records(filtered, _SORT_VALUES[self._sort_key], self._sort_ascending)
        self._filtered = filtered; self._populate_table()

    def _on_sort(self, key: str, ascending: bool) -> None:
        self._sort_key, self._sort_ascending = key, ascending
        self._apply_filters()

    def _populate_table(self) -> None:
        data = []
        for user in self._filtered:
            role_name = role_text(user.role)
            last_login = user.last_login.strftime("%d/%m/%Y %H:%M") if user.last_login else "—"
            data.append({"username": user.username, "full_name": user.full_name, "role": role_name, "status": user_state(user), "last_login": last_login,
                         "security": _security(user), "_id": user.id})
        self.data_table.set_data(data, len(data))

    def _show_error(self, error: Exception) -> None:
        if not shown_by_main_window(error):
            QMessageBox.critical(self, "Lỗi", str(error))

    def _who(self, user_id: int) -> str:
        """Name the account in a question, as the list shows it."""
        user = next(user for user in self._users if user.id == user_id)
        return f"{user.username} ({user.full_name})"

    def _on_search(self, text: str) -> None: self._apply_filters()

    def _on_row_double_clicked(self, row: int) -> None:
        data_index = self.data_table.data_index_for_visible_row(row)
        if 0 <= data_index < len(self._filtered): self._show_user_detail(self._filtered[data_index].id)

    def _on_context_menu(self, pos, row: int) -> None:
        data_index = self.data_table.data_index_for_visible_row(row)
        if data_index < 0 or data_index >= len(self._filtered): return
        user = self._filtered[data_index]; menu = QMenu(self)
        add_row_actions(menu, [
            RowAction("Xem chi tiết", lambda: self._show_user_detail(user.id), main=True),
            *self._employee_actions(user),
        ])
        can_update = self._service.has_permission(PermissionDefinitions.USER_UPDATE)
        can_reset = self._service.has_permission(PermissionDefinitions.USER_RESET_PASSWORD)
        can_delete = self._service.has_permission(PermissionDefinitions.USER_DELETE)
        edit_action = QAction("Sửa", self); edit_action.setEnabled(self._write_enabled and can_update); edit_action.triggered.connect(lambda: self._show_edit_dialog(user.id)); menu.addAction(edit_action)
        reset_action = QAction("Đặt lại mật khẩu", self); reset_action.setEnabled(self._write_enabled and can_reset); reset_action.triggered.connect(lambda: self._reset_password(user.id)); menu.addAction(reset_action)
        menu.addSeparator()
        if user.is_active:
            deactivate_action = QAction("Ngừng dùng tài khoản", self); deactivate_action.setEnabled(self._write_enabled and can_update); deactivate_action.triggered.connect(lambda: self._toggle_active(user.id, False)); menu.addAction(deactivate_action)
        else:
            activate_action = QAction("Cho dùng lại", self); activate_action.setEnabled(self._write_enabled and can_update); activate_action.triggered.connect(lambda: self._toggle_active(user.id, True)); menu.addAction(activate_action)
        if user.is_locked:
            unlock_action = QAction("Mở khóa", self); unlock_action.setEnabled(self._write_enabled and can_update); unlock_action.triggered.connect(lambda: self._unlock_user(user.id)); menu.addAction(unlock_action)
        menu.addSeparator()
        delete_action = QAction("Xóa hẳn tài khoản", self)
        delete_action.setEnabled(self._write_enabled and can_delete)
        delete_action.triggered.connect(lambda: self._delete_user(user.id))
        menu.addAction(delete_action)
        menu.exec(pos)

    def _employee_actions(self, user: User) -> List[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or user.employee is None:
            return []
        return records.employee_action(user.employee.id)

    def _show_user_detail(self, user_id: int) -> None:
        show_user_detail(self._service, user_id, self)

    @in_background()
    def _show_add_dialog(self) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_CREATE): notify(self._notification_service, "Bạn không có quyền thêm tài khoản.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi thêm tài khoản.", "warning"); return
        dialog = yield opening(
            lambda: UserFormDialog(self._service, parent=self),
            lambda: at_once(Read(self._service, "get_all_roles")),
            title="Thêm tài khoản", size=(400, 420),
        )
        if dialog.exec() == UserFormDialog.DialogCode.Accepted: show_change(self, self.refresh)

    @in_background()
    def _show_edit_dialog(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_UPDATE): notify(self._notification_service, "Bạn không có quyền làm việc này.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi sửa tài khoản.", "warning"); return
        dialog = yield opening(
            lambda: UserFormDialog(self._service, user_id=user_id, parent=self),
            lambda: at_once(Read(self._service, "get_all_roles"), Read(self._service, "get_user", user_id)),
            title="Sửa tài khoản", size=(400, 420),
        )
        if dialog.exec() == UserFormDialog.DialogCode.Accepted: show_change(self, self.refresh)

    @in_background("Đang đặt lại…")
    def _reset_password(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_RESET_PASSWORD): notify(self._notification_service, "Bạn không có quyền làm việc này.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi đặt lại mật khẩu.", "warning"); return
        reply = QMessageBox.question(self, "Đặt lại mật khẩu", f"Đặt lại mật khẩu cho {self._who(user_id)}? Lần đăng nhập sau, người này phải đổi mật khẩu.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            try:
                new_password = yield lambda: self._service.reset_user_password(user_id)
                if server_mode():
                    TemporaryPasswordDialog(
                        "Đã đặt lại mật khẩu", "Người dùng phải đổi mật khẩu này ở lần đăng nhập sau.",
                        new_password, self,
                    ).exec()
                else:
                    QMessageBox.information(self, "Đã đặt lại mật khẩu", f"Mật khẩu tạm: {new_password}\n\nNgười dùng phải đổi mật khẩu này ở lần đăng nhập sau.")
                show_change(self, self.refresh)
            except Exception as e:
                logger.exception("Reset password failed"); self._show_error(e)

    @in_background("Đang lưu…", done="Đã lưu")
    def _toggle_active(self, user_id: int, active: bool) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_UPDATE): notify(self._notification_service, "Bạn không có quyền làm việc này.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi đổi tình trạng tài khoản.", "warning"); return
        action = "Cho dùng lại" if active else "Ngừng dùng"
        reply = QMessageBox.question(self, f"{action} tài khoản", f"{action} {self._who(user_id)}?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            try: yield lambda: self._service.set_user_active(user_id, active); show_change(self, self.refresh)
            except UserLifecycleError as e: QMessageBox.warning(self, "Không làm được", str(e))
            except Exception as e: logger.exception("Changing the account state failed"); self._show_error(e)

    @in_background("Đang xóa…")
    def _delete_user(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_DELETE):
            notify(self._notification_service, "Chỉ quản trị viên được xóa hẳn tài khoản.", "warning"); return
        if not can_write(self._collaboration_manager):
            notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi xóa tài khoản.", "warning"); return
        try:
            user = yield lambda: self._service.get_user(user_id)
        except Exception as e:
            logger.exception("Could not read the account to delete"); self._show_error(e); return
        if user is None:
            QMessageBox.warning(self, "Xóa tài khoản", "Tài khoản này không còn nữa."); show_change(self, self.refresh); return
        warning = (
            f"Xóa hẳn tài khoản “{user.username}”?\n\n"
            "Chỉ tài khoản đăng nhập bị xóa. Hồ sơ nhân viên và lịch sử làm việc vẫn còn.\n\n"
            "Tài khoản của nhân viên thì không xóa hẳn được. Hãy chọn “Ngừng dùng tài khoản”.\n\n"
            "Xóa rồi không lấy lại được."
        )
        reply = QMessageBox.warning(self, "Xóa hẳn tài khoản", warning,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel)
        if reply != QMessageBox.StandardButton.Yes: return
        try:
            yield lambda: self._service.delete_user(user_id)
            show_change(self, self.refresh)
            QMessageBox.information(self, "Đã xóa tài khoản", f"Đã xóa tài khoản “{user.username}”.")
        except UserLifecycleError as e:
            QMessageBox.warning(self, "Không xóa được", str(e))
        except UserNotFoundError:
            show_change(self, self.refresh); QMessageBox.warning(self, "Xóa tài khoản", "Tài khoản này không còn nữa.")
        except Exception as e:
            logger.exception("Delete account failed"); self._show_error(e)

    @in_background("Đang mở khóa…")
    def _unlock_user(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_UPDATE): notify(self._notification_service, "Bạn không có quyền làm việc này.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi mở khóa tài khoản.", "warning"); return
        try: yield lambda: self._service.unlock_user(user_id); show_change(self, self.refresh); QMessageBox.information(self, "Đã mở khóa", "Đã mở khóa tài khoản.")
        except Exception as e: logger.exception("Unlock failed"); self._show_error(e)

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.add_btn.setEnabled(self._write_enabled)
