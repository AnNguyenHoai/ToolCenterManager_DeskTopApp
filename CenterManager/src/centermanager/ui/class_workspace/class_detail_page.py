# -*- coding: utf-8 -*-
"""
ClassDetailPage - full class profile.
Now with collaboration support.
"""
import logging
from functools import partial
from typing import Optional, List

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QFrame, QSizePolicy, QMessageBox, QTabWidget, QInputDialog, QDialog
)

from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.core.data_areas import DataArea
from centermanager.models.class_ import Class
from centermanager.models.teacher import Teacher
from centermanager.models.student import Student
from centermanager.services.class_service import ClassService, ClassNotFoundError
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.services.session_service import SessionService
from centermanager.services.attendance_service import AttendanceService
from centermanager.ui.design_system import SectionHeader, PrimaryButton, SecondaryButton
from centermanager.ui.design_system.foundation import ButtonVariant, EmptyState, Toolbar
from centermanager.ui.page_loading import Read, at_once, show_change
from centermanager.ui.shared import EntityHeader
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.class_workspace.class_assignment_dialog import ClassAssignmentDialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.class_workspace.class_schedule_widget import ClassScheduleWidget
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.timeline import TimelineWidget
from centermanager.ui.contract_renewal_dialog import ContractRenewalDialog, may_renew
from centermanager.ui.class_workspace.contract_alerts import alert_text
from centermanager.ui.enrollment_transfer_dialog import EnrollmentTransferDialog
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.notification import NotificationService
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared.record_list import RecordList
from centermanager.ui.shared.row_actions import RowAction
from centermanager.ui.edit_access import can, restrict, server_mode
from centermanager.ui.remote_errors import shown_by_main_window

logger = logging.getLogger(__name__)


class ClassDetailPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS, DataArea.STUDENTS,
        DataArea.TEACHERS,
    })

    back_clicked = Signal()
    class_updated = Signal()

    def __init__(
        self,
        class_service: ClassService,
        assignment_service: TeacherAssignmentService,
        timeline_service: ClassTimelineService,
        session_service: SessionService,
        attendance_service: AttendanceService,
        collaboration_manager: CollaborationManager,
        notification_service: NotificationService,
        parent: Optional[QWidget] = None,
        *,
        enrollment_transfer_service,
    ) -> None:
        super().__init__(parent)
        self._class_service = class_service
        self._transfer_service = enrollment_transfer_service
        self._assignment_service = assignment_service
        self._timeline_service = timeline_service
        self._session_service = session_service
        self._attendance_service = attendance_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._current_class_id: Optional[int] = None
        self._current_class: Optional[Class] = None
        self._write_enabled = False
        self._archived_read_only = False

        self._setup_ui()
        self._show_empty()

    def _setup_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        toolbar = Toolbar(self)
        self.back_btn = toolbar.add_action(
            "Back",
            self.back_clicked.emit,
            variant=ButtonVariant.GHOST,
            align="start",
        )
        main_layout.addWidget(toolbar)

        # Overview tab (no tabs, just scroll)
        self.overview_tab = self._create_overview_tab()
        main_layout.addWidget(self.overview_tab)

        self.not_loaded_state = EmptyState(icon=None, title="", description="", parent=self)
        self.not_loaded_state.setVisible(False)
        main_layout.addWidget(self.not_loaded_state)

    def _create_overview_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(SPACING['md'], SPACING['lg'], SPACING['md'], SPACING['lg'])
        container_layout.setSpacing(SPACING['xl'])

        self.entity_header = EntityHeader(
            icon="class",
            parent=container,
        )
        self.profile_widget = self.entity_header
        self.name_label = self.entity_header.title_label
        self.code_label = self.entity_header.identifier_label
        self.status_badge = self.entity_header
        self.course_label = self.entity_header.subtitle_label

        self.edit_btn = PrimaryButton("Edit")
        self.edit_btn.setFixedHeight(34)
        self.edit_btn.clicked.connect(self._on_edit)
        self.entity_header.add_action(self.edit_btn)
        container_layout.addWidget(self.entity_header)

        # Divider
        container_layout.addWidget(self._divider())

        # Stats
        self.stats_widget = self._create_stats()
        container_layout.addWidget(self.stats_widget)

        # Teacher Assignment
        self.teacher_section = self._create_section("Assigned Teachers")
        self.teacher_container = QWidget()
        self.teacher_layout = QVBoxLayout(self.teacher_container)
        self.teacher_layout.setSpacing(SPACING['sm'])
        self.teacher_layout.setContentsMargins(0, 0, 0, 0)
        self.teacher_list = RecordList()
        self.teacher_layout.addWidget(self.teacher_list)
        self.teacher_section.layout().addWidget(self.teacher_container)
        container_layout.addWidget(self.teacher_section)

        # Students
        self.student_section = self._create_section("Enrolled Students")
        self.student_container = QWidget()
        self.student_layout = QVBoxLayout(self.student_container)
        self.student_layout.setSpacing(SPACING['sm'])
        self.student_layout.setContentsMargins(0, 0, 0, 0)
        self.student_list = RecordList()
        self.student_layout.addWidget(self.student_list)
        self.student_section.layout().addWidget(self.student_container)
        container_layout.addWidget(self.student_section)

        # Schedule with Add button
        schedule_section = QWidget()
        schedule_layout = QVBoxLayout(schedule_section)
        schedule_layout.setContentsMargins(0, 0, 0, 0)
        schedule_layout.setSpacing(SPACING['xs'])

        schedule_header = QHBoxLayout()
        title_label = QLabel("Weekly Schedule")
        title_label.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {COLORS['text_primary']};")
        schedule_header.addWidget(title_label)
        schedule_header.addStretch()
        self.add_session_btn = PrimaryButton("Add Session")
        self.add_session_btn.setFixedHeight(30)
        self.add_session_btn.clicked.connect(self._on_add_session)
        schedule_header.addWidget(self.add_session_btn)
        schedule_layout.addLayout(schedule_header)
        schedule_layout.addWidget(self._divider())

        self.schedule_widget = ClassScheduleWidget(
            self._session_service,
            self._class_service,
            self._attendance_service,
            self._collaboration_manager,
        )
        self.schedule_widget.session_updated.connect(self._on_data_changed)
        schedule_layout.addWidget(self.schedule_widget)
        container_layout.addWidget(schedule_section)

        # Timeline
        self.timeline_widget = TimelineWidget()
        timeline_section = self._create_section("Timeline")
        timeline_section.layout().addWidget(self.timeline_widget)
        container_layout.addWidget(timeline_section)

        container_layout.addStretch()
        scroll.setWidget(container)
        layout.addWidget(scroll)

        return tab

    def _divider(self) -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFrameShadow(QFrame.Shadow.Sunken)
        line.setStyleSheet(f"background-color: {COLORS['border_default']}; height: 1px;")
        return line

    def _create_section(self, title: str) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING['xs'])
        title_label = QLabel(title)
        title_label.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {COLORS['text_primary']};")
        layout.addWidget(title_label)
        layout.addWidget(self._divider())
        return section

    def _create_stats(self) -> QWidget:
        widget = QWidget()
        layout = QHBoxLayout(widget)
        layout.setSpacing(SPACING['xl'])
        self.students_label = QLabel("0 students")
        self.students_label.setStyleSheet(f"font-size: 14px; color: {COLORS['text_secondary']};")
        self.capacity_label = QLabel("Capacity: Unlimited")
        self.capacity_label.setStyleSheet(f"font-size: 14px; color: {COLORS['text_secondary']};")
        layout.addWidget(self.students_label)
        layout.addWidget(self.capacity_label)
        self.contract_label = QLabel()
        self.contract_label.setStyleSheet(
            f"font-size: 14px; color: {COLORS['text_primary']}; "
            f"background: {COLORS['warning_bg']}; padding: 2px 8px; border-radius: 4px;"
        )
        self.contract_label.setVisible(False)
        layout.addWidget(self.contract_label)
        layout.addStretch()
        return widget

    def _show_empty(self) -> None:
        self.overview_tab.setVisible(False)

    def _show_not_loaded(self, title: str, text: str) -> None:
        self._show_empty()
        self.not_loaded_state.title_label.setText(title)
        self.not_loaded_state.message_label.setText(text)
        self.not_loaded_state.message_label.setVisible(True)
        self.not_loaded_state.setVisible(True)

    def _show_detail(self) -> None:
        self.not_loaded_state.setVisible(False)
        self.overview_tab.setVisible(True)

    def reads_for(self, class_id: int):
        """What ``load_class`` reads; an archived class is only known as such afterwards."""
        found, *_others = yield [
            Read(self._class_service, "get_class_with_details", class_id),
            Read(self._class_service, "get_contract_alerts", [class_id]),
            Read(self._class_service, "get_enrolled_students", class_id),
            Read(self._session_service, "get_sessions_for_class", class_id),
            Read(self._attendance_service, "get_missing_attendance_counts", class_id),
            Read(self._timeline_service, "get_class_timeline", class_id),
        ]
        if found is None:
            yield [
                Read(self._class_service, "get_archived_class_with_details", class_id),
                Read(self._class_service, "get_historical_enrolled_students", class_id),
            ]

    def load_class(self, class_id: int) -> None:
        try:
            try:
                class_obj = self._class_service.get_class_with_details(class_id)
            except ClassNotFoundError:
                class_obj = self._class_service.get_archived_class_with_details(class_id)
            self._archived_read_only = class_obj.deleted_at is not None
            self._current_class_id = class_obj.id
            self._current_class = class_obj
            self._populate(class_obj)
            self.set_write_enabled(self._write_enabled)
            self._show_detail()
        except ClassNotFoundError:
            logger.warning("Class %s not found", class_id)
            self._show_not_loaded(
                "Lớp này không còn trong dữ liệu", "Có thể người khác vừa xóa. Bấm Back để quay lại."
            )
        except Exception as e:
            logger.exception(f"Error loading class {class_id}")
            self._show_not_loaded("Chưa tải được lớp", "Bấm Back để quay lại rồi mở lại.")

    def _populate(self, class_obj: Class) -> None:
        self.entity_header.set_identity(
            title=class_obj.name,
            identifier=class_obj.name,
            status="ARCHIVED · READ ONLY" if self._archived_read_only else (class_obj.status or ""),
            subtitle=f"Course: {class_obj.course or '-'}",
        )
        self.students_label.setText(
            "Historical enrollment roster" if self._archived_read_only
            else f"{class_obj.student_count} students"
        )
        self.capacity_label.setText(f"Capacity: {class_obj.capacity if class_obj.capacity else 'Unlimited'}")

        self._update_contract_alert(class_obj.id)

        # Teachers
        self._update_teachers(class_obj.teachers)

        # Students
        self._update_students()

        # Schedule
        self.schedule_widget.set_class(class_obj.id)

        # Timeline
        events = self._timeline_service.get_class_timeline(class_obj.id)
        self.timeline_widget.set_events(events)

    def _update_contract_alert(self, class_id: int) -> None:
        alerts = (
            {} if self._archived_read_only else self._class_service.get_contract_alerts([class_id])
        )
        text = alert_text(alerts.get(class_id))
        self.contract_label.setText(text)
        self.contract_label.setVisible(bool(text))

    def _can_manage_teacher_assignments(self) -> bool:
        if server_mode():
            return can("ClassService.assign_teacher")
        from centermanager.core.current_user import get_current_user
        from centermanager.models.role import RoleDefinitions
        user = get_current_user()
        role_name = getattr(getattr(user, "role", None), "name", None) if user else None
        return role_name in {RoleDefinitions.ADMIN, RoleDefinitions.MANAGER}

    def _apply_dynamic_write_state(self) -> None:
        can_mutate = self._write_enabled and not self._archived_read_only
        teacher_enabled = can_mutate and self._can_manage_teacher_assignments()
        for button in self.teacher_container.findChildren(QPushButton):
            button.setEnabled(teacher_enabled)
            restrict(button, "ClassService.assign_teacher", "ClassService.remove_teacher")
        for button in self.student_container.findChildren(QPushButton):
            button.setEnabled(can_mutate)
            restrict(button, *button.property("rpcMethods"), needs=button.property("needs") or "")

    def _update_teachers(self, teachers: List[Teacher]) -> None:
        self._clear_rows(self.teacher_list, self.teacher_layout)

        if not teachers:
            btn = QPushButton("Assign Teacher")
            btn.setStyleSheet(f"color: {COLORS['action_primary']}; background: transparent; border: none; font-size: 14px;")
            btn.clicked.connect(self._on_assign_teacher)
            self.teacher_layout.addWidget(btn)
            self._apply_dynamic_write_state()
            return

        for teacher in teachers:
            w = QWidget()
            layout = QHBoxLayout(w)
            layout.setContentsMargins(0, 2, 0, 2)
            label = QLabel(f"{teacher.full_name} ({teacher.teacher_code})")
            label.setStyleSheet(f"font-size: 14px; color: {COLORS['text_primary']};")
            layout.addWidget(label)
            layout.addStretch()
            remove_btn = QPushButton("Remove")
            remove_btn.setStyleSheet("color: #d32f2f; background: transparent; border: none;")
            remove_btn.clicked.connect(lambda checked, tid=teacher.id: self._on_remove_teacher(tid))
            layout.addWidget(remove_btn)
            self.teacher_list.add_row(w, teacher.id, partial(self._teacher_actions, teacher.id))
        self.teacher_list.show_all_rows()

        add_btn = QPushButton("Assign Another Teacher")
        add_btn.setStyleSheet(f"color: {COLORS['action_primary']}; background: transparent; border: none; font-size: 14px;")
        add_btn.clicked.connect(self._on_assign_teacher)
        self.teacher_layout.addWidget(add_btn)
        self._apply_dynamic_write_state()

    def _update_students(self) -> None:
        self._clear_rows(self.student_list, self.student_layout)
        if self._current_class_id is None:
            return

        try:
            students = (self._class_service.get_historical_enrolled_students(self._current_class_id)
                        if self._archived_read_only
                        else self._class_service.get_enrolled_students(self._current_class_id))
        except Exception as e:
            logger.exception("Error loading students")
            students = []

        if not students:
            btn = QPushButton("Enroll Student")
            btn.setStyleSheet(f"color: {COLORS['action_primary']}; background: transparent; border: none; font-size: 14px;")
            btn.clicked.connect(self._on_enroll_student)
            btn.setProperty("rpcMethods", ["ClassService.enroll_student"])
            self.student_layout.addWidget(btn)
            self._apply_dynamic_write_state()
            return

        for student in students:
            w = QWidget()
            layout = QHBoxLayout(w)
            layout.setContentsMargins(0, 2, 0, 2)
            label = QLabel(f"{student.full_name} ({student.student_code})")
            label.setStyleSheet(f"font-size: 14px; color: {COLORS['text_primary']};")
            layout.addWidget(label)
            layout.addStretch()
            transfer_btn = QPushButton("Transfer")
            transfer_btn.setStyleSheet(
                f"color: {COLORS['action_primary']}; background: transparent; border: none;"
            )
            transfer_btn.setToolTip("Transfer this student to another active class.")
            transfer_btn.clicked.connect(
                lambda checked, sid=student.id: self._on_transfer_student(sid)
            )
            transfer_btn.setProperty("rpcMethods", [
                "EnrollmentTransferService.preview", "EnrollmentTransferService.transfer",
            ])
            transfer_btn.setProperty("needs", Capability.ENROLLMENT_MANAGE.value)
            layout.addWidget(transfer_btn)
            withdraw_btn = QPushButton("Withdraw")
            withdraw_btn.setStyleSheet("color: #d32f2f; background: transparent; border: none;")
            withdraw_btn.setToolTip(
                "Withdraw from this class while preserving attendance, tuition, "
                "payment, and Enrollment history."
            )
            withdraw_btn.clicked.connect(
                lambda checked, sid=student.id: self._on_withdraw_student(sid)
            )
            withdraw_btn.setProperty("rpcMethods", ["ClassService.withdraw_student"])
            layout.addWidget(withdraw_btn)
            self.student_list.add_row(w, student.id, partial(self._student_actions, student.id))
        self.student_list.show_all_rows()

        add_btn = QPushButton("+ Enroll Another Student")
        add_btn.setStyleSheet(f"color: {COLORS['action_primary']}; background: transparent; border: none; font-size: 14px;")
        add_btn.clicked.connect(self._on_enroll_student)
        add_btn.setProperty("rpcMethods", ["ClassService.enroll_student"])
        self.student_layout.addWidget(add_btn)
        if may_renew():
            renew_btn = QPushButton("Gia hạn hợp đồng")
            renew_btn.setStyleSheet(add_btn.styleSheet())
            renew_btn.clicked.connect(self._on_renew_contracts)
            renew_btn.setProperty("rpcMethods", [
                "ClassService.preview_renewals", "ClassService.renew_student",
            ])
            self.student_layout.addWidget(renew_btn)
        self._apply_dynamic_write_state()

    def _teacher_actions(self, teacher_id: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        return records.teacher_action(teacher_id, main=True) if records is not None else []

    def _student_actions(self, student_id: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None:
            return []
        return [
            *records.student_action(student_id, main=True),
            *records.student_finance_action(student_id),
        ]

    @staticmethod
    def _clear_rows(rows: RecordList, layout) -> None:
        """Empty the list and take away the button below it."""
        rows.clear()
        rows.show_all_rows()
        while layout.count() > 1:
            child = layout.takeAt(1)
            if child.widget():
                child.widget().deleteLater()

    @in_background()
    def _on_edit(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to edit.", "warning")
            return
        dialog = yield opening(
            lambda: ClassFormDialog(self._class_service, self._current_class_id, parent=self),
            lambda: at_once(Read(self._class_service, "get_class", self._current_class_id)),
            title="Edit Class", size=(560, 620),
        )
        if dialog.exec() == ClassFormDialog.DialogCode.Accepted:
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()

    @in_background()
    def _on_assign_teacher(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to assign a teacher.", "warning")
            return
        dialog = yield opening(
            lambda: ClassAssignmentDialog(
                self._class_service,
                self._current_class_id,
                self._collaboration_manager,
                self._notification_service,
                parent=self
            ),
            lambda: ClassAssignmentDialog.reads(self._class_service, self._current_class_id),
            title="Assign Teachers", size=(450, 400),
        )
        dialog.assignment_changed.connect(self._on_assignment_changed)
        if dialog.exec() == ClassAssignmentDialog.DialogCode.Accepted:
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()

    @in_background("Đang gỡ…", done="Đã gỡ")
    def _on_remove_teacher(self, teacher_id: int) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to remove a teacher.", "warning")
            return
        reply = QMessageBox.question(
            self, "Confirm Remove",
            "Remove this teacher from the class?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._class_service.remove_teacher(self._current_class_id, teacher_id)
                show_change(self, lambda: self.load_class(self._current_class_id))
                self.class_updated.emit()
            except Exception as e:
                if not shown_by_main_window(e):
                    QMessageBox.critical(self, "Error", str(e))

    @in_background()
    def _on_renew_contracts(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to renew contracts.", "warning")
            return
        dialog = yield opening(
            lambda: ContractRenewalDialog(self._class_service, self._current_class_id, self),
            lambda: ContractRenewalDialog.reads(self._class_service, self._current_class_id),
            title="Gia hạn hợp đồng", size=(1040, 480),
        )
        renewed = []
        dialog.renewed.connect(lambda: renewed.append(True))
        dialog.exec()
        if renewed:
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()

    @in_background()
    def _on_enroll_student(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to enroll a student.", "warning")
            return
        dialog = yield opening(
            lambda: ClassEnrollmentDialog(
                self._class_service,
                self._current_class_id,
                self._collaboration_manager,
                self._notification_service,
                parent=self
            ),
            lambda: ClassEnrollmentDialog.reads(self._class_service, self._current_class_id),
            title="Manage Students", size=(450, 400),
        )
        dialog.enrollment_changed.connect(self._on_enrollment_changed)
        if dialog.exec() == ClassEnrollmentDialog.DialogCode.Accepted:
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()

    @in_background()
    def _on_transfer_student(self, student_id: int) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(
                "You must be in WRITE mode to transfer a student.",
                "warning",
            )
            return

        try:
            enrollment = yield lambda: self._class_service.get_active_enrollment(
                self._current_class_id,
                student_id,
            )
            if enrollment is None:
                QMessageBox.warning(
                    self,
                    "Transfer unavailable",
                    "Active enrollment not found for this student.",
                )
                return
            if any(
                getattr(freeze, "is_open", False)
                for freeze in (getattr(enrollment, "freezes", None) or [])
            ):
                QMessageBox.warning(
                    self,
                    "Transfer unavailable",
                    "Resume the open tuition freeze before transferring.",
                )
                return

            dialog = yield opening(
                lambda: EnrollmentTransferDialog(
                    self._transfer_service,
                    self._class_service,
                    enrollment,
                    parent=self,
                ),
                lambda: EnrollmentTransferDialog.reads(self._class_service, enrollment),
                title="Transfer student", size=(520, 480),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return

            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()
            self._notification_service.notify(
                "Student transferred to target class.",
                "success",
            )
        except Exception as exc:
            logger.exception("Failed to transfer student %s: %s", student_id, exc)
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Transfer failed", str(exc))

    @in_background("Đang rút…", done="Đã rút khỏi lớp")
    def _on_withdraw_student(self, student_id: int) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(
                "You must be in WRITE mode to withdraw a student.",
                "warning",
            )
            return

        reply = QMessageBox.question(
            self,
            "Withdraw from class",
            "This records a real withdrawal and keeps attendance, tuition, "
            "payment, and Enrollment history.\n\n"
            "Withdraw this student from the class?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        reason, accepted = QInputDialog.getText(
            self,
            "Withdrawal reason",
            "Reason for withdrawal:",
        )
        if not accepted:
            return
        reason = reason.strip()
        if not reason:
            QMessageBox.warning(
                self,
                "Withdrawal reason",
                "A withdrawal reason is required.",
            )
            return

        try:
            yield lambda: self._class_service.withdraw_student(
                self._current_class_id,
                student_id,
                reason=reason,
            )
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()
        except Exception as e:
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Withdrawal Error", str(e))

    def _on_add_session(self) -> None:
        if self._current_class_id is None:
            QMessageBox.warning(self, "Error", "No class selected.")
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("You must be in WRITE mode to add a session.", "warning")
            return
        try:
            dialog = SessionDetailDialog(
                self._session_service, self._class_service, self._attendance_service,
                class_id=self._current_class_id,
                write_guard=self._collaboration_manager.ensure_write, parent=self,
            )
            if dialog.exec() == SessionDetailDialog.DialogCode.Accepted:
                show_change(self, self._refresh_sessions)
                self.class_updated.emit()
        except Exception as e:
            logger.exception("Error adding session")
            if not shown_by_main_window(e):
                QMessageBox.critical(self, "Error", f"Could not add session: {str(e)}")

    def _refresh_sessions(self) -> None:
        self.schedule_widget.refresh()
        if self._current_class_id:
            events = self._timeline_service.get_class_timeline(self._current_class_id)
            self.timeline_widget.set_events(events)

    def _on_assignment_changed(self, class_id: int) -> None:
        if self._current_class_id == class_id:
            show_change(self, lambda: self.load_class(class_id))
        self.class_updated.emit()

    def _on_enrollment_changed(self, class_id: int) -> None:
        if self._current_class_id == class_id:
            show_change(self, lambda: self.load_class(class_id))
        self.class_updated.emit()

    def _on_data_changed(self) -> None:
        if self._current_class_id:
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = enabled
        allowed = enabled and not self._archived_read_only
        self.edit_btn.setEnabled(allowed)
        restrict(self.edit_btn, "ClassService.update_class")
        self.add_session_btn.setEnabled(allowed)
        restrict(self.add_session_btn, "SessionService.create_session")
        self._apply_dynamic_write_state()
        self.schedule_widget.set_write_enabled(allowed)