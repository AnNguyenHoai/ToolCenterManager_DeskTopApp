# -*- coding: utf-8 -*-
"""
TeacherAssignmentDialog - assign/unassign teacher to classes.
"""
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QPushButton, QLabel, QMessageBox
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.core.current_user import get_current_user
from centermanager.models.role import RoleDefinitions
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.edit_access import can, server_mode
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.unsaved_line import UnsavedLine


class TeacherAssignmentDialog(AppDialog):
    assignments_changed = Signal()
    def __init__(
        self,
        assignment_service: TeacherAssignmentService,
        teacher_id: int,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        teacher_is_active: bool = True,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._assignment_service = assignment_service
        self._teacher_id = teacher_id
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._teacher_is_active = teacher_is_active
        self._all_classes: List = []
        self._assigned_ids: List[int] = []

        self.setWindowTitle("Phân công lớp")
        self.setMinimumSize(400, 300)
        self.setModal(True)

        self._setup_ui()
        self._load_data()
        self._update_write_state()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)

        # Available classes
        layout.addWidget(set_role(QLabel("Lớp chưa phân công"), "strong"))
        self.available_list = QListWidget()
        self.available_list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        layout.addWidget(self.available_list)

        # Buttons
        btn_layout = QHBoxLayout()
        self.assign_btn = QPushButton("Phân công")
        self.assign_btn.clicked.connect(self._assign_selected)
        self.unassign_btn = QPushButton("Gỡ khỏi lớp")
        self.unassign_btn.clicked.connect(self._unassign_selected)
        btn_layout.addWidget(self.assign_btn)
        btn_layout.addWidget(self.unassign_btn)
        layout.addLayout(btn_layout)

        # Assigned classes
        layout.addWidget(set_role(QLabel("Lớp đang dạy"), "strong"))
        self.assigned_list = QListWidget()
        self.assigned_list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        layout.addWidget(self.assigned_list)

        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        # Done
        done_btn = QPushButton("Đóng")
        done_btn.clicked.connect(self.accept)
        layout.addWidget(done_btn, 0, Qt.AlignmentFlag.AlignRight)

    def _can_manage_class_assignments(self) -> bool:
        if server_mode():
            return can(
                "TeacherAssignmentService.assign_teacher_to_class",
                "TeacherAssignmentService.unassign_teacher_from_class",
            )
        user = get_current_user()
        role_name = (
            getattr(getattr(user, "role", None), "name", None)
            if user is not None
            else None
        )
        return role_name in {
            RoleDefinitions.ADMIN,
            RoleDefinitions.MANAGER,
        }

    def _update_write_state(self) -> None:
        role_allowed = self._can_manage_class_assignments()
        can_assign = self._teacher_is_active and role_allowed
        self.assign_btn.setEnabled(can_assign)
        self.unassign_btn.setEnabled(role_allowed)

        if not role_allowed:
            message = "Chỉ quản trị viên hoặc quản lý được phân công lớp."
            self.assign_btn.setToolTip(message)
            self.unassign_btn.setToolTip(message)
        elif not self._teacher_is_active:
            self.assign_btn.setToolTip(
                "Giáo viên đang tạm ngưng không nhận thêm lớp."
            )

    def _ensure_write(self, action: str) -> bool:
        if self._collaboration_manager.ensure_write():
            return True
        self._notification_service.notify(
            f"Bấm “Bắt đầu sửa” trước khi {action}.", "warning"
        )
        return False

    def _load_data(self) -> None:
        try:
            self._all_classes = self._assignment_service.list_available_classes()
            self._assigned_ids = self._assignment_service.get_assigned_classes(self._teacher_id)
        except Exception as exc:
            if not shown_by_main_window(exc):
                raise
            close_unloaded(self)
            return

        self._update_lists()

    def _update_lists(self, selected=frozenset()) -> None:
        """Show both lists; ``selected`` are the classes to try again."""
        self.available_list.clear()
        self.assigned_list.clear()

        assigned_set = set(self._assigned_ids)

        for cls in self._all_classes:
            if cls.id in assigned_set:
                item = QListWidgetItem(cls.name)
                item.setData(Qt.ItemDataRole.UserRole, cls.id)
                self.assigned_list.addItem(item)
                item.setSelected(cls.id in selected)
            else:
                item = QListWidgetItem(cls.name)
                item.setData(Qt.ItemDataRole.UserRole, cls.id)
                self.available_list.addItem(item)
                item.setSelected(cls.id in selected)

    @in_background("Đang phân công…", done="Đã phân công")
    def _assign_selected(self) -> None:
        if not self._can_manage_class_assignments():
            self._notification_service.notify(
                "Chỉ quản trị viên hoặc quản lý được phân công lớp.",
                "warning",
            )
            return
        if not self._teacher_is_active:
            self._notification_service.notify(
                "Giáo viên đang tạm ngưng không nhận thêm lớp.", "warning"
            )
            return
        if not self._ensure_write("phân công lớp"):
            return
        changed, not_saved = False, set()
        self.unsaved_line.clear()
        items = self.available_list.selectedItems()
        for item in items:
            class_id = item.data(Qt.ItemDataRole.UserRole)
            try:
                yield lambda: self._assignment_service.assign_teacher_to_class(self._teacher_id, class_id)
                self._assigned_ids.append(class_id)
                changed = True
            except Exception as e:
                if self.unsaved_line.explain(e, "Chưa phân công lớp"):
                    not_saved = {
                        item.data(Qt.ItemDataRole.UserRole) for item in items
                    } - set(self._assigned_ids)
                    break
                QMessageBox.warning(self, "Chưa phân công được", str(e))
        self._update_lists(selected=not_saved)
        if changed:
            self.assignments_changed.emit()

    @in_background("Đang gỡ…", done="Đã gỡ")
    def _unassign_selected(self) -> None:
        if not self._can_manage_class_assignments():
            self._notification_service.notify(
                "Chỉ quản trị viên hoặc quản lý được phân công lớp.",
                "warning",
            )
            return
        if not self._ensure_write("gỡ lớp"):
            return
        changed, not_saved = False, set()
        self.unsaved_line.clear()
        items = self.assigned_list.selectedItems()
        for item in items:
            class_id = item.data(Qt.ItemDataRole.UserRole)
            try:
                yield lambda: self._assignment_service.unassign_teacher_from_class(self._teacher_id, class_id)
                self._assigned_ids.remove(class_id)
                changed = True
            except Exception as e:
                if self.unsaved_line.explain(e, "Chưa gỡ lớp"):
                    not_saved = {
                        item.data(Qt.ItemDataRole.UserRole) for item in items
                    } & set(self._assigned_ids)
                    break
                QMessageBox.warning(self, "Lỗi", str(e))
        self._update_lists(selected=not_saved)
        if changed:
            self.assignments_changed.emit()
