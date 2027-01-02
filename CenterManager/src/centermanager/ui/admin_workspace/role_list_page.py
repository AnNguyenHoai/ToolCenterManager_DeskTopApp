# -*- coding: utf-8 -*-
"""RoleListPage - Admin role and permission management."""
from typing import Optional, List

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QWidget, QVBoxLayout, QHBoxLayout, QMenu, QMessageBox

from centermanager.core.data_areas import DataArea
from centermanager.models.role import Role
from centermanager.services.permission_service import PermissionService, RoleLifecycleError
from centermanager.ui.design_system import SearchBar
from centermanager.ui.design_system.foundation import Button
from centermanager.ui.design_system.page import HeadBar
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.page_loading import Read, at_once, refresh_page, show_change
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, add_row_actions
from centermanager.ui.shared.sorting import sorted_records
from centermanager.ui.admin_workspace.admin_words import role_description, role_text
from centermanager.ui.admin_workspace.access import can_write, notify
from centermanager.ui.edit_access import server_mode
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.admin_workspace.role_form_dialog import RoleFormDialog
from centermanager.ui.background_action import in_background, opening


def _type(role: Role) -> str:
    return "Có sẵn" if role.is_system else "Tự tạo"


_SORT_VALUES = {
    "display_name": role_text,
    "name": lambda role: role.name,
    "description": role_description,
    "permissions": lambda role: len(role.permissions),
    "users": lambda role: len(role.users),
    "type": _type,
}


class RoleListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.ADMINISTRATION})

    role_selected = Signal(int)

    def __init__(self, permission_service: PermissionService, collaboration_manager, notification_service, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self._service = permission_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._write_enabled = can_write(collaboration_manager)
        self._roles: List[Role] = []
        self._filtered: List[Role] = []
        self._sort_key: Optional[str] = None
        self._sort_ascending = True
        self._setup_ui()
        if not server_mode(): self.refresh()  # There a page loads when it is opened.

    def _setup_ui(self):
        layout = QVBoxLayout(self); layout.setContentsMargins(0, 0, 0, 0); layout.setSpacing(0)
        self.head_bar = HeadBar()
        self.add_btn = self.head_bar.add(Button("Thêm vai trò"))
        self.add_btn.clicked.connect(self._show_add)
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))

        toolbar = QHBoxLayout(); toolbar.setContentsMargins(0, 0, 0, SPACING["sm"])
        self.search_bar = SearchBar("Tìm vai trò"); self.search_bar.text_changed.connect(lambda _: self._apply_filters())
        self.search_bar.setMaximumWidth(520)
        toolbar.addWidget(self.search_bar, 1); toolbar.addStretch()
        layout.addLayout(toolbar)
        self.data_table = DataTable([
            {"key": "display_name", "label": "Vai trò", "sortable": True, "strong": True},
            {"key": "name", "label": "Mã vai trò", "sortable": True},
            {"key": "description", "label": "Mô tả", "sortable": True},
            {"key": "permissions", "label": "Số quyền", "sortable": True, "align": "right"},
            {"key": "users", "label": "Số tài khoản", "sortable": True, "align": "right"},
            {"key": "type", "label": "Loại", "sortable": True},
        ], page_size=20)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.row_double_clicked.connect(self._edit_row)
        self.data_table.context_menu_requested.connect(self._context_menu)
        layout.addWidget(self.data_table)

    def page_reads(self):
        yield [Read(self._service, "get_all_roles")]

    def refresh(self):
        try:
            self._roles = self._service.get_all_roles(); self._apply_filters()
        except Exception as exc:
            if not shown_by_main_window(exc): raise
            self._roles = []; self._filtered = []
            show_not_loaded(self.data_table)

    def _apply_filters(self):
        q = self.search_bar.text().strip().lower()
        self._filtered = [r for r in self._roles if not q or q in r.name.lower() or q in role_text(r).lower() or q in role_description(r).lower()]
        if self._sort_key is not None:
            self._filtered = sorted_records(
                self._filtered, _SORT_VALUES[self._sort_key], self._sort_ascending
            )
        data = [{"display_name": role_text(r), "name": r.name, "description": role_description(r) or "—", "permissions": len(r.permissions), "users": len(r.users), "type": _type(r), "_id": r.id} for r in self._filtered]
        self.data_table.set_data(data, len(data))

    def _on_sort(self, key: str, ascending: bool) -> None:
        self._sort_key, self._sort_ascending = key, ascending
        self._apply_filters()

    def _edit_row(self, row):
        data_index = self.data_table.data_index_for_visible_row(row)
        if 0 <= data_index < len(self._filtered): self._show_edit(self._filtered[data_index].id)

    def _context_menu(self, pos, row):
        data_index = self.data_table.data_index_for_visible_row(row)
        if not 0 <= data_index < len(self._filtered): return
        role = self._filtered[data_index]; menu = QMenu(self)
        add_row_actions(menu, [RowAction("Xem hoặc sửa", lambda: self._show_edit(role.id), main=True)])
        if not role.is_system:
            delete = QAction("Xóa", self); delete.setEnabled(self._write_enabled); delete.triggered.connect(lambda: self._delete(role)); menu.addAction(delete)
        menu.exec(pos)

    @in_background()
    def _show_add(self):
        if not self._write_enabled: notify(self._notification_service, "Bấm “Bắt đầu sửa” trước khi thêm vai trò.", "warning"); return
        dialog = yield opening(
            lambda: RoleFormDialog(self._service, parent=self),
            lambda: at_once(Read(self._service, "get_permissions_by_category")),
            title="Thêm vai trò", size=(720, 650),
        )
        if dialog.exec(): show_change(self, self.refresh)

    @in_background()
    def _show_edit(self, role_id):
        """Open the role to look at; its "Edit" button lets a user with the right change it."""
        dialog = yield opening(
            lambda: RoleFormDialog(self._service, role_id, self, viewing=True, may_edit=self._write_enabled),
            lambda: at_once(
                Read(self._service, "get_role", role_id),
                Read(self._service, "get_permissions_by_category"),
            ),
            title="Sửa vai trò", size=(720, 650),
        )
        if dialog.exec(): show_change(self, self.refresh)

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete(self, role):
        if not self._write_enabled: return
        if QMessageBox.question(self, "Xóa vai trò", f"Xóa vai trò “{role_text(role)}”?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes: return
        try: yield lambda: self._service.delete_role(role.id); show_change(self, self.refresh)
        except RoleLifecycleError as exc: QMessageBox.warning(self, "Vai trò", str(exc))
        except Exception as exc:
            if not shown_by_main_window(exc): QMessageBox.critical(self, "Lỗi", str(exc))

    def set_write_enabled(self, enabled: bool):
        self._write_enabled = bool(enabled); self.add_btn.setEnabled(self._write_enabled)
