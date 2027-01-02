# -*- coding: utf-8 -*-
"""
ClassAssignmentDialog - assign teacher to class.
"""
from collections.abc import Iterator
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QMessageBox
)

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, button_row
from centermanager.client.read_ahead import Read
from centermanager.services.class_service import ClassService
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.core.current_user import get_current_user
from centermanager.models.role import RoleDefinitions
from centermanager.ui.background_action import in_background
from centermanager.ui.edit_access import can, server_mode
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine


class ClassAssignmentDialog(AppDialog):
    assignment_changed = Signal(int)
    @staticmethod
    def reads(class_service, class_id: int) -> Iterator[list[Read]]:
        """What the constructor reads."""
        yield [
            Read(class_service, "list_active_teachers"),
            Read(class_service, "get_class_with_details", class_id),
        ]

    def __init__(
        self,
        class_service: ClassService,
        class_id: int,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._class_service = class_service
        self._class_id = class_id
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._all_teachers: List = []
        self._assigned_ids: List[int] = []

        self.setWindowTitle("Phân công giáo viên")
        self.setMinimumSize(400, 300)
        self.setModal(True)

        self._setup_ui()
        self._load_data()
        self._update_write_state()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Available teachers
        layout.addWidget(set_role(QLabel("Giáo viên có thể phân công"), "strong"))
        self.available_list = QListWidget()
        self.available_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        layout.addWidget(self.available_list)

        # Buttons
        btn_layout = QHBoxLayout()
        self.assign_btn = QPushButton("Phân công")
        self.assign_btn.clicked.connect(self._assign_selected)
        btn_layout.addStretch()
        btn_layout.addWidget(self.assign_btn)
        layout.addLayout(btn_layout)

        # Assigned teachers
        layout.addWidget(set_role(QLabel("Đang dạy lớp này"), "strong"))
        self.assigned_list = QListWidget()
        self.assigned_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        layout.addWidget(self.assigned_list)

        self.unassign_btn = QPushButton("Gỡ khỏi lớp")
        self.unassign_btn.clicked.connect(self._unassign_selected)

        btn_layout2 = QHBoxLayout()
        btn_layout2.addStretch()
        btn_layout2.addWidget(self.unassign_btn)
        layout.addLayout(btn_layout2)

        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        # Done
        done_btn = QPushButton("Đóng")
        done_btn.clicked.connect(self.accept)
        layout.addLayout(button_row(done_btn))

    def _can_manage_assignments(self) -> bool:
        if server_mode():
            return can("ClassService.assign_teacher", "ClassService.remove_teacher")
        user = get_current_user()
        role_name = getattr(getattr(user, "role", None), "name", None) if user else None
        return role_name in {RoleDefinitions.ADMIN, RoleDefinitions.MANAGER}

    def _ensure_assignment_write(self, action: str) -> bool:
        if not self._can_manage_assignments():
            self._notification_service.notify(
                "Chỉ quản trị viên và quản lý được phân công giáo viên.",
                "warning",
            )
            return False
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(f"Bấm “Bắt đầu sửa” trước khi {action}.", "warning")
            return False
        return True

    def _update_write_state(self) -> None:
        enabled = self._can_manage_assignments() and self._collaboration_manager.ensure_write()
        self.assign_btn.setEnabled(enabled)
        self.unassign_btn.setEnabled(enabled)

    def _load_data(self) -> None:
        self._all_teachers = self._class_service.list_active_teachers()
        class_obj = self._class_service.get_class_with_details(self._class_id)
        self._assigned_ids = [t.id for t in class_obj.teachers]
        self._update_lists()

    def _update_lists(self) -> None:
        self.available_list.clear()
        self.assigned_list.clear()

        assigned_set = set(self._assigned_ids)

        for t in self._all_teachers:
            if t.id in assigned_set:
                item = QListWidgetItem(f"{t.full_name} ({t.teacher_code})")
                item.setData(Qt.ItemDataRole.UserRole, t.id)
                self.assigned_list.addItem(item)
            else:
                item = QListWidgetItem(f"{t.full_name} ({t.teacher_code})")
                item.setData(Qt.ItemDataRole.UserRole, t.id)
                self.available_list.addItem(item)

    @in_background("Đang phân công…", done="Đã phân công")
    def _assign_selected(self) -> None:
        if not self._ensure_assignment_write("phân công giáo viên"):
            return
        items = self.available_list.selectedItems()
        if not items:
            QMessageBox.warning(self, "Chưa chọn", "Hãy chọn một giáo viên.")
            return
        item = items[0]
        teacher_id = item.data(Qt.ItemDataRole.UserRole)

        self.unsaved_line.clear()
        try:
            yield lambda: self._class_service.assign_teacher(self._class_id, teacher_id)
            self._assigned_ids.append(teacher_id)
            self._update_lists()
            self.assignment_changed.emit(self._class_id)
        except Exception as e:
            self.unsaved_line.explain(e, "Chưa phân công giáo viên")
            if not shown_by_main_window(e):
                QMessageBox.warning(self, "Chưa lưu", str(e))

    @in_background("Đang gỡ…", done="Đã gỡ")
    def _unassign_selected(self) -> None:
        if not self._ensure_assignment_write("gỡ giáo viên"):
            return
        items = self.assigned_list.selectedItems()
        if not items:
            QMessageBox.warning(self, "Chưa chọn", "Hãy chọn một giáo viên.")
            return
        item = items[0]
        teacher_id = item.data(Qt.ItemDataRole.UserRole)

        self.unsaved_line.clear()
        try:
            yield lambda: self._class_service.remove_teacher(self._class_id, teacher_id)
            self._assigned_ids.remove(teacher_id)
            self._update_lists()
            self.assignment_changed.emit(self._class_id)
        except Exception as e:
            self.unsaved_line.explain(e, "Chưa gỡ giáo viên")
            if not shown_by_main_window(e):
                QMessageBox.warning(self, "Chưa lưu", str(e))