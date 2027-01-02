# -*- coding: utf-8 -*-
"""RoleFormDialog - create or edit a custom role and its permission matrix."""
from typing import Optional, Set

from PySide6.QtWidgets import (
    QVBoxLayout, QFormLayout, QLineEdit, QTextEdit, QScrollArea,
    QWidget, QGroupBox, QCheckBox, QHBoxLayout, QPushButton, QMessageBox,
    QLabel
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.core.based_on import based_on
from centermanager.services.permission_service import PermissionService, RoleLifecycleError
from centermanager.ui.background_action import in_background
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine, found


class RoleFormDialog(AppDialog):
    def __init__(self, permission_service: PermissionService, role_id: Optional[int] = None, parent=None,
                 *, viewing: bool = False, may_edit: bool = True):
        """``viewing``: opened to look at; "Edit", for a user who ``may_edit``, unlocks it."""
        super().__init__(parent)
        self._service = permission_service
        self._role_id = role_id
        self._is_edit = role_id is not None
        self._permission_checks: dict[str, QCheckBox] = {}
        self._role = None
        self._viewing = viewing
        self._may_edit = may_edit
        self.setWindowTitle("Edit Role" if self._is_edit else "Add Role")
        self.setMinimumWidth(620)
        self.resize(720, 650)
        self._setup_ui()
        try:
            if self._is_edit:
                self._load_role()
                self._set_viewing(viewing)
            else:
                self._load_permissions(set())
        except Exception as exc:
            if not shown_by_main_window(exc):
                raise
            close_unloaded(self)

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.name_edit = QLineEdit(); self.name_edit.setPlaceholderText("e.g. assistant_manager")
        self.display_name_edit = QLineEdit(); self.display_name_edit.setPlaceholderText("Role name shown to users")
        self.description_edit = QTextEdit(); self.description_edit.setFixedHeight(70)
        form.addRow("Role key *", self.name_edit)
        form.addRow("Display name *", self.display_name_edit)
        form.addRow("Description", self.description_edit)
        layout.addLayout(form)

        self.system_notice = QLabel()
        self.system_notice.setWordWrap(True)
        self.system_notice.setVisible(False)
        layout.addWidget(self.system_notice)

        layout.addWidget(QLabel("Permissions"))
        self.permissions_area = QScrollArea(); self.permissions_area.setWidgetResizable(True)
        self.permissions_container = QWidget(); self.permissions_layout = QVBoxLayout(self.permissions_container)
        self.permissions_area.setWidget(self.permissions_container)
        layout.addWidget(self.permissions_area, 1)

        self.unsaved_line = UnsavedLine(self, reload=self._reload)
        layout.addWidget(self.unsaved_line)
        buttons = QHBoxLayout(); buttons.addStretch()
        self.edit_btn = QPushButton("Edit"); self.edit_btn.setVisible(False)
        self.edit_btn.clicked.connect(lambda: self._set_viewing(False)); buttons.addWidget(self.edit_btn)
        self.save_btn = QPushButton("Save"); self.cancel_btn = QPushButton("Cancel")
        buttons.addWidget(self.save_btn); buttons.addWidget(self.cancel_btn); layout.addLayout(buttons)
        self.save_btn.clicked.connect(self._save); self.cancel_btn.clicked.connect(self.reject)

    def _load_role(self):
        role = self._service.get_role(self._role_id)
        if role is None:
            QMessageBox.warning(self, "Error", "Role not found."); close_unloaded(self); return
        self._load_permissions(set())
        self._show_role(role)
        if self._role.is_system:
            self.system_notice.setText("This is a protected system role. Its role key and permissions cannot be changed.")
            self.system_notice.setVisible(True)

    def _set_viewing(self, viewing: bool):
        self._viewing = viewing
        self.setWindowTitle("Role" if viewing else "Edit Role")
        self.display_name_edit.setReadOnly(viewing)
        self.description_edit.setReadOnly(viewing)
        fixed = viewing or self._role is None or self._role.is_system
        for check in self._permission_checks.values(): check.setEnabled(not fixed)
        self.edit_btn.setVisible(viewing and self._may_edit)
        self.save_btn.setVisible(not viewing)
        self.save_btn.setEnabled(not viewing)
        self.cancel_btn.setText("Close" if viewing else "Cancel")

    def _reload(self):
        self._show_role(found(self._service.get_role(self._role_id)))

    def _show_role(self, role):
        self._role = role
        self.name_edit.setText(role.name); self.name_edit.setReadOnly(True)
        self.display_name_edit.setText(role.display_name)
        self.description_edit.setPlainText(role.description or "")
        selected = set(role.permission_names)
        for name, check in self._permission_checks.items():
            check.setChecked(name in selected)

    def _load_permissions(self, selected: Set[str]):
        for category, permissions in self._service.get_permissions_by_category().items():
            group = QGroupBox(category.replace("_", " ").title())
            box = QVBoxLayout(group)
            for permission in permissions:
                check = QCheckBox(permission.name)
                check.setChecked(permission.name in selected)
                if permission.description: check.setToolTip(permission.description)
                self._permission_checks[permission.name] = check
                box.addWidget(check)
            self.permissions_layout.addWidget(group)
        self.permissions_layout.addStretch()

    @in_background("Đang lưu…", done="Đã lưu", button="save_btn")
    def _save(self):
        name = self.name_edit.text().strip()
        display_name = self.display_name_edit.text().strip()
        description = self.description_edit.toPlainText().strip() or None
        # A list, because a set cannot be sent to a server.
        permissions = sorted(name for name, check in self._permission_checks.items() if check.isChecked())
        if not name or not display_name:
            QMessageBox.warning(self, "Validation", "Role key and display name are required."); return
        self.unsaved_line.clear()
        try:
            if self._is_edit:
                with based_on(self._role):
                    yield lambda: self._service.update_role(self._role_id, display_name, description, permissions)
            else:
                yield lambda: self._service.create_role(name, display_name, description, permissions)
            self.accept()
        except (ValueError, RoleLifecycleError) as exc:
            QMessageBox.warning(self, "Role", str(exc))
        except Exception as exc:
            if not self.unsaved_line.explain(exc):
                QMessageBox.critical(self, "Error", f"Could not save role: {exc}")
