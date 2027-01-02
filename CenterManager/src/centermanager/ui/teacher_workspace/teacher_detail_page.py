# -*- coding: utf-8 -*-
"""
TeacherDetailPage - full teacher profile.
Now with collaboration support.
"""
import logging
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QMessageBox
)

from centermanager.core.data_areas import DataArea
from centermanager.models.teacher import Teacher
from centermanager.core.current_user import get_current_user
from centermanager.models.role import RoleDefinitions
from centermanager.services.teacher_service import TeacherService
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.services.teacher_document_service import TeacherDocumentService
from centermanager.services.teacher_timeline_service import TeacherTimelineService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import Button, ButtonVariant, EmptyState
from centermanager.ui.design_system.page import FactLine, PageHead
from centermanager.ui.page_loading import Read, at_once, show_change
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.teacher_workspace.teacher_form_dialog import TeacherFormDialog
from centermanager.ui.teacher_workspace.teacher_assignment_dialog import TeacherAssignmentDialog
from centermanager.ui.teacher_workspace.teacher_documents_widget import TeacherDocumentsWidget
from centermanager.ui.timeline import TimelineWidget
from centermanager.services.teacher_service import TeacherNotFoundError
from centermanager.ui.edit_access import can, restrict, server_mode
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.words import state_tone, teacher_state_text

logger = logging.getLogger(__name__)

_ASSIGNMENT_METHODS = (
    "TeacherAssignmentService.list_available_classes",
    "TeacherAssignmentService.get_assigned_classes",
    "TeacherAssignmentService.assign_teacher_to_class",
    "TeacherAssignmentService.unassign_teacher_from_class",
)


class TeacherDetailPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.TEACHERS, DataArea.CLASSES})

    HAS_OWN_HEAD = True

    back_clicked = Signal()
    teacher_updated = Signal()
    class_clicked = Signal(int)

    def __init__(
        self,
        teacher_service: TeacherService,
        assignment_service: TeacherAssignmentService,
        document_service: TeacherDocumentService,
        timeline_service: TeacherTimelineService,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self._teacher_service = teacher_service
        self._assignment_service = assignment_service
        self._document_service = document_service
        self._timeline_service = timeline_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._current_teacher_id: Optional[int] = None
        self._current_teacher: Optional[Teacher] = None

        self._setup_ui()
        self._show_empty()

    def _setup_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, SPACING["xs"], 0, 0)
        main_layout.setSpacing(SPACING["md"])

        self.head = PageHead("Giáo viên", back="Quay lại", parent=self)
        self.back_btn = self.head.back_button
        self.head.back_clicked.connect(self.back_clicked)
        self.name_label = self.head.title_label
        self.status_badge = self.head.status_badge
        self.edit_btn = self.head.add(Button("Sửa"))
        self.edit_btn.clicked.connect(self._on_edit)
        self.restore_btn = self.head.add(Button("Khôi phục"))
        self.restore_btn.clicked.connect(self._on_restore)
        self.restore_btn.setVisible(False)
        main_layout.addWidget(self.head)

        self.not_loaded_state = EmptyState(icon=None, title="", description="", parent=self)
        self.not_loaded_state.setVisible(False)
        main_layout.addWidget(self.not_loaded_state, 1)

        self.professional_widget = FactLine(self)
        self.code_label = self.professional_widget.add("Mã")
        self.phone_label = self.professional_widget.add("Điện thoại")
        self.email_label = self.professional_widget.add("Email", share=1)
        self.join_date_label = self.professional_widget.add("Ngày vào làm")
        main_layout.addWidget(self.professional_widget)

        self.content = QScrollArea()
        self.content.setWidgetResizable(True)
        self.content.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, SPACING["xs"], SPACING["sm"], 0)
        container_layout.setSpacing(SPACING["xl"])

        self.classes_widget = QWidget()
        classes_layout = QVBoxLayout(self.classes_widget)
        classes_layout.setContentsMargins(0, 0, 0, 0)
        classes_layout.setSpacing(SPACING["sm"])
        classes_header_row = QHBoxLayout()
        classes_header_row.addWidget(set_role(QLabel("Lớp đang dạy"), "sectionTitle"))
        classes_header_row.addStretch()
        self.manage_classes_btn = Button("Phân công lớp", variant=ButtonVariant.SECONDARY)
        self.manage_classes_btn.clicked.connect(self._on_manage_classes)
        classes_header_row.addWidget(self.manage_classes_btn)
        classes_layout.addLayout(classes_header_row)
        self.classes_container = QWidget()
        self.classes_container_layout = QVBoxLayout(self.classes_container)
        self.classes_container_layout.setSpacing(SPACING["xs"])
        self.classes_container_layout.setContentsMargins(0, 0, 0, 0)
        classes_layout.addWidget(self.classes_container)
        container_layout.addWidget(self.classes_widget)

        self.documents_widget = TeacherDocumentsWidget(self._document_service)
        self.documents_widget.document_changed.connect(self._on_data_changed)
        container_layout.addWidget(self.documents_widget)

        container_layout.addWidget(set_role(QLabel("Lịch sử"), "sectionTitle"))
        self.timeline_widget = TimelineWidget()
        container_layout.addWidget(self.timeline_widget)

        container_layout.addStretch()
        self.content.setWidget(container)
        main_layout.addWidget(self.content, 1)

    def _show_empty(self) -> None:
        self.professional_widget.setVisible(False)
        self.content.setVisible(False)
        self.edit_btn.setVisible(False)
        self.restore_btn.setVisible(False)
        self.head.set_title("Giáo viên")
        self.head.set_status("")

    def _show_not_loaded(self, title: str, text: str) -> None:
        self._show_empty()
        self.not_loaded_state.title_label.setText(title)
        self.not_loaded_state.message_label.setText(text)
        self.not_loaded_state.message_label.setVisible(True)
        self.not_loaded_state.setVisible(True)

    def _show_detail(self) -> None:
        self.not_loaded_state.setVisible(False)
        self.professional_widget.setVisible(True)
        self.content.setVisible(True)

    def reads_for(self, teacher_id: int):
        """What ``load_teacher`` reads."""
        found, *_others = yield [
            Read(self._teacher_service, "get_teacher_with_details", teacher_id),
            Read(self._document_service, "get_documents_for_teacher", teacher_id),
            Read(self._timeline_service, "get_teacher_timeline", teacher_id),
        ]
        if found is None:
            yield [Read(self._teacher_service, "get_archived_teacher", teacher_id)]

    def load_teacher(self, teacher_id: int) -> None:
        try:
            try:
                teacher = self._teacher_service.get_teacher_with_details(teacher_id)
            except Exception as exc:
                if server_mode() and not isinstance(exc, TeacherNotFoundError):
                    raise
                teacher = self._teacher_service.get_archived_teacher(teacher_id)
            self._current_teacher_id = teacher.id
            self._current_teacher = teacher
            self._populate(teacher)
            self._show_detail()
        except TeacherNotFoundError:
            logger.warning("Teacher %s not found", teacher_id)
            self._show_not_loaded(
                "Giáo viên này không còn trong dữ liệu",
                "Có thể người khác vừa xóa. Bấm “Quay lại” để quay lại.",
            )
        except Exception:
            logger.exception("Error loading teacher %s", teacher_id)
            self._show_not_loaded(
                "Chưa tải được giáo viên", "Bấm “Quay lại” để quay lại rồi mở lại."
            )

    def _populate(self, teacher: Teacher) -> None:
        state = "ARCHIVED" if teacher.deleted_at is not None else teacher.status
        self.head.set_title(teacher.full_name)
        self.head.set_status(teacher_state_text(state), state_tone(state))
        self.code_label.setText(teacher.teacher_code)
        self.phone_label.setText(teacher.phone or "—")
        self.email_label.setText(teacher.email or "—")
        self.join_date_label.setText(f"{teacher.join_date:%d/%m/%Y}" if teacher.join_date else "—")
        self.restore_btn.setVisible(teacher.deleted_at is not None)
        self.edit_btn.setVisible(teacher.deleted_at is None)
        self.manage_classes_btn.setEnabled(
            teacher.deleted_at is None
            and self.edit_btn.isEnabled()
            and self._can_manage_class_assignments()
        )
        if server_mode():
            # No edit session tells when to look at the buttons again.
            self.set_write_enabled(True)

        # Assigned classes
        self._update_classes(teacher.assigned_classes)

        # Documents
        self.documents_widget.owner_name = teacher.teacher_code
        self.documents_widget.set_teacher(teacher.id)

        # Timeline
        events = self._timeline_service.get_teacher_timeline(teacher.id)
        self.timeline_widget.set_events(events)

    def _update_classes(self, classes) -> None:
        while self.classes_container_layout.count():
            child = self.classes_container_layout.takeAt(0)
            if child.widget():
                child.widget().hide()  # It is only deleted by the next round of events.
                child.widget().deleteLater()

        if not classes:
            label = QLabel("Chưa dạy lớp nào.")
            set_role(label, "quiet")
            self.classes_container_layout.addWidget(label)
            return

        for cls in classes:
            btn = QPushButton(cls.name)
            set_role(btn, "link")
            restrict(btn, "ClassService.get_class_with_details")
            btn.clicked.connect(lambda checked, cid=cls.id: self.class_clicked.emit(cid))
            self.classes_container_layout.addWidget(btn, 0, Qt.AlignmentFlag.AlignLeft)

    def _can_manage_class_assignments(self) -> bool:
        """Only administrators and managers may change teacher assignments."""
        if server_mode():
            return can(*_ASSIGNMENT_METHODS)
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

    @in_background()
    def _on_manage_classes(self) -> None:
        if not self._can_manage_class_assignments():
            self._notification_service.notify(
                "Chỉ quản trị viên hoặc quản lý được phân công lớp.",
                "warning",
            )
            return
        if self._current_teacher is None or self._current_teacher_id is None:
            return
        if self._current_teacher.deleted_at is not None:
            self._notification_service.notify(
                "Hãy khôi phục giáo viên trước khi phân công lớp.", "warning"
            )
            return

        dialog = yield opening(
            lambda: TeacherAssignmentDialog(
                assignment_service=self._assignment_service,
                teacher_id=self._current_teacher_id,
                collaboration_manager=self._collaboration_manager,
                notification_service=self._notification_service,
                teacher_is_active=(
                    self._current_teacher.status == Teacher.STATUS_ACTIVE
                ),
                parent=self,
            ),
            lambda: at_once(
                Read(self._assignment_service, "list_available_classes"),
                Read(self._assignment_service, "get_assigned_classes", self._current_teacher_id),
            ),
            title="Phân công lớp", size=(480, 420),
        )
        dialog.assignments_changed.connect(self._on_assignment_changed)
        dialog.exec()

    def _on_assignment_changed(self) -> None:
        if self._current_teacher_id:
            show_change(self, lambda: self.load_teacher(self._current_teacher_id))
            self.teacher_updated.emit()

    @in_background("Đang khôi phục…")
    def _on_restore(self) -> None:
        if self._current_teacher_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(
                "Bấm “Bắt đầu sửa” trước khi khôi phục.", "warning"
            )
            return
        reply = QMessageBox.question(
            self,
            "Khôi phục giáo viên",
            "Khôi phục giáo viên này?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            yield lambda: self._teacher_service.restore_teacher(self._current_teacher_id)
            show_change(self, lambda: self.load_teacher(self._current_teacher_id))
            self.teacher_updated.emit()
            self._notification_service.notify("Đã khôi phục giáo viên.", "success")
        except Exception as exc:
            logger.exception("Restore teacher failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", "Chưa khôi phục được giáo viên.")

    @in_background()
    def _on_edit(self) -> None:
        if self._current_teacher_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi sửa.", "warning")
            return
        dialog = yield opening(
            lambda: TeacherFormDialog(self._teacher_service, self._current_teacher_id, parent=self),
            lambda: at_once(Read(self._teacher_service, "get_teacher", self._current_teacher_id)),
            title="Sửa giáo viên", size=(450, 480),
        )
        if dialog.exec() == TeacherFormDialog.DialogCode.Accepted:
            show_change(self, lambda: self.load_teacher(self._current_teacher_id))
            self.teacher_updated.emit()

    def _on_data_changed(self) -> None:
        if self._current_teacher_id:
            show_change(self, lambda: self.load_teacher(self._current_teacher_id))
            self.teacher_updated.emit()

    def _restrict_actions(self) -> None:
        restrict(self.edit_btn, "TeacherService.update_teacher")
        restrict(self.restore_btn, "TeacherService.restore_teacher")
        restrict(self.manage_classes_btn, *_ASSIGNMENT_METHODS)

    def set_write_enabled(self, enabled: bool) -> None:
        if self._current_teacher is None:
            self.edit_btn.setEnabled(enabled)
            if hasattr(self, "manage_classes_btn"):
                self.manage_classes_btn.setEnabled(enabled and self._can_manage_class_assignments())
        else:
            archived = self._current_teacher.deleted_at is not None
            self.edit_btn.setEnabled(enabled and not archived)
            if hasattr(self, "manage_classes_btn"):
                # Keep lifecycle/write-state semantics explicit, then apply
                # the additional role authorization layer.
                self.manage_classes_btn.setEnabled(enabled and not archived)
                if self.manage_classes_btn.isEnabled():
                    self.manage_classes_btn.setEnabled(
                        self._can_manage_class_assignments()
                    )
            if hasattr(self, "restore_btn"):
                self.restore_btn.setEnabled(enabled and archived)
        self._restrict_actions()
        # Documents upload button is inside documents_widget, need to propagate
        if server_mode() and self._current_teacher is not None:
            # The server adds no file to an archived record.
            enabled = enabled and self._current_teacher.deleted_at is None
        if hasattr(self.documents_widget, 'set_write_enabled'):
            self.documents_widget.set_write_enabled(enabled)
