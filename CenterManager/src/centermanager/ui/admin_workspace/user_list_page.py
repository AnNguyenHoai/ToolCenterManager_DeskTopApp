# -*- coding: utf-8 -*-
"""UserListPage - Admin user management with collaboration support."""
import logging
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
    QFrame, QMessageBox, QMenu, QComboBox
)
from PySide6.QtGui import QAction

from centermanager.client.read_ahead import Read
from centermanager.core.data_areas import DataArea
from centermanager.models.user import User
from centermanager.services.permission_service import PermissionService, UserNotFoundError, UserLifecycleError
from centermanager.ui.design_system import SearchBar, PrimaryButton, SecondaryButton
from centermanager.ui.design_system.tokens import COLORS, SPACING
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
from centermanager.ui.admin_workspace.access import can_write, notify
from centermanager.models.permission import PermissionDefinitions
from centermanager.ui.background_action import in_background, opening

logger = logging.getLogger(__name__)


def _status(user: User) -> str:
    if user.is_locked:
        return "Locked"
    return "Active" if user.is_active else "Inactive"


def _security(user: User) -> str:
    if user.is_locked:
        return "Locked"
    return "Change password" if user.force_password_change else "OK"


_SORT_VALUES = {
    "username": lambda user: user.username,
    "full_name": lambda user: user.full_name,
    "role": lambda user: user.role.display_name if user.role else None,
    "status": _status,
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
        toolbar = QWidget()
        toolbar.setStyleSheet(f"""
            background: {COLORS['surface']};
            padding: {SPACING['sm']}px {SPACING['md']}px;
            border-bottom: 1px solid {COLORS['border_light']};
        """)
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar_layout.setSpacing(SPACING['sm'])
        self.search_bar = SearchBar("Search by username, name, email...")
        self.search_bar.text_changed.connect(self._on_search)
        toolbar_layout.addWidget(self.search_bar)
        self.role_filter = QComboBox(); self.role_filter.addItem("All roles", None)
        self.role_filter.currentIndexChanged.connect(self._apply_filters); toolbar_layout.addWidget(self.role_filter)
        self.status_filter = QComboBox(); self.status_filter.addItem("All statuses", None)
        self.status_filter.addItem("Active", "active"); self.status_filter.addItem("Inactive", "inactive"); self.status_filter.addItem("Locked", "locked")
        self.status_filter.currentIndexChanged.connect(self._apply_filters); toolbar_layout.addWidget(self.status_filter)
        self.password_filter = QComboBox(); self.password_filter.addItem("Password: all", None)
        self.password_filter.addItem("Change required", True); self.password_filter.addItem("No change required", False)
        self.password_filter.currentIndexChanged.connect(self._apply_filters); toolbar_layout.addWidget(self.password_filter)
        self.refresh_btn = SecondaryButton("🔄 Refresh"); self.refresh_btn.setFixedHeight(34); self.refresh_btn.clicked.connect(lambda: refresh_page(self)); toolbar_layout.addWidget(self.refresh_btn)
        self.add_btn = PrimaryButton("+ Add User"); self.add_btn.setFixedHeight(34); self.add_btn.clicked.connect(self._show_add_dialog); toolbar_layout.addWidget(self.add_btn)
        layout.addWidget(toolbar)
        columns = [
            {"key": "username", "label": "Username", "sortable": True}, {"key": "full_name", "label": "Name", "sortable": True},
            {"key": "role", "label": "Role", "sortable": True}, {"key": "status", "label": "Status", "sortable": True},
            {"key": "last_login", "label": "Last Login", "sortable": True}, {"key": "security", "label": "Security", "sortable": True},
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
            self.role_filter.blockSignals(True); self.role_filter.clear(); self.role_filter.addItem("All roles", None)
            for role in roles: self.role_filter.addItem(role.display_name, role.id)
            idx = self.role_filter.findData(current_role); self.role_filter.setCurrentIndex(max(0, idx)); self.role_filter.blockSignals(False)
            self._apply_filters()
        except Exception as exc:
            logger.exception("Failed to refresh user list")
            if shown_by_main_window(exc):
                self._users = []; self._filtered = []
                show_not_loaded(self.data_table)
            else:
                QMessageBox.critical(self, "Error", "Failed to load users.")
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
            role_name = user.role.display_name if user.role else "No Role"
            last_login = user.last_login.strftime("%d/%m/%Y %H:%M") if user.last_login else "-"
            data.append({"username": user.username, "full_name": user.full_name, "role": role_name, "status": _status(user), "last_login": last_login,
                         "security": _security(user), "_id": user.id})
        self.data_table.set_data(data, len(data))

    def _show_error(self, error: Exception) -> None:
        if not shown_by_main_window(error):
            QMessageBox.critical(self, "Error", str(error))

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
            RowAction("View Details", lambda: self._show_user_detail(user.id), main=True),
            *self._employee_actions(user),
        ])
        can_update = self._service.has_permission(PermissionDefinitions.USER_UPDATE)
        can_reset = self._service.has_permission(PermissionDefinitions.USER_RESET_PASSWORD)
        can_delete = self._service.has_permission(PermissionDefinitions.USER_DELETE)
        edit_action = QAction("Edit", self); edit_action.setEnabled(self._write_enabled and can_update); edit_action.triggered.connect(lambda: self._show_edit_dialog(user.id)); menu.addAction(edit_action)
        reset_action = QAction("Reset Password", self); reset_action.setEnabled(self._write_enabled and can_reset); reset_action.triggered.connect(lambda: self._reset_password(user.id)); menu.addAction(reset_action)
        menu.addSeparator()
        if user.is_active:
            deactivate_action = QAction("Deactivate Account", self); deactivate_action.setEnabled(self._write_enabled and can_update); deactivate_action.triggered.connect(lambda: self._toggle_active(user.id, False)); menu.addAction(deactivate_action)
        else:
            activate_action = QAction("Activate Account", self); activate_action.setEnabled(self._write_enabled and can_update); activate_action.triggered.connect(lambda: self._toggle_active(user.id, True)); menu.addAction(activate_action)
        if user.is_locked:
            unlock_action = QAction("Unlock", self); unlock_action.setEnabled(self._write_enabled and can_update); unlock_action.triggered.connect(lambda: self._unlock_user(user.id)); menu.addAction(unlock_action)
        menu.addSeparator()
        delete_action = QAction("Delete Account Permanently", self)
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
        if not self._service.has_permission(PermissionDefinitions.USER_CREATE): notify(self._notification_service, "Permission denied: user.create is required.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "You must be in WRITE mode to add a user.", "warning"); return
        dialog = yield opening(
            lambda: UserFormDialog(self._service, parent=self),
            lambda: at_once(Read(self._service, "get_all_roles")),
            title="Create User Account", size=(400, 420),
        )
        if dialog.exec() == UserFormDialog.DialogCode.Accepted: show_change(self, self.refresh)

    @in_background()
    def _show_edit_dialog(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_UPDATE): notify(self._notification_service, "Permission denied.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "You must be in WRITE mode to edit a user.", "warning"); return
        dialog = yield opening(
            lambda: UserFormDialog(self._service, user_id=user_id, parent=self),
            lambda: at_once(Read(self._service, "get_all_roles"), Read(self._service, "get_user", user_id)),
            title="Edit User", size=(400, 420),
        )
        if dialog.exec() == UserFormDialog.DialogCode.Accepted: show_change(self, self.refresh)

    @in_background("Đang đặt lại…")
    def _reset_password(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_RESET_PASSWORD): notify(self._notification_service, "Permission denied.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "You must be in WRITE mode to reset password.", "warning"); return
        reply = QMessageBox.question(self, "Reset Password", f"Reset password for {self._who(user_id)}? They will need to change it on next login.", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            try:
                new_password = yield lambda: self._service.reset_user_password(user_id)
                if server_mode():
                    TemporaryPasswordDialog(
                        "Password Reset", "User must change this password on next login.",
                        new_password, self,
                    ).exec()
                else:
                    QMessageBox.information(self, "Password Reset", f"Temporary password: {new_password}\n\nUser must change this password on next login.")
                show_change(self, self.refresh)
            except Exception as e:
                logger.exception("Reset password failed"); self._show_error(e)

    @in_background("Đang lưu…", done="Đã lưu")
    def _toggle_active(self, user_id: int, active: bool) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_UPDATE): notify(self._notification_service, "Permission denied.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "You must be in WRITE mode to change user status.", "warning"); return
        action = "Activate" if active else "Deactivate"
        reply = QMessageBox.question(self, f"{action} User", f"{action} {self._who(user_id)}?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        if reply == QMessageBox.StandardButton.Yes:
            try: yield lambda: self._service.set_user_active(user_id, active); show_change(self, self.refresh)
            except UserLifecycleError as e: QMessageBox.warning(self, "Action blocked", str(e))
            except Exception as e: logger.exception(f"{action} failed"); self._show_error(e)

    @in_background("Đang xóa…")
    def _delete_user(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_DELETE):
            notify(self._notification_service, "Only an administrator can permanently delete accounts.", "warning"); return
        if not can_write(self._collaboration_manager):
            notify(self._notification_service, "You must be in WRITE mode to delete an account.", "warning"); return
        try:
            user = yield lambda: self._service.get_user(user_id)
        except Exception as e:
            logger.exception("Could not read the account to delete"); self._show_error(e); return
        if user is None:
            QMessageBox.warning(self, "Delete Account", "Account no longer exists."); show_change(self, self.refresh); return
        warning = (
            f"Permanently delete account '{user.username}'?\n\n"
            "This removes only the login account. Employee records and work history are never deleted by this action.\n\n"
            "If this account belongs to an employee, Deactivate the account instead; linked employee accounts are protected from hard deletion.\n\n"
            "This action cannot be undone."
        )
        reply = QMessageBox.warning(self, "Delete Account Permanently", warning,
                                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                    QMessageBox.StandardButton.Cancel)
        if reply != QMessageBox.StandardButton.Yes: return
        try:
            yield lambda: self._service.delete_user(user_id)
            show_change(self, self.refresh)
            QMessageBox.information(self, "Account Deleted", f"Account '{user.username}' was deleted.")
        except UserLifecycleError as e:
            QMessageBox.warning(self, "Delete blocked", str(e))
        except UserNotFoundError:
            show_change(self, self.refresh); QMessageBox.warning(self, "Delete Account", "Account no longer exists.")
        except Exception as e:
            logger.exception("Delete account failed"); self._show_error(e)

    @in_background("Đang mở khóa…")
    def _unlock_user(self, user_id: int) -> None:
        if not self._service.has_permission(PermissionDefinitions.USER_UPDATE): notify(self._notification_service, "Permission denied.", "warning"); return
        if not can_write(self._collaboration_manager): notify(self._notification_service, "You must be in WRITE mode to unlock a user.", "warning"); return
        try: yield lambda: self._service.unlock_user(user_id); show_change(self, self.refresh); QMessageBox.information(self, "Unlocked", "User account has been unlocked.")
        except Exception as e: logger.exception("Unlock failed"); self._show_error(e)

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.add_btn.setEnabled(self._write_enabled)
