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
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton,
    QScrollArea, QFrame, QMessageBox, QInputDialog, QDialog
)

from centermanager.ui.find_widgets import widgets_in
from centermanager.core.capabilities import Capability
from centermanager.core.data_areas import DataArea
from centermanager.models.class_ import Class
from centermanager.models.teacher import Teacher
from centermanager.services.class_service import ClassService, ClassNotFoundError
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.teacher_assignment_service import TeacherAssignmentService
from centermanager.services.session_service import SessionService
from centermanager.services.attendance_service import AttendanceService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.form_detail import DetailSection
from centermanager.ui.design_system.foundation import Button, ButtonVariant, EmptyState, Tabs
from centermanager.ui.design_system.page import FactLine, NoticeStrip, PageHead
from centermanager.ui.page_loading import Read, at_once, show_change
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
from centermanager.ui.words import dates_text, state_text, state_tone

logger = logging.getLogger(__name__)


class ClassDetailPage(QWidget):
    SHOWN_AREAS = frozenset({
        DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS, DataArea.STUDENTS,
        DataArea.TEACHERS,
    })

    HAS_OWN_HEAD = True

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
        main_layout.setContentsMargins(0, SPACING["xs"], 0, 0)
        main_layout.setSpacing(SPACING["md"])

        self.head = PageHead("Lớp học", back="Quay lại", parent=self)
        self.back_btn = self.head.back_button
        self.head.back_clicked.connect(self.back_clicked)
        self.name_label = self.head.title_label
        self.status_badge = self.head.status_badge
        self.edit_btn = self.head.add(Button("Sửa lớp", variant=ButtonVariant.SECONDARY))
        self.edit_btn.clicked.connect(self._on_edit)
        self.add_session_btn = self.head.add(Button("Thêm buổi học"))
        self.add_session_btn.clicked.connect(self._on_add_session)
        self.head.more.add(
            "Tải lại", lambda: show_change(self, lambda: self.load_class(self._current_class_id))
        )
        main_layout.addWidget(self.head)

        self.overview_tab = self._create_overview_tab()
        main_layout.addWidget(self.overview_tab, 1)

        self.not_loaded_state = EmptyState(icon=None, title="", description="", parent=self)
        self.not_loaded_state.setVisible(False)
        main_layout.addWidget(self.not_loaded_state, 1)

    def _create_overview_tab(self) -> QWidget:
        """The facts of the class, what needs attention, and the three tabs."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["md"])

        self.stats_widget = self._create_stats()
        layout.addWidget(self.stats_widget)

        self.contract_strip = NoticeStrip(parent=content)
        self.contract_label = self.contract_strip.label
        self.contract_strip.action_clicked.connect(self._on_renew_contracts)
        self.contract_strip.hide()
        layout.addWidget(self.contract_strip)

        self.schedule_widget = ClassScheduleWidget(
            self._session_service,
            self._class_service,
            self._attendance_service,
            self._collaboration_manager,
        )
        self.schedule_widget.session_updated.connect(self._on_data_changed)

        self.student_container = QWidget()
        self.student_layout = QVBoxLayout(self.student_container)
        self.student_layout.setContentsMargins(0, 0, 0, 0)
        self.student_layout.setSpacing(SPACING["sm"])
        self.student_list = RecordList()
        self.student_layout.addWidget(self.student_list)

        self.tabs = Tabs(content)
        self.tabs.addTab(self._tab(self.schedule_widget), "Buổi học")
        self.tabs.addTab(self._scrolling_tab(self.student_container), "Học sinh")
        self.tabs.addTab(self._scrolling_tab(self._create_info()), "Thông tin lớp")
        layout.addWidget(self.tabs, 1)
        return content

    def _create_info(self) -> QWidget:
        info = QWidget()
        layout = QVBoxLayout(info)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["xl"])

        contract = DetailSection("Khóa học", parent=info)
        self.course_row = contract.add_row("Khóa học")
        self.capacity_row = contract.add_row("Sĩ số tối đa")
        self.dates_row = contract.add_row("Thời gian")
        self.course_label = self.course_row.value_label
        self.capacity_label = self.capacity_row.value_label
        layout.addWidget(contract)

        self.teacher_container = QWidget()
        self.teacher_layout = QVBoxLayout(self.teacher_container)
        self.teacher_layout.setContentsMargins(0, 0, 0, 0)
        self.teacher_layout.setSpacing(SPACING["sm"])
        self.teacher_list = RecordList()
        self.teacher_layout.addWidget(self.teacher_list)
        layout.addWidget(self._section("Giáo viên", self.teacher_container))

        self.timeline_widget = TimelineWidget()
        layout.addWidget(self._section("Lịch sử", self.timeline_widget))
        layout.addStretch()
        return info

    @staticmethod
    def _tab(content: QWidget) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, SPACING["md"], 0, 0)
        layout.addWidget(content)
        return page

    def _scrolling_tab(self, content: QWidget) -> QWidget:
        inside = QWidget()
        layout = QVBoxLayout(inside)
        layout.setContentsMargins(0, 0, SPACING["sm"], 0)
        layout.addWidget(content)
        layout.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(inside)
        return self._tab(scroll)

    @staticmethod
    def _section(title: str, content: QWidget) -> QWidget:
        section = QWidget()
        layout = QVBoxLayout(section)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(SPACING["sm"])
        layout.addWidget(set_role(QLabel(title), "sectionTitle"))
        layout.addWidget(content)
        return section

    def _create_stats(self) -> QWidget:
        facts = FactLine(self)
        self.teachers_label = facts.add("Giáo viên", share=1)
        self.schedule_label = facts.add("Lịch", share=1)
        self.students_label = facts.add("Sĩ số")
        self.taught_label = facts.add("Đã dạy")
        self.taught_bar = facts.add_widget(set_role(QProgressBar(), "thin"))
        self.taught_bar.setTextVisible(False)
        self.taught_bar.setFixedWidth(96)
        return facts

    def _show_empty(self) -> None:
        self.overview_tab.setVisible(False)
        self.edit_btn.setVisible(False)
        self.add_session_btn.setVisible(False)

    def _show_not_loaded(self, title: str, text: str) -> None:
        self._show_empty()
        self.not_loaded_state.title_label.setText(title)
        self.not_loaded_state.message_label.setText(text)
        self.not_loaded_state.message_label.setVisible(True)
        self.not_loaded_state.setVisible(True)

    def _show_detail(self) -> None:
        self.not_loaded_state.setVisible(False)
        self.overview_tab.setVisible(True)
        self.edit_btn.setVisible(True)
        self.add_session_btn.setVisible(True)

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
            if class_obj.id != self._current_class_id:
                self.tabs.setCurrentIndex(0)
            self._archived_read_only = class_obj.deleted_at is not None
            self._current_class_id = class_obj.id
            self._current_class = class_obj
            self._populate(class_obj)
            self.set_write_enabled(self._write_enabled)
            self._show_detail()
        except ClassNotFoundError:
            logger.warning("Class %s not found", class_id)
            self._show_not_loaded(
                "Lớp này không còn trong dữ liệu", "Có thể người khác vừa xóa. Bấm nút quay lại ở đầu trang."
            )
        except Exception as e:
            logger.exception(f"Error loading class {class_id}")
            self._show_not_loaded("Chưa tải được lớp", "Quay lại rồi mở lại lớp.")

    def _populate(self, class_obj: Class) -> None:
        archived = self._archived_read_only
        self.head.set_title(class_obj.name)
        state = "ARCHIVED" if archived else class_obj.status
        self.head.set_status(
            "Đã lưu trữ · chỉ xem" if archived else state_text(state), state_tone(state)
        )
        capacity = class_obj.capacity
        self.students_label.setText(
            "Học sinh cũ của lớp" if archived
            else f"{class_obj.student_count} / {capacity} em" if capacity
            else f"{class_obj.student_count} em"
        )
        self.teachers_label.setText(
            ", ".join(teacher.full_name for teacher in class_obj.teachers) or "Chưa phân công"
        )
        self.course_label.setText(class_obj.course or "—")
        self.capacity_label.setText(f"{capacity} em" if capacity else "Không giới hạn")
        self.dates_row.set_value(dates_text(class_obj.start_date, class_obj.end_date))

        self._update_contract_alert(class_obj.id)

        # Teachers
        self._update_teachers(class_obj.teachers)

        # Students
        self._update_students()

        # Schedule
        self.schedule_widget.set_class(class_obj.id)
        self._show_progress()

        # Timeline
        events = self._timeline_service.get_class_timeline(class_obj.id)
        self.timeline_widget.set_events(events)

    def _show_progress(self) -> None:
        """Said by the list of the lessons, which has just been read."""
        self.schedule_label.setText(self.schedule_widget.schedule_text())
        taught = self.schedule_widget.taught_count()
        planned = self._current_class.planned_sessions if self._current_class else None
        self.taught_label.setText(f"{taught} / {planned} buổi" if planned else f"{taught} buổi")
        self.taught_bar.setVisible(bool(planned))
        if planned:
            self.taught_bar.setRange(0, planned)
            self.taught_bar.setValue(min(taught, planned))

    def _update_contract_alert(self, class_id: int) -> None:
        alerts = (
            {} if self._archived_read_only else self._class_service.get_contract_alerts([class_id])
        )
        self.contract_strip.say(
            alert_text(alerts.get(class_id)), "Gia hạn hợp đồng" if may_renew() else ""
        )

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
        for button in widgets_in(self.teacher_container, QPushButton):
            button.setEnabled(teacher_enabled)
            restrict(button, "ClassService.assign_teacher", "ClassService.remove_teacher")
        for button in widgets_in(self.student_container, QPushButton):
            button.setEnabled(can_mutate)
            restrict(button, *button.property("rpcMethods"), needs=button.property("needs") or "")
        self.contract_strip.action_button.setEnabled(can_mutate)

    def _row(self, name: str, code: str, *buttons: QPushButton) -> QWidget:
        row = QWidget()
        row.setObjectName("ClassPersonRow")
        row.setStyleSheet(
            f"QWidget#ClassPersonRow {{ border-bottom: 1px solid {COLORS['border_subtle']}; }}"
        )
        layout = QHBoxLayout(row)
        layout.setContentsMargins(SPACING["md"], SPACING["xs"], SPACING["sm"], SPACING["xs"])
        layout.setSpacing(SPACING["md"])
        name_label = set_role(QLabel(name), "strong")
        name_label.setTextFormat(Qt.TextFormat.PlainText)
        name_label.setMinimumWidth(240)
        layout.addWidget(name_label)
        layout.addWidget(set_role(QLabel(code), "quiet"))
        layout.addStretch()
        for button in buttons:
            button.setAccessibleName(f"{button.text()}: {name}")
            layout.addWidget(button)
        return row

    @staticmethod
    def _buttons_below(layout, *buttons: QPushButton) -> None:
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        for button in buttons:
            row.addWidget(button)
        row.addStretch()
        layout.addWidget(line)

    def _update_teachers(self, teachers: List[Teacher]) -> None:
        self._clear_rows(self.teacher_list, self.teacher_layout)
        for teacher in teachers:
            remove_btn = set_role(QPushButton("Gỡ"), "link")
            remove_btn.clicked.connect(lambda checked, tid=teacher.id: self._on_remove_teacher(tid))
            self.teacher_list.add_row(
                self._row(teacher.full_name, teacher.teacher_code, remove_btn),
                teacher.id, partial(self._teacher_actions, teacher.id),
            )
        self.teacher_list.show_all_rows()

        add_btn = QPushButton("Phân công giáo viên")
        add_btn.clicked.connect(self._on_assign_teacher)
        self._buttons_below(self.teacher_layout, add_btn)
        self._apply_dynamic_write_state()

    def _update_students(self) -> None:
        self._clear_rows(self.student_list, self.student_layout)
        if self._current_class_id is None:
            return

        try:
            students = (self._class_service.get_historical_enrolled_students(self._current_class_id)
                        if self._archived_read_only
                        else self._class_service.get_enrolled_students(self._current_class_id))
        except Exception:
            logger.exception("Error loading students")
            students = []

        self.tabs.setTabText(1, f"Học sinh ({len(students)})")
        for student in students:
            transfer_btn = set_role(QPushButton("Chuyển lớp"), "link")
            transfer_btn.setToolTip("Chuyển học sinh sang lớp đang mở khác.")
            transfer_btn.clicked.connect(
                lambda checked, sid=student.id: self._on_transfer_student(sid)
            )
            transfer_btn.setProperty("rpcMethods", [
                "EnrollmentTransferService.preview", "EnrollmentTransferService.transfer",
            ])
            transfer_btn.setProperty("needs", Capability.ENROLLMENT_MANAGE.value)
            withdraw_btn = set_role(QPushButton("Cho nghỉ"), "link")
            withdraw_btn.setToolTip(
                "Cho học sinh nghỉ lớp này. Điểm danh, học phí, khoản đã đóng "
                "và lịch sử ghi danh vẫn được giữ."
            )
            withdraw_btn.clicked.connect(
                lambda checked, sid=student.id: self._on_withdraw_student(sid)
            )
            withdraw_btn.setProperty("rpcMethods", ["ClassService.withdraw_student"])
            self.student_list.add_row(
                self._row(student.full_name, student.student_code, transfer_btn, withdraw_btn),
                student.id, partial(self._student_actions, student.id),
            )
        self.student_list.show_all_rows()

        add_btn = QPushButton("Ghi danh học sinh")
        add_btn.clicked.connect(self._on_enroll_student)
        add_btn.setProperty("rpcMethods", ["ClassService.enroll_student"])
        buttons = [add_btn]
        if students and may_renew():
            renew_btn = QPushButton("Gia hạn hợp đồng")
            renew_btn.clicked.connect(self._on_renew_contracts)
            renew_btn.setProperty("rpcMethods", [
                "ClassService.preview_renewals", "ClassService.renew_student",
            ])
            buttons.append(renew_btn)
        self._buttons_below(self.student_layout, *buttons)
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
                child.widget().hide()  # It is only deleted by the next round of events.
                child.widget().deleteLater()

    @in_background()
    def _on_edit(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi sửa lớp.", "warning")
            return
        dialog = yield opening(
            lambda: ClassFormDialog(self._class_service, self._current_class_id, parent=self),
            lambda: at_once(Read(self._class_service, "get_class", self._current_class_id)),
            title="Sửa lớp", size=(560, 620),
        )
        if dialog.exec() == ClassFormDialog.DialogCode.Accepted:
            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()

    @in_background()
    def _on_assign_teacher(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi phân công giáo viên.", "warning")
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
            title="Phân công giáo viên", size=(450, 400),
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
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi gỡ giáo viên.", "warning")
            return
        reply = QMessageBox.question(
            self, "Gỡ giáo viên",
            "Gỡ giáo viên này khỏi lớp?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._class_service.remove_teacher(self._current_class_id, teacher_id)
                show_change(self, lambda: self.load_class(self._current_class_id))
                self.class_updated.emit()
            except Exception as e:
                if not shown_by_main_window(e):
                    QMessageBox.critical(self, "Chưa gỡ được", str(e))

    @in_background()
    def _on_renew_contracts(self) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi gia hạn hợp đồng.", "warning")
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
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi ghi danh.", "warning")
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
            title="Ghi danh học sinh", size=(450, 400),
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
                "Bấm “Bắt đầu sửa” trước khi chuyển lớp.",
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
                    "Chưa chuyển được",
                    "Học sinh này không còn ghi danh đang học trong lớp.",
                )
                return
            if any(
                getattr(freeze, "is_open", False)
                for freeze in (getattr(enrollment, "freezes", None) or [])
            ):
                QMessageBox.warning(
                    self,
                    "Chưa chuyển được",
                    "Học sinh đang tạm dừng học phí. Hãy cho tính lại học phí trước khi chuyển lớp.",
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
                title="Chuyển lớp", size=(520, 480),
            )
            if dialog.exec() != QDialog.DialogCode.Accepted:
                return

            show_change(self, lambda: self.load_class(self._current_class_id))
            self.class_updated.emit()
            self._notification_service.notify(
                "Đã chuyển học sinh sang lớp mới.",
                "success",
            )
        except Exception as exc:
            logger.exception("Failed to transfer student %s: %s", student_id, exc)
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Chưa chuyển được", str(exc))

    @in_background("Đang rút…", done="Đã rút khỏi lớp")
    def _on_withdraw_student(self, student_id: int) -> None:
        if self._current_class_id is None:
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify(
                "Bấm “Bắt đầu sửa” trước khi cho nghỉ.",
                "warning",
            )
            return

        reply = QMessageBox.question(
            self,
            "Cho nghỉ học",
            "Ghi nhận học sinh nghỉ thật sự. Điểm danh, học phí, khoản đã đóng "
            "và lịch sử ghi danh vẫn được giữ.\n\n"
            "Cho học sinh này nghỉ lớp?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        reason, accepted = QInputDialog.getText(
            self,
            "Lý do nghỉ",
            "Lý do nghỉ:",
        )
        if not accepted:
            return
        reason = reason.strip()
        if not reason:
            QMessageBox.warning(
                self,
                "Lý do nghỉ",
                "Cần nhập lý do nghỉ.",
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
                QMessageBox.critical(self, "Chưa cho nghỉ được", str(e))

    def _on_add_session(self) -> None:
        if self._current_class_id is None:
            QMessageBox.warning(self, "Chưa chọn lớp", "Hãy mở một lớp trước.")
            return
        if not self._collaboration_manager.ensure_write():
            self._notification_service.notify("Bấm “Bắt đầu sửa” trước khi thêm buổi học.", "warning")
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
                QMessageBox.critical(self, "Chưa thêm được", f"Chưa thêm được buổi học: {e}")

    def _refresh_sessions(self) -> None:
        self.schedule_widget.refresh()
        self._show_progress()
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