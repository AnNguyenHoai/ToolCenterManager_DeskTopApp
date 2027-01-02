# -*- coding: utf-8 -*-
"""Student detail workspace migrated to Design System V2.

The page remains a composition root for Student services and child domain widgets;
UI-PROD-08 changes presentation/state/feedback contracts, not business ownership.
"""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QVBoxLayout, QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.models.student import Student
from centermanager.platform.business import WriteGuard
from centermanager.platform.collaboration import CollaborationManager
from centermanager.platform.context import PlatformContext
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.services.enrollment_service import EnrollmentService
from centermanager.services.exceptions import StudentNotFoundError
from centermanager.services.income_service import IncomeService
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionService
from centermanager.services.report_service import ReportService
from centermanager.services.session_service import SessionService
from centermanager.services.student_document_service import StudentDocumentService
from centermanager.services.student_note_service import StudentNoteService
from centermanager.services.student_overview_service import StudentOverviewService
from centermanager.services.student_service import StudentService
from centermanager.services.student_summary_service import StudentSummaryService
from centermanager.services.timeline_service import TimelineService
from centermanager.ui.assessment import AssessmentSection
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.feedback import ConfirmationDialog, FeedbackController
from centermanager.ui.design_system.form_detail import EditStateBanner
from centermanager.ui.design_system.foundation import Button, ButtonVariant, EmptyState, ErrorState, Tabs
from centermanager.ui.design_system.page import PageHead
from centermanager.ui.design_system.tokens import COLORS, RADIUS, SPACING
from centermanager.ui.page_loading import Read, at_once, is_loading, load_page, show_change, together
from centermanager.ui.parents import ParentCard, ParentDialog
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.student_workspace.documents_widget import DocumentsWidget
from centermanager.ui.student_workspace.enrollment_widget import EnrollmentWidget
from centermanager.ui.student_workspace.notes_widget import NotesWidget
from centermanager.ui.student_workspace.profile_widget import ProfileWidget
from centermanager.ui.student_workspace.report_list_widget import STUDENT_REPORT_METHOD, ReportListWidget
from centermanager.ui.student_workspace.student_attendance_widget import StudentAttendanceWidget
from centermanager.ui.student_workspace.student_financial_widget import StudentFinancialWidget
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager.ui.timeline import TimelineWidget
from centermanager.ui.edit_access import can, holds, restrict, server_mode
from centermanager.ui.file_transfer import FileTransfer
from centermanager.ui.words import money_text, state_text, state_tone

logger = logging.getLogger(__name__)


ATTENDANCE_METHOD = "AttendanceService.get_attendance_for_student"
ASIDE_WIDTH = 290
_NARROW_ASIDE, _NARROW_PAGE = 228, 1000  # 1366 x 768 at 125 %


class _Aside(QScrollArea):
    """The column at the left; on a small screen as narrow as its content allows."""

    def __init__(self) -> None:
        super().__init__()
        self._narrow = False
        self.setFixedWidth(ASIDE_WIDTH)

    def set_narrow(self, narrow: bool) -> None:
        self._narrow = narrow
        self._fit()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt
        if watched is self.widget() and event.type() == QEvent.Type.LayoutRequest:
            self._fit()  # Another student, or another font than the one we draw with.
        return super().eventFilter(watched, event)

    def _fit(self) -> None:
        width = ASIDE_WIDTH
        if self._narrow:
            needed = (
                self.widget().minimumSizeHint().width()
                + self.verticalScrollBar().sizeHint().width()
            )
            width = min(ASIDE_WIDTH, max(_NARROW_ASIDE, needed))
        self.setFixedWidth(width)


class StudentDetailPage(QWidget):
    """Balance, parents, facts and notes at the left; classes, tuition and the rest in tabs."""

    HAS_OWN_HEAD = True

    SHOWN_AREAS = frozenset({
        DataArea.STUDENTS, DataArea.CLASSES, DataArea.ENROLLMENTS, DataArea.SESSIONS,
        DataArea.FINANCE, DataArea.TEACHERS,
    })

    back_clicked = Signal()
    student_updated = Signal()
    go_to_finance = Signal()

    def __init__(
        self,
        student_service: StudentService,
        parent_service: ParentService,
        timeline_service: TimelineService,
        assessment_service: AssessmentService,
        summary_service: StudentSummaryService,
        session_service: SessionService,
        student_note_service: StudentNoteService,
        document_service: StudentDocumentService,
        income_service: IncomeService,
        class_service: ClassService,
        enrollment_service: EnrollmentService,
        permission_service: PermissionService,
        outstanding_service: OutstandingService,
        attendance_service: AttendanceService,
        report_service: ReportService,
        finance_period_service,
        tuition_adjustment_service,
        enrollment_transfer_service,
        platform_context: PlatformContext,
        collaboration_manager: CollaborationManager,
        parent: Optional[QWidget] = None,
        feedback_controller: Optional[FeedbackController] = None,
        *,
        overview_service: StudentOverviewService,
    ) -> None:
        super().__init__(parent)
        self._student_service = student_service
        self._parent_service = parent_service
        self._timeline_service = timeline_service
        self._assessment_service = assessment_service
        self._summary_service = summary_service
        self._overview_service = overview_service
        self._session_service = session_service
        self._student_note_service = student_note_service
        self._document_service = document_service
        self._income_service = income_service
        self._class_service = class_service
        self._enrollment_service = enrollment_service
        self._permission_service = permission_service
        self._outstanding_service = outstanding_service
        self._attendance_service = attendance_service
        self._report_service = report_service
        self._finance_period_service = finance_period_service
        self._tuition_adjustment_service = tuition_adjustment_service
        self._enrollment_transfer_service = enrollment_transfer_service
        self._platform_context = platform_context
        self._collaboration_manager = collaboration_manager
        self._write_guard = WriteGuard(collaboration_manager)
        self._feedback = feedback_controller or FeedbackController(self)

        self._current_student_id: Optional[int] = None
        self._current_student: Optional[Student] = None
        self._write_enabled = False
        self._facts: dict = {"classes": [], "debt": None, "prepaid": None}
        self._error_state: Optional[ErrorState] = None
        # Tabs whose content does not show the current student yet.
        self._stale_tabs: set[QWidget] = set()

        self._setup_ui()
        self._show_empty()

    def set_feedback_controller(self, controller: FeedbackController) -> None:
        self._feedback = controller
        for widget in (self.enrollment_widget, self.financial_tab, self.attendance_widget):
            if hasattr(widget, "set_feedback_controller"):
                widget.set_feedback_controller(controller)

    def _setup_ui(self) -> None:
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, SPACING["xs"], 0, 0)
        main_layout.setSpacing(SPACING["md"])

        self.head = PageHead("Hồ sơ học sinh", back="Quay lại", parent=self)
        self.back_btn = self.head.back_button
        self.head.back_clicked.connect(self.back_clicked.emit)
        self.export_pdf_btn = self.head.add(Button("Xuất PDF", variant=ButtonVariant.SECONDARY))
        self.export_pdf_btn.clicked.connect(self._export_pdf)
        self.edit_btn = self.head.add(Button("Sửa hồ sơ", variant=ButtonVariant.SECONDARY))
        self.edit_btn.clicked.connect(self._on_edit_clicked)
        self.collect_btn = self.head.add(Button("Thu học phí"))
        self.collect_btn.clicked.connect(self._on_collect_tuition)
        self.head.more.add("Tải lại", self._retry)
        main_layout.addWidget(self.head)

        self.edit_state_banner = EditStateBanner("readonly", parent=self)
        main_layout.addWidget(self.edit_state_banner)

        # Above the tabs, because a report is exported from two places.
        self.report_transfer = FileTransfer(self, title="Xuất PDF")
        self.report_transfer.busy_changed.connect(
            lambda _busy: self.set_write_enabled(self._write_enabled)
        )
        main_layout.addWidget(self.report_transfer)

        self.content_state_stack = QStackedWidget(self)
        self.empty_state = EmptyState(
            icon=None,
            title="Chưa chọn học sinh",
            description="Chọn một em trong danh sách để xem hồ sơ.",
            parent=self.content_state_stack,
        )
        self.content_state_stack.addWidget(self.empty_state)

        self.content = QWidget(self.content_state_stack)
        columns = QHBoxLayout(self.content)
        columns.setContentsMargins(0, 0, 0, 0)
        columns.setSpacing(SPACING["xl"])
        self.aside = self._create_aside()
        columns.addWidget(self.aside)
        self.tab_widget = Tabs(self.content)
        columns.addWidget(self.tab_widget, 1)

        self.enrollment_widget = EnrollmentWidget(
            self._enrollment_service,
            self._class_service,
            self._collaboration_manager,
            adjustment_service=self._tuition_adjustment_service,
            transfer_service=self._enrollment_transfer_service,
            parent=self,
            feedback_controller=self._feedback,
        )
        self.enrollment_widget.enrollment_changed.connect(self._on_data_changed)
        self.enrollment_widget.all_attendance_clicked.connect(
            lambda: self.tab_widget.setCurrentWidget(self.attendance_widget)
        )
        self.enrollment_tab = self._create_scroll_tab(self.enrollment_widget)
        self.tab_widget.add_page(self.enrollment_tab, "Lớp và hợp đồng")

        self.financial_tab = StudentFinancialWidget(
            self._income_service,
            self._student_service,
            self._class_service,
            self._permission_service,
            self._outstanding_service,
            parent=self,
            finance_period_service=self._finance_period_service,
            feedback_controller=self._feedback,
        )
        self.financial_tab.open_finance_clicked.connect(self._on_open_finance)
        self.financial_tab.financial_updated.connect(self._on_data_changed)
        self.finance_scroll_tab = self._create_scroll_tab(self.financial_tab)
        self._finance_tab_index = self.tab_widget.add_page(self.finance_scroll_tab, "Học phí")

        self.attendance_widget = StudentAttendanceWidget(
            self._attendance_service,
            parent=self,
            feedback_controller=self._feedback,
        )
        self.tab_widget.add_page(self.attendance_widget, "Điểm danh")

        self.assessment_section = AssessmentSection(self._assessment_service)
        self.assessment_section.assessment_changed.connect(self._on_data_changed)
        self.assessment_tab = self._create_scroll_tab(self.assessment_section)
        self.tab_widget.add_page(self.assessment_tab, "Đánh giá")

        self.report_list_widget = ReportListWidget(self._report_service, parent=self)
        self.report_list_widget.report_changed.connect(self._on_data_changed)
        self.report_list_widget.export_clicked.connect(self._export_pdf)
        self.documents_tab = self._create_documents_tab()
        self.tab_widget.add_page(self.documents_tab, "Tài liệu")

        self.tab_widget.currentChanged.connect(self._on_tab_changed)

        self.content_state_stack.addWidget(self.content)
        main_layout.addWidget(self.content_state_stack, 1)

    @staticmethod
    def _create_scroll_tab(content: QWidget) -> QScrollArea:
        """Keep content at its natural minimum height and scroll instead of compressing it."""
        content.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(content)
        return scroll

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt
        super().resizeEvent(event)
        self.aside.set_narrow(self.width() < _NARROW_PAGE)

    def _create_aside(self) -> QWidget:
        """Balance, parents, facts and notes: in sight beside every tab."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["md"], SPACING["lg"])
        layout.setSpacing(SPACING["lg"])

        self.balance_block = QWidget()
        balance = QVBoxLayout(self.balance_block)
        balance.setContentsMargins(0, 0, 0, 0)
        balance.setSpacing(SPACING["xs"])
        self.debt_title = set_role(QLabel("Còn nợ học phí"), "quiet")
        self.debt_label = set_role(QLabel(""), "pageTitle")
        self.prepaid_label = QLabel("")
        self.prepaid_label.setWordWrap(True)
        self.balance_date_label = set_role(QLabel(""), "caption")
        for label in (
            self.debt_title, self.debt_label, self.prepaid_label, self.balance_date_label,
        ):
            balance.addWidget(label)
        layout.addWidget(self.balance_block)

        parents = QVBoxLayout()
        parents.setSpacing(SPACING["sm"])
        parents_head = QHBoxLayout()
        parents_head.addWidget(set_role(QLabel("Phụ huynh"), "strong"))
        parents_head.addStretch()
        self.add_parent_btn = set_role(QPushButton("Thêm"), "link")
        self.add_parent_btn.setAccessibleName("Thêm phụ huynh")
        self.add_parent_btn.clicked.connect(self._on_add_parent)
        parents_head.addWidget(self.add_parent_btn)
        parents.addLayout(parents_head)
        self.parents_container = QWidget()
        self.parents_layout = QVBoxLayout(self.parents_container)
        self.parents_layout.setContentsMargins(0, 0, 0, 0)
        self.parents_layout.setSpacing(SPACING["md"])
        parents.addWidget(self.parents_container)
        layout.addLayout(parents)

        self.profile_widget = ProfileWidget(self._student_service)
        self.profile_widget.photo_btn.clicked.connect(self._on_upload_photo)
        layout.addWidget(self.profile_widget)

        self.notes_widget = NotesWidget(self._student_note_service)
        self.notes_widget.note_changed.connect(self._on_data_changed)
        layout.addWidget(self.notes_widget)
        layout.addStretch()

        scroll = _Aside()
        scroll.setObjectName("StudentAside")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content.setObjectName("StudentAsideContent")
        scroll.setStyleSheet(
            f"""QScrollArea#StudentAside, QWidget#StudentAsideContent {{
                background: {COLORS["surface_app"]}; border: none; border-radius: {RADIUS["lg"]}px;
            }}"""
        )
        scroll.setWidget(content)
        return scroll

    def _create_documents_tab(self) -> QWidget:
        """The files of the student, the reports that were made, and what has happened."""
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, SPACING["md"], SPACING["sm"], 0)
        layout.setSpacing(SPACING["xl"])
        self.documents_widget = DocumentsWidget(self._document_service)
        self.documents_widget.document_changed.connect(self._on_data_changed)
        self.documents_widget.transfer.busy_changed.connect(
            lambda _busy: self.set_write_enabled(self._write_enabled)
        )
        layout.addWidget(self.documents_widget)
        layout.addWidget(self.report_list_widget)
        history = QVBoxLayout()
        history.setSpacing(SPACING["sm"])
        history.addWidget(set_role(QLabel("Lịch sử hồ sơ"), "sectionTitle"))
        self.timeline_widget = TimelineWidget()
        history.addWidget(self.timeline_widget)
        layout.addLayout(history)
        layout.addStretch()
        return self._create_scroll_tab(content)

    def _show_empty(self) -> None:
        self._current_student_id = None
        self._current_student = None
        self.content_state_stack.setCurrentWidget(self.empty_state)

    def _show_detail(self) -> None:
        self.content_state_stack.setCurrentWidget(self.content)

    def _show_error(self, title: str, message: str, *, retry: bool = True) -> None:
        if self._error_state is not None:
            self.content_state_stack.removeWidget(self._error_state)
            self._error_state.deleteLater()
        retry_callback = self._retry if retry and self._current_student_id is not None else self.back_clicked.emit
        self._error_state = ErrorState(
            title=title,
            description=message,
            retry_callback=retry_callback,
            parent=self.content_state_stack,
        )
        self.content_state_stack.addWidget(self._error_state)
        self.content_state_stack.setCurrentWidget(self._error_state)

    def refresh_current_student(self) -> None:
        if self._current_student_id is not None:
            self.load_student(self._current_student_id)

    def _retry(self) -> None:
        self.open_student(self._current_student_id, always=True)

    def open_student(self, student_id: int, *, always: bool = False) -> None:
        """Load a student, in the background where that is possible."""
        self._opened_student_id = student_id
        load_page(
            self, lambda: self.load_student(student_id),
            subject=lambda: (student_id, self._shows_tab_of(student_id)),
            reads=lambda: together(
                [
                    Read(self._student_service, "get_student", student_id),
                    *self._aside_reads(student_id),
                ],
                self._tab_reads(student_id),
            ),
            always=always,
        )

    def _shows_tab_of(self, student_id: int) -> bool:
        """The tab in front may still hold the student before this one."""
        return (
            self._current_student is not None and self._current_student.id == student_id
            and self.tab_widget.currentWidget() not in self._stale_tabs
        )

    def _aside_reads(self, student_id: int) -> list[Read]:
        """What stands beside every tab."""
        return [
            Read(self._parent_service, "get_parents_for_student", student_id),
            Read(self._student_note_service, "get_notes_for_student", student_id),
            Read(self._overview_service, "list_student_page", student_id=student_id, per_page=1),
        ]

    @staticmethod
    def _may_see_attendance() -> bool:
        return holds(Capability.ATTENDANCE_VIEW.value) and can(ATTENDANCE_METHOD)

    def _tuition_request(self) -> dict:
        today = get_clock().today()
        return dict(
            period_start=None, on_date=today, as_of_date=today,
            view=OutstandingService.VIEW_COURSE_BALANCES,
        )

    def _tab_reads(self, student_id: int):
        """What ``_load_current_tab`` reads."""
        tab = self.tab_widget.currentWidget()
        if tab is self.enrollment_tab:
            reads = [
                Read(self._enrollment_service, "get_student_history", student_id),
                Read(self._class_service, "list_classes"),
            ]
            if holds(Capability.FINANCE_VIEW.value):
                reads.append(Read(
                    self._outstanding_service, "get_student_summary", student_id,
                    **self._tuition_request(),
                ))
            if self._may_see_attendance():
                reads.append(
                    Read(self._attendance_service, "get_attendance_for_student", student_id)
                )
            yield reads
        elif tab is self.assessment_tab:
            yield [
                Read(self._assessment_service, "get_latest_assessment", student_id),
                Read(self._assessment_service, "get_assessments_for_student", student_id),
            ]
        elif tab is self.documents_tab:
            yield [
                Read(self._document_service, "get_documents_for_student", student_id),
                Read(self._timeline_service, "get_student_timeline", student_id),
            ]
        elif tab is self.finance_scroll_tab:
            yield from self.financial_tab.reads_for(student_id)
        elif tab is self.attendance_widget:
            yield [
                Read(self._attendance_service, "get_attendance_for_student", student_id),
                Read(self._attendance_service, "get_attendance_rate_for_student", student_id),
            ]

    def load_student(self, student_id: int) -> None:
        if student_id != self._current_student_id:
            self.report_transfer.clear()
        self._current_student_id = student_id
        try:
            student = self._student_service.get_student(student_id)
        except StudentNotFoundError:
            logger.warning("Student %s not found", student_id)
            self._current_student = None
            self._show_error("Không tìm thấy học sinh", "Học sinh này không còn trong danh sách.", retry=False)
            return
        except Exception as exc:
            logger.exception("Error loading student %s", student_id)
            self._current_student = None
            self._show_error("Chưa tải được hồ sơ", "Hãy thử lại.")
            self._feedback.system_error(exc, message="Chưa tải được hồ sơ học sinh.", retry_action_id="student-detail-refresh", key="student-detail-load")
            return

        self._current_student_id = student.id
        self._current_student = student
        try:
            self._populate_aside(student)
        except Exception as exc:
            self._say_not_loaded(exc)
            return
        self._stale_tabs = {self.tab_widget.widget(index) for index in range(self.tab_widget.count())}
        self._load_current_tab(student)

    def choose_tab(self, index: int) -> None:
        """Choose the tab for the student who is loaded next."""
        # Unblocked, the student in front now would be read once more.
        blocked = self.tab_widget.blockSignals(True)
        self.tab_widget.setCurrentIndex(index)
        self.tab_widget.blockSignals(blocked)

    def choose_finance_tab(self) -> None:
        self.choose_tab(self._finance_tab_index)

    def _on_tab_changed(self, _index: int) -> None:
        if is_loading(self):
            # The answers on their way are for the tab that was in front.
            self.open_student(self._opened_student_id, always=True)
            return
        student = self._current_student
        tab = self.tab_widget.currentWidget()
        if student is not None and tab in self._stale_tabs:
            load_page(
                self, lambda: self._load_current_tab(student),
                subject=lambda: (student.id, self._shows_tab_of(student.id)),
                reads=lambda: self._tab_reads(student.id), always=True, part=tab,
            )

    def _load_current_tab(self, student: Student) -> None:
        """Load the visible tab; the others load when the user opens them."""
        tab = self.tab_widget.currentWidget()
        if tab not in self._stale_tabs:
            return
        try:
            if tab is self.enrollment_tab:
                self._populate_enrollment(student)
            elif tab is self.finance_scroll_tab:
                self._populate_financial(student.id)
            elif tab is self.attendance_widget:
                self._populate_attendance(student.id)
            elif tab is self.assessment_tab:
                self.assessment_section.set_student(student.id)
            elif tab is self.documents_tab:
                self._populate_documents(student)
            self._stale_tabs.discard(tab)
        except Exception as exc:
            self._say_not_loaded(exc)
            return
        self._show_detail()
        self.set_write_enabled(self._write_enabled)

    def _say_not_loaded(self, exc: Exception) -> None:
        logger.error("Error populating student %s", self._current_student_id, exc_info=exc)
        self._show_error("Chưa tải được hồ sơ", "Một phần hồ sơ chưa tải được. Hãy thử lại.")
        self._feedback.system_error(
            exc, message="Chưa tải được một phần hồ sơ học sinh.",
            retry_action_id="student-detail-refresh", key="student-detail-load",
        )

    def _populate_aside(self, student: Student) -> None:
        self.head.set_title(student.full_name)
        self.head.set_note(student.student_code)
        self.head.set_status(state_text(student.status), state_tone(student.status))
        self._load_parents(self._parent_service.get_parents_for_student(student.id))
        self.profile_widget.set_student(student)
        self.notes_widget.set_student(student.id)
        found = self._overview_service.list_student_page(student_id=student.id, per_page=1)["rows"]
        self._facts = found[0] if found else {"classes": [], "debt": None, "prepaid": None}
        self._show_balance(self._facts["debt"], self._facts["prepaid"])

    def _show_balance(self, debt, prepaid) -> None:
        """Debt and prepaid of different classes stand side by side, never as one balance."""
        self.balance_block.setVisible(debt is not None)
        if debt is None:
            return
        self.debt_label.setText(money_text(debt))
        self.debt_label.setStyleSheet(f"color: {COLORS['state_danger']};" if debt else "")
        self.prepaid_label.setText(f"Trả trước {money_text(prepaid)}" if prepaid else "")
        self.prepaid_label.setVisible(bool(prepaid))
        self.balance_date_label.setText(f"Tính đến {get_clock().today():%d/%m/%Y}")

    def _populate_enrollment(self, student: Student) -> None:
        tuition = (
            self._outstanding_service.get_student_summary(student.id, **self._tuition_request())
            if holds(Capability.FINANCE_VIEW.value) else None
        )
        attendances = (
            self._attendance_service.get_attendance_for_student(student.id)
            if self._may_see_attendance() else None
        )
        self.enrollment_widget.set_facts(self._facts["classes"], tuition, attendances)
        self.enrollment_widget.set_student(student.id)

    def _populate_documents(self, student: Student) -> None:
        self.documents_widget.set_student(student.id, student.student_code)
        self.report_list_widget.set_student(student.id)
        self.timeline_widget.set_events(self._timeline_service.get_student_timeline(student.id))

    def _populate_financial(self, student_id: int) -> None:
        self.financial_tab.set_student(student_id)

    def _populate_attendance(self, student_id: int) -> None:
        self.attendance_widget.set_student(student_id)

    def _load_parents(self, parents) -> None:
        self._clear_parents()
        if not parents:
            self.parents_layout.addWidget(
                set_role(QLabel("Chưa có phụ huynh nào."), "quiet")
            )
        for parent in parents:
            card = ParentCard(parent)
            card.edit_clicked.connect(self._on_edit_parent)
            card.delete_clicked.connect(self._on_delete_parent)
            restrict(card.edit_btn, "ParentService.update_parent")
            restrict(card.delete_btn, "ParentService.delete_parent")
            self.parents_layout.addWidget(card)

    def _clear_parents(self) -> None:
        while self.parents_layout.count():
            item = self.parents_layout.takeAt(0)
            if item.widget():
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()

    def _require_write(self, action: str) -> bool:
        try:
            self._write_guard.require_write()
            return True
        except Exception:
            self._feedback.warning(
                f"Bấm “Bắt đầu sửa” trước khi {action}.",
                title="Đang ở chế độ chỉ xem",
                key="student-write-required",
            )
            return False

    def _on_add_parent(self) -> None:
        if not self._require_write("sửa phụ huynh") or self._current_student_id is None:
            return
        dialog = ParentDialog(self._parent_service, self._current_student_id, parent_widget=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._on_data_changed()
            self._feedback.success("Đã lưu phụ huynh", key="student-parent")

    @in_background()
    def _on_edit_parent(self, parent_id: int) -> None:
        if not self._require_write("sửa phụ huynh") or self._current_student_id is None:
            return
        dialog = yield opening(
            lambda: ParentDialog(
                self._parent_service,
                self._current_student_id,
                parent_id=parent_id,
                parent_widget=self,
            ),
            lambda: at_once(Read(self._parent_service, "get_parents_for_student", self._current_student_id)),
            title="Sửa phụ huynh", size=(400, 360),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._on_data_changed()
            self._feedback.success("Đã lưu phụ huynh", key="student-parent")

    @in_background("Đang xóa…")
    def _on_delete_parent(self, parent_id: int) -> None:
        if not self._require_write("sửa phụ huynh"):
            return
        confirm = ConfirmationDialog(
            "Xóa phụ huynh",
            "Xóa phụ huynh này khỏi hồ sơ?",
            confirm_text="Xóa phụ huynh",
            dangerous=True,
            parent=self,
        )
        if confirm.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            yield lambda: self._parent_service.delete_parent(parent_id)
            self._on_data_changed()
            self._feedback.deleted(message="Đã xóa phụ huynh", key="student-parent")
        except Exception as exc:
            logger.exception("Delete parent failed")
            self._feedback.system_error(exc, message="Chưa xóa được phụ huynh.", key="student-parent")

    @in_background()
    def _on_collect_tuition(self) -> None:
        if not self._require_write("thu học phí") or self._current_student is None:
            return
        records = RecordNavigator.of(self)
        if records is None:
            self._on_open_finance()
        elif (yield from records.record_income(self._current_student.student_code, self)):
            self._on_data_changed()
            self._feedback.success("Đã ghi khoản thu", key="student-tuition")

    @in_background()
    def _on_edit_clicked(self) -> None:
        if not self._require_write("sửa hồ sơ") or self._current_student_id is None:
            return
        dialog = yield opening(
            lambda: StudentFormDialog(
                self._student_service,
                student_id=self._current_student_id,
                parent=self,
                feedback_controller=self._feedback,
            ),
            lambda: at_once(Read(self._student_service, "get_student", self._current_student_id)),
            title="Sửa hồ sơ học sinh", size=(640, 620),
        )
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._on_data_changed()

    @in_background()
    def _on_upload_photo(self) -> None:
        if not self._require_write("đổi ảnh") or self._current_student_id is None:
            return
        from centermanager.ui.student_workspace.profile_image_dialog import ProfileImageDialog
        try:
            student = yield lambda: self._student_service.get_student(self._current_student_id)
            dialog = ProfileImageDialog(self._student_service, student, parent=self)
            dialog.photo_changed.connect(self._on_photo_changed)
            dialog.exec()
        except Exception as exc:
            logger.exception("Profile photo flow failed")
            self._feedback.system_error(exc, message="Chưa đổi được ảnh.", key="student-photo")

    def _on_photo_changed(self) -> None:
        self._on_data_changed()
        self._feedback.success("Đã đổi ảnh", key="student-photo")

    def _on_data_changed(self) -> None:
        if self._current_student_id is not None:
            try:
                show_change(self, self.refresh_current_student)
            except Exception:
                logger.exception("Error refreshing student detail")
            self.student_updated.emit()

    def _export_pdf(self) -> None:
        if self._current_student_id is None:
            self._feedback.info("Hãy mở một học sinh trước khi xuất báo cáo.", key="student-report")
            return
        if server_mode():
            student_id, student = self._current_student_id, self._current_student
            self.report_transfer.export(
                "Lưu báo cáo học sinh",
                f"{student.student_code}_{student.full_name}_{get_clock().today():%Y%m%d}.pdf",
                lambda path: self._report_service.write_report(student_id, path),
            )
            return
        operation_id = f"student-report-{self._current_student_id}"
        if not self._feedback.begin_operation(operation_id, "Đang tạo báo cáo…"):
            return
        try:
            output_path = self._report_service.generate_student_report(
                self._current_student_id,
                report_type="manual",
            )
            self._feedback.finish_operation(operation_id)
            self._feedback.success(f"Đã lưu báo cáo vào {output_path}", key="student-report")
            self.report_list_widget.set_student(self._current_student_id)
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            logger.exception("Failed to generate PDF report")
            self._feedback.system_error(exc, message="Chưa tạo được báo cáo học sinh.", key="student-report")

    def _on_open_finance(self) -> None:
        try:
            if not self._permission_service.has_permission("finance.view"):
                self._feedback.warning(
                    "Tài khoản của bạn không có quyền mở mục Tài chính.",
                    title="Không mở được Tài chính",
                    key="student-finance-permission",
                )
                return
        except Exception as exc:
            logger.exception("Failed to validate finance navigation permission")
            self._feedback.system_error(exc, message="Chưa kiểm tra được quyền xem tài chính.", key="student-finance-permission")
            return
        self.go_to_finance.emit()

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.edit_state_banner.set_state("editing" if enabled else "readonly")
        for widget in (
            self.enrollment_widget,
            self.assessment_section,
            self.notes_widget,
            self.documents_widget,
            self.attendance_widget,
            self.report_list_widget,
        ):
            if hasattr(widget, "set_write_enabled"):
                widget.set_write_enabled(enabled)
        for button, methods, capability in (
            (self.edit_btn, ("StudentService.update_student",), None),
            (self.add_parent_btn, ("ParentService.create_parent",), None),
            (self.profile_widget.photo_btn, (), Capability.STUDENT_UPDATE),
            (self.collect_btn, ("IncomeService.create_income",), None),
        ):
            button.setEnabled(enabled)
            restrict(button, *methods, capability=capability)
        self.collect_btn.setVisible(holds(Capability.FINANCE_INCOME_CREATE.value))
        # A report only reads, so it is made in read-only mode as well.
        restrict(self.export_pdf_btn, STUDENT_REPORT_METHOD)
        if server_mode():
            for button in (self.export_pdf_btn, self.report_list_widget.export_btn):
                button.setEnabled(not self.report_transfer.busy and can(STUDENT_REPORT_METHOD))
