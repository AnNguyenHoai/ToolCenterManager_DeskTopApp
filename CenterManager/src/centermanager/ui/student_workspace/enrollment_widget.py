# -*- coding: utf-8 -*-
"""Student Enrollment UI migrated to Design System V2."""
from __future__ import annotations

import re
from decimal import Decimal
from collections.abc import Generator
from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.invoice import INVOICE_CHOICE_MISSING, INVOICE_CHOICES
from centermanager.services.enrollment_service import (
    EnrollmentAlreadyActiveError,
    EnrollmentCapacityError,
    EnrollmentError,
    EnrollmentStatus,
)
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentValidationError
from centermanager.ui.attendance_labels import ATTENDANCE_LABELS
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system.desktop import ElidedLabel, set_role
from centermanager.ui.design_system.feedback import ConfirmationDialog, FeedbackController
from centermanager.ui.design_system.foundation import (
    Badge, Button, ButtonVariant, Card, Select,
)
from centermanager.ui.design_system.page import NoticeStrip
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.ui.contract_renewal_dialog import ContractRenewalDialog, may_renew
from centermanager.ui.enrollment_transfer_dialog import EnrollmentTransferDialog
from centermanager.ui.edit_access import restrict
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared.column_widths import dress_table, fit_rows
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.former_student import (
    FOR_MANAGER_TEXT, FOR_MANAGER_TITLE, ask_existing_enrollment_action, ask_restore_reason,
    may_enroll_former_student, reads_before_asking,
)
from centermanager.ui.page_loading import show_change
from centermanager.ui.save_errors import already_recorded_text
from centermanager.ui.submission_keys import SubmissionKeys
from centermanager.ui.words import amount_text, dates_text, money_text, state_text, state_tone

_MONEY_INPUT = re.compile(r"(\d{1,3}(,\d{3})+|\d+)(\.\d{1,2})?")

_COLUMNS = ["Lớp", "Buổi", "Tình trạng", "Thời gian", "Đã đóng", "Còn lại"]
_MONEY_COLUMNS = (4, 5)
_RECENT_COLUMNS = ["Ngày", "Lớp", "Buổi", "Điểm danh", "Ghi chú"]


class EnrollmentWidget(QWidget):
    """Student-facing projection of the canonical Enrollment lifecycle."""

    enrollment_changed = Signal()
    all_attendance_clicked = Signal()

    def __init__(
        self,
        enrollment_service,
        class_service,
        collaboration_manager,
        adjustment_service,
        transfer_service,
        parent=None,
        feedback_controller: Optional[FeedbackController] = None,
    ) -> None:
        super().__init__(parent)
        self._enrollment_service = enrollment_service
        self._submission_keys = SubmissionKeys()
        self._transfer_service = transfer_service
        self._adjustment_service = adjustment_service
        self._class_service = class_service
        self._collaboration_manager = collaboration_manager
        self._feedback = feedback_controller or FeedbackController(self)
        self._student_id: Optional[int] = None
        self._write_enabled = False
        # Reasons of restores that the server could not confirm, by enrollment.
        self._unsaved_restore_reasons: dict[int, str] = {}
        self._history: list = []
        self._classes: dict[int, dict] = {}
        self._balances: Optional[dict] = None
        self._recent: list = []
        self._build_ui()

    def set_feedback_controller(self, controller: FeedbackController) -> None:
        self._feedback = controller

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, SPACING["md"], SPACING["sm"], 0)
        layout.setSpacing(SPACING["md"])

        self.contract_strip = NoticeStrip(parent=self)
        self.contract_strip.action_clicked.connect(self._renew_ended)
        self.contract_strip.hide()
        layout.addWidget(self.contract_strip)

        self.table = QTableWidget(0, len(_COLUMNS))
        self.table.setHorizontalHeaderLabels(_COLUMNS)
        dress_table(self.table)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        for column in _MONEY_COLUMNS:
            self.table.horizontalHeaderItem(column).setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
        offer_row_actions(self.table, self._row_actions)
        self.table.itemSelectionChanged.connect(self._show_chosen)
        layout.addWidget(self.table)
        self.empty_label = set_role(QLabel("", self), "quiet")
        layout.addWidget(self.empty_label)

        # The enrollment chosen in the table, with everything that can be done to it.
        self.current_container = QWidget(self)
        self.current_layout = QVBoxLayout(self.current_container)
        self.current_layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.current_container)

        enroll = QHBoxLayout()
        enroll.setSpacing(SPACING["sm"])
        enroll.addWidget(set_role(QLabel("Ghi danh vào lớp khác"), "quiet"))
        self.class_combo = Select([], parent=self)
        self.class_combo.setMinimumWidth(220)
        self.class_combo.setAccessibleName("Lớp để ghi danh")
        self.class_combo.currentIndexChanged.connect(self._update_action_state)
        enroll.addWidget(self.class_combo, 1)
        self.enroll_btn = Button("Ghi danh", variant=ButtonVariant.SECONDARY, parent=self)
        self.enroll_btn.clicked.connect(self._enroll_selected)
        enroll.addWidget(self.enroll_btn)
        layout.addLayout(enroll)

        self.recent_block = QWidget()
        recent = QVBoxLayout(self.recent_block)
        recent.setContentsMargins(0, 0, 0, 0)
        recent_head = QHBoxLayout()
        recent_head.addWidget(set_role(QLabel("Điểm danh gần đây"), "sectionTitle"))
        recent_head.addStretch()
        self.all_attendance_btn = set_role(QPushButton("Xem tất cả"), "link")
        self.all_attendance_btn.clicked.connect(self.all_attendance_clicked)
        recent_head.addWidget(self.all_attendance_btn)
        recent.addLayout(recent_head)
        self.recent_table = QTableWidget(0, len(_RECENT_COLUMNS))
        self.recent_table.setHorizontalHeaderLabels(_RECENT_COLUMNS)
        dress_table(self.recent_table)
        offer_row_actions(self.recent_table, self._recent_actions)
        recent.addWidget(self.recent_table)
        layout.addWidget(self.recent_block)
        layout.addStretch()

    # ---- What the page has read for the whole profile ----

    def set_facts(self, classes: list[dict], tuition, attendances) -> None:
        """Sessions left by class, tuition and attendance (None: not for this user).

        They are shown by the next ``set_student``.
        """
        self._classes = {item["id"]: item for item in classes}
        self._balances = (
            None if tuition is None else {item.enrollment_id: item for item in tuition.details}
        )
        self.recent_block.setVisible(attendances is not None)
        self._recent = sorted(
            attendances or [],
            key=lambda item: (item.session.scheduled_date, item.session.session_number),
            reverse=True,
        )[:5]

    def set_student(self, student_id: int) -> None:
        self._student_id = student_id
        self.refresh()

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._update_action_state()

    def refresh(self) -> None:
        history, history_error = [], None
        if self._student_id is not None:
            try:
                history = self._enrollment_service.get_student_history(self._student_id)
            except Exception as exc:
                history_error = exc
        self._reload_classes(history, history_error)
        if history_error is not None:
            self._feedback.system_error(
                history_error,
                message="Chưa tải được các lớp của học sinh.",
                retry_action_id="student-enrollment-refresh",
                key="student-enrollment-load",
            )
        # The classes of today first; the repository gives the newest first.
        self._history = sorted(
            history, key=lambda item: item.status != EnrollmentStatus.ACTIVE.value
        )
        self._fill_table()
        self.empty_label.setText(
            "Chưa tải được các lớp của học sinh." if history_error is not None
            else "Học sinh chưa vào lớp nào."
        )
        self.empty_label.setVisible(not history)
        self._show_ended()
        self._fill_recent()
        self._update_action_state()

    def _fill_table(self) -> None:
        chosen = self._chosen()
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._history))
        for column in _MONEY_COLUMNS:
            self.table.setColumnHidden(column, self._balances is None)
        for row, item in enumerate(self._history):
            current = item.status == EnrollmentStatus.ACTIVE.value
            state, state_color = self._state_of(item)
            paid, left, left_color = self._money_of(item)
            cells = (
                (item.class_name or f"Lớp #{item.class_id}", "text_primary"),
                (self._sessions_of(item), None),
                (state, state_color),
                (dates_text(item.start_date, item.end_date), None),
                (paid, None),
                (left, left_color),
            )
            for column, (text, color) in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                if column == 0 and current:
                    font = QFont(self.table.font())
                    font.setWeight(QFont.Weight.DemiBold)
                    cell.setFont(font)
                if color or not current:
                    cell.setForeground(QColor(COLORS[color or "text_secondary"]))
                if column in _MONEY_COLUMNS:
                    cell.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
                    )
                self.table.setItem(row, column, cell)
        self.table.setVisible(bool(self._history))
        fit_rows(self.table)
        ids = [item.id for item in self._history]
        if ids:
            self.table.selectRow(ids.index(chosen.id) if chosen and chosen.id in ids else 0)
        self.table.blockSignals(False)
        self._show_chosen()

    @staticmethod
    def _sessions_of(item) -> str:
        first = getattr(item, "enrolled_from_session", None)
        last = getattr(item, "enrolled_until_session", None)
        if first is None:
            return "—"
        return f"{first}–{last}" if last is not None else f"từ {first}"

    def _state_of(self, item) -> tuple[str, Optional[str]]:
        if item.status != EnrollmentStatus.ACTIVE.value:
            return state_text(item.status), None
        if any(freeze.is_open for freeze in getattr(item, "freezes", None) or []):
            return "Đang tạm dừng", "state_warning"
        fact = self._classes.get(item.class_id) or {}
        left = fact.get("sessions_left")
        if left is None:
            return state_text(item.status), None
        if left == 0:
            return "Đã hết buổi", "state_warning"
        return f"Còn {left} buổi", "state_warning" if fact["ending"] else None

    def _money_of(self, item) -> tuple[str, str, Optional[str]]:
        """Paid and left of this one contract; another class never fills its debt."""
        balance = (self._balances or {}).get(item.id)
        if balance is None:
            return "—", "—", None
        paid = amount_text(balance.paid)
        if not balance.tuition_configured:
            return paid, "Chưa có học phí", "state_warning"
        if balance.debt_amount > 0:
            return paid, f"Nợ {amount_text(balance.debt_amount)}", "state_danger"
        if balance.prepaid_amount > 0:
            return paid, f"Trả trước {amount_text(balance.prepaid_amount)}", None
        return paid, "Đã đủ", None

    def _ended(self) -> list:
        """Who still attends the class, but has no session of the contract left."""
        return [
            item for item in self._history
            if item.status == EnrollmentStatus.ACTIVE.value
            and (self._classes.get(item.class_id) or {}).get("sessions_left") == 0
        ]

    def _show_ended(self) -> None:
        ended = self._ended()
        names = ", ".join(
            f"{item.class_name} ở buổi {item.enrolled_until_session}"
            if getattr(item, "enrolled_until_session", None) else str(item.class_name)
            for item in ended
        )
        self.contract_strip.say(
            f"Hết hợp đồng {names}." if ended else "",
            "Gia hạn" if ended and may_renew() else "",
        )

    def _renew_ended(self) -> None:
        ended = self._ended()
        if ended:
            self._renew(ended[0])

    def _chosen(self):
        rows = self.table.selectionModel().selectedRows()
        row = rows[0].row() if rows else -1
        return self._history[row] if 0 <= row < len(self._history) else None

    def _show_chosen(self) -> None:
        self._clear(self.current_layout)
        chosen = self._chosen()
        if chosen is not None:
            self.current_layout.addWidget(
                self._card(chosen, current=chosen.status == EnrollmentStatus.ACTIVE.value)
            )

    def _row_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or not 0 <= row < len(self._history):
            return []
        item = self._history[row]
        actions = records.class_action(item.class_id, main=True)
        if records.can_view_finance():
            actions.append(RowAction(
                "Xem chi tiết học phí",
                lambda: records.view_tuition(item.id, self, may_open_student=False),
            ))
        return actions

    def _fill_recent(self) -> None:
        self.recent_table.setRowCount(len(self._recent) or 1)
        self.recent_table.clearSpans()
        self.recent_table.clearContents()  # No row of the student before.
        for row, item in enumerate(self._recent):
            session = item.session
            cells = (
                f"{session.scheduled_date:%d/%m/%Y}",
                session.class_.name if session.class_ else "—", str(session.session_number),
                ATTENDANCE_LABELS.get(item.status, item.status), item.teacher_note or "",
            )
            for column, text in enumerate(cells):
                cell = QTableWidgetItem(text)
                cell.setToolTip(text)
                if column == 3 and item.status in ("Absent", "Excused"):
                    cell.setForeground(QColor(COLORS["state_danger"]))
                self.recent_table.setItem(row, column, cell)
        if not self._recent:
            self.recent_table.setItem(0, 0, QTableWidgetItem("Chưa có buổi nào được điểm danh"))
            self.recent_table.setSpan(0, 0, 1, len(_RECENT_COLUMNS))
        fit_rows(self.recent_table)

    def _recent_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or not 0 <= row < len(self._recent):
            return []
        session = self._recent[row].session
        actions = []
        if records.can_view_session():
            actions.append(RowAction(
                "Xem buổi học", lambda: records.view_session(session.id, self), main=True
            ))
        return actions + records.class_action(session.class_id)

    def _reload_classes(self, history, history_error: Optional[Exception]) -> None:
        current = self.class_combo.currentData()
        self.class_combo.blockSignals(True)
        self.class_combo.clear()
        self.class_combo.addItem("Chọn lớp", None)
        try:
            # Without the history, classes the student already attends cannot be left out.
            if history_error is not None:
                raise history_error
            active_class_ids = {
                item.class_id
                for item in history
                if item.status == EnrollmentStatus.ACTIVE.value and item.class_id is not None
            }
            for class_obj in self._class_service.list_classes():
                if getattr(class_obj, "status", "ACTIVE") == "ACTIVE" and class_obj.id not in active_class_ids:
                    self.class_combo.addItem(f"{class_obj.name} — {class_obj.course or 'chưa ghi khóa học'}", class_obj.id)
        except Exception as exc:
            self.class_combo.clear()
            self.class_combo.addItem("Chưa tải được lớp", None)
            self._feedback.system_error(exc, message="Chưa tải được danh sách lớp.", key="student-enrollment-classes")
        self.class_combo.blockSignals(False)
        if current is not None:
            index = self.class_combo.findData(current)
            if index >= 0:
                self.class_combo.setCurrentIndex(index)

    def _card(self, enrollment, current: bool) -> Card:
        card = Card(parent=self)
        header = QWidget(card)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.addWidget(set_role(
            ElidedLabel(enrollment.class_name or f"Lớp #{enrollment.class_id}", parent=header),
            "strong",
        ))
        header_layout.addWidget(
            Badge(state_text(enrollment.status), tone=state_tone(enrollment.status), parent=header)
        )
        header_layout.addStretch(1)
        records = RecordNavigator.of(self)
        if records is not None and enrollment.class_id is not None and records.can_open_class():
            open_class = set_role(QPushButton("Mở lớp", header), "link")
            open_class.clicked.connect(
                lambda _=False, class_id=enrollment.class_id: records.open_class(class_id)
            )
            header_layout.addWidget(open_class)
        card.add_widget(header)
        facts = []
        if enrollment.course_name:
            facts.append(f"Khóa học: {enrollment.course_name}")
        if enrollment.teacher_name:
            facts.append(f"Giáo viên: {enrollment.teacher_name}")
        if enrollment.level:
            facts.append(f"Trình độ: {enrollment.level}")
        duration = self._format_duration(enrollment.start_date, enrollment.end_date, current)
        if duration:
            facts.append(duration)
        withdrawn_from = getattr(enrollment, "withdrawn_from_session", None)
        if withdrawn_from is not None:
            facts.append(f"Nghỉ từ buổi {withdrawn_from}")
        if getattr(enrollment, "reconciled_into_enrollment_id", None) is not None:
            facts.append(f"Đã gộp vào ghi danh #{enrollment.reconciled_into_enrollment_id}")
        freezes = list(getattr(enrollment, "freezes", None) or [])
        open_freeze = next((item for item in freezes if item.is_open), None)
        if open_freeze is not None:
            facts.append(
                f"Tạm dừng học phí từ buổi {open_freeze.start_session}: {open_freeze.reason}"
            )
        elif freezes:
            latest = freezes[-1]
            facts.append(
                f"Lần tạm dừng gần nhất: buổi {latest.start_session}–{latest.end_session}"
            )
        if facts:
            facts_label = set_role(QLabel(" · ".join(facts), card), "quiet")
            facts_label.setWordWrap(True)
            card.add_widget(facts_label)
        if current:
            actions = QWidget(card)
            actions_layout = QGridLayout(actions)
            actions_layout.setContentsMargins(0, 0, 0, 0)
            actions_layout.setHorizontalSpacing(SPACING["sm"])
            actions_layout.setVerticalSpacing(SPACING["sm"])
            transfer_btn = Button("Chuyển lớp", variant=ButtonVariant.SECONDARY, parent=actions)
            transfer_btn.setEnabled(self._write_enabled and open_freeze is None)
            restrict(
                transfer_btn,
                "EnrollmentTransferService.preview",
                "EnrollmentTransferService.transfer",
                needs=Capability.ENROLLMENT_MANAGE.value,
            )
            transfer_btn.clicked.connect(lambda _=False, item=enrollment: self._transfer(item))
            refund_btn = Button("Hoàn học phí", variant=ButtonVariant.SECONDARY, parent=actions)
            refund_btn.setEnabled(self._write_enabled)
            restrict(
                refund_btn,
                "TuitionAdjustmentService.preview",
                "TuitionAdjustmentService.refund",
            )
            refund_btn.clicked.connect(lambda _=False, item=enrollment: self._refund(item))
            credit_btn = Button("Giảm học phí", variant=ButtonVariant.SECONDARY, parent=actions)
            credit_btn.setEnabled(self._write_enabled)
            restrict(credit_btn, "TuitionAdjustmentService.credit_adjustment")
            credit_btn.clicked.connect(lambda _=False, item=enrollment: self._credit_adjustment(item))
            freeze_btn = Button("Tạm dừng học phí", variant=ButtonVariant.SECONDARY, parent=actions)
            freeze_btn.setEnabled(self._write_enabled and open_freeze is None)
            restrict(freeze_btn, "EnrollmentService.freeze", needs=Capability.ENROLLMENT_MANAGE.value)
            freeze_btn.clicked.connect(lambda _=False, item=enrollment: self._freeze(item))
            resume_btn = Button("Tính lại học phí", variant=ButtonVariant.SECONDARY, parent=actions)
            resume_btn.setEnabled(self._write_enabled and open_freeze is not None)
            restrict(resume_btn, "EnrollmentService.resume", needs=Capability.ENROLLMENT_MANAGE.value)
            resume_btn.clicked.connect(lambda _=False, item=enrollment, freeze=open_freeze: self._resume(item, freeze))
            complete = Button("Hoàn thành khóa", variant=ButtonVariant.SECONDARY, parent=actions)
            complete.setEnabled(self._write_enabled and open_freeze is None)
            restrict(complete, "EnrollmentService.complete")
            complete.clicked.connect(lambda _=False, eid=enrollment.id: self._transition(eid, "complete"))
            withdraw = Button("Cho nghỉ", variant=ButtonVariant.DANGER, parent=actions)
            withdraw.setEnabled(self._write_enabled and open_freeze is None)
            restrict(withdraw, "EnrollmentService.withdraw")
            withdraw.clicked.connect(lambda _=False, eid=enrollment.id: self._transition(eid, "withdraw"))
            buttons = [transfer_btn, refund_btn, credit_btn, freeze_btn, resume_btn, complete, withdraw]
            if may_renew():
                renew = Button("Gia hạn", variant=ButtonVariant.SECONDARY, parent=actions)
                renew.setEnabled(self._write_enabled)
                restrict(renew, "ClassService.preview_renewals", "ClassService.renew_student")
                renew.clicked.connect(lambda _=False, item=enrollment: self._renew(item))
                buttons.append(renew)
            for index, button in enumerate(buttons):
                actions_layout.addWidget(button, index // 4, index % 4)
            for column in range(4):
                actions_layout.setColumnStretch(column, 1)
            card.add_widget(actions)
        return card

    @staticmethod
    def _format_duration(start_date, end_date, current: bool) -> str:
        if not start_date:
            return ""
        end = end_date or get_clock().today()
        days = max((end - start_date).days, 0)
        return f"Đã học {days} ngày" if current and end_date is None else f"Học trong {days} ngày"

    @in_background()
    def _renew(self, enrollment) -> None:
        if not self._require_write():
            return
        dialog = yield opening(
            lambda: ContractRenewalDialog(
                self._class_service, enrollment.class_id, self,
                student_ids=[enrollment.student_id], only=True,
            ),
            lambda: ContractRenewalDialog.reads(self._class_service, enrollment.class_id, only=[enrollment.student_id]),
            title="Gia hạn hợp đồng", size=(1040, 480),
        )
        renewed = []
        dialog.renewed.connect(lambda: renewed.append(True))
        dialog.exec()
        if renewed:
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.success("Đã gia hạn hợp đồng", key="student-enrollment")

    @in_background()
    def _transfer(self, enrollment) -> None:
        if not self._require_write():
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

        show_change(self, self.refresh)
        self.enrollment_changed.emit()
        self._feedback.success(
            "Đã chuyển lớp",
            key="student-enrollment",
        )

    def _report_recorded(self, adjustment, saved_text: str) -> None:
        """Say whether this attempt recorded the money or an earlier one had."""
        if getattr(adjustment, "already_recorded", False) is True:
            self._feedback.info(already_recorded_text(adjustment), key="student-enrollment")
        else:
            self._feedback.success(saved_text, key="student-enrollment")

    @staticmethod
    def _refund_basis(preview: dict) -> str:
        """The figures behind the refundable amount."""
        lines = [
            f"Tiền thật đã thu (đã trừ các lần hoàn): {money_text(preview['cash_collected'])}",
            f"Phần giảm giá: {money_text(preview['credit_balance'])}",
            f"Học phí đã học: {money_text(preview['accrued_tuition'])}",
            f"Được hoàn tối đa: {money_text(preview['refundable_amount'], exact=True)}",
        ]
        if preview["credit_reversed"] > 0:
            lines.append(
                "Phần giảm giá bị thu hồi nếu hoàn tối đa: "
                f"{money_text(preview['credit_reversed'])} (hoàn ít hơn thì thu hồi theo cùng tỉ lệ)"
            )
        return "\n".join(lines) + "\n\n"

    def _ask_refund_amount(self, available: Decimal, basis: str = "") -> Optional[Decimal]:
        """Ask until the amount is valid; None when the user cancels."""
        label = f"{basis}Số tiền hoàn (tối đa {money_text(available, exact=True)}, là phần đã đóng mà chưa học):"
        text, problem = f"{available:.2f}".removesuffix(".00"), ""
        while True:
            text, ok = QInputDialog.getText(
                self, "Hoàn học phí", problem + label, QLineEdit.EchoMode.Normal, text
            )
            if not ok:
                return None
            # Strict, because "300.000" could mean 300 or 300,000.
            if _MONEY_INPUT.fullmatch(text.strip()) is None:
                problem = "Số tiền chưa đúng. Hãy nhập như 300000 hoặc 300000.50.\n"
                continue
            amount = Decimal(text.strip().replace(",", ""))
            if 0 < amount <= available:
                return amount
            problem = "Số tiền phải lớn hơn 0 và không quá mức tối đa.\n"

    def _ask_refund_invoice(self) -> Optional[str]:
        """Which part of the income the refund is taken from; None when the user cancels."""
        labels = {label: value for value, label in INVOICE_CHOICES}
        problem = ""
        while True:
            label, ok = QInputDialog.getItem(
                self, "Hoàn học phí",
                f"{problem}Khoản thu được hoàn đã xuất hóa đơn chưa?",
                ["— Chọn —", *labels], 0, False,
            )
            if not ok:
                return None
            if label in labels:
                return labels[label]
            problem = f"{INVOICE_CHOICE_MISSING}\n"

    @in_background("Đang hoàn tiền…")
    def _refund(self, enrollment) -> None:
        if not self._require_write():
            return
        try:
            preview = yield lambda: self._adjustment_service.preview(enrollment.id)
            available = Decimal(preview["refundable_amount"])
        except TuitionAdjustmentValidationError as exc:
            self._feedback.warning(str(exc), title="Chưa hoàn được", key="student-enrollment")
            return
        if available <= 0:
            self._feedback.info(
                "Ghi danh này không còn tiền thật chưa học để hoàn. "
                "Phần giảm giá không được hoàn bằng tiền."
                if preview["credit_balance"] > 0
                else "Ghi danh này không còn học phí để hoàn.",
                key="student-enrollment",
            )
            return
        amount = self._ask_refund_amount(available, self._refund_basis(preview))
        if amount is None:
            return
        wallet_label = "Hoàn tiền từ ví:"
        if preview["credit_balance"] > 0:
            try:
                chosen = yield lambda: self._adjustment_service.preview(enrollment.id, amount=amount)
            except TuitionAdjustmentValidationError as exc:
                self._feedback.warning(str(exc), title="Chưa hoàn được", key="student-enrollment")
                return
            wallet_label = (
                f"Hoàn {money_text(amount, exact=True)} và thu hồi {money_text(chosen['credit_reversed'])} giảm giá.\n{wallet_label}"
            )
        wallets = {"Tiền mặt": "CASH", "Ngân hàng": "BANK"}
        chosen_wallet, ok = QInputDialog.getItem(
            self, "Hoàn học phí", wallet_label, list(wallets), 0, False
        )
        if not ok:
            return
        wallet = wallets[chosen_wallet]
        invoice_status = self._ask_refund_invoice()
        if invoice_status is None:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Hoàn học phí", "Lý do hoàn:")
        if not ok:
            return
        command = ("ui-refund", enrollment.id, amount, wallet, invoice_status, reason.strip())
        key, effective_date = self._submission_keys.begin(*command)
        try:
            recorded = yield lambda: self._adjustment_service.refund(
                enrollment.id,
                amount,
                wallet,
                effective_date,
                reason=reason,
                idempotency_key=key,
                invoice_status=invoice_status,
            )
            self._submission_keys.settle(*command)
            self.enrollment_changed.emit()
            self._report_recorded(recorded, "Đã ghi hoàn học phí")
        except TuitionAdjustmentValidationError as exc:
            self._submission_keys.settle(*command)
            self._feedback.warning(str(exc), title="Chưa hoàn được", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="Chưa ghi được khoản hoàn học phí.", key="student-enrollment")

    @in_background("Đang lưu…")
    def _credit_adjustment(self, enrollment) -> None:
        if not self._require_write():
            return
        amount, ok = QInputDialog.getDouble(
            self, "Giảm học phí", "Số tiền giảm (không phải tiền thật):", 0.0, 0.01, 999999999.0, 2,
        )
        if not ok:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Giảm học phí", "Lý do giảm:")
        if not ok:
            return
        command = ("ui-credit", enrollment.id, amount, reason.strip())
        key, effective_date = self._submission_keys.begin(*command)
        try:
            recorded = yield lambda: self._adjustment_service.credit_adjustment(
                enrollment.id,
                amount,
                effective_date,
                reason=reason,
                idempotency_key=key,
            )
            self._submission_keys.settle(*command)
            self.enrollment_changed.emit()
            self._report_recorded(recorded, "Đã ghi giảm học phí")
        except TuitionAdjustmentValidationError as exc:
            self._submission_keys.settle(*command)
            self._feedback.warning(str(exc), title="Chưa giảm được", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="Chưa ghi được khoản giảm học phí.", key="student-enrollment")

    @in_background("Đang lưu…")
    def _freeze(self, enrollment) -> None:
        if not self._require_write():
            return
        first = int(enrollment.enrolled_from_session or 1)
        last = int(enrollment.enrolled_until_session or first)
        start, ok = QInputDialog.getInt(
            self,
            "Tạm dừng học phí",
            "Tạm dừng từ buổi số:",
            first,
            first,
            last,
        )
        if not ok:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Tạm dừng học phí", "Lý do:")
        if not ok:
            return
        try:
            yield lambda: self._enrollment_service.freeze(enrollment.id, start, reason)
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.success("Đã tạm dừng học phí", key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.warning(str(exc), title="Chưa tạm dừng được", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="Chưa tạm dừng được học phí.", key="student-enrollment")

    @in_background("Đang lưu…")
    def _resume(self, enrollment, freeze) -> None:
        if not self._require_write() or freeze is None:
            return
        last = int(enrollment.enrolled_until_session or freeze.start_session)
        end, ok = QInputDialog.getInt(
            self,
            "Tính lại học phí",
            "Buổi cuối cùng còn tạm dừng:",
            int(freeze.start_session),
            int(freeze.start_session),
            last,
        )
        if not ok:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Tính lại học phí", "Lý do:")
        if not ok:
            return
        try:
            yield lambda: self._enrollment_service.resume(enrollment.id, end, reason)
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.success("Đã tính lại học phí", key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.warning(str(exc), title="Chưa tính lại được", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="Chưa tính lại được học phí.", key="student-enrollment")

    @in_background("Đang ghi danh…")
    def _enroll_selected(self) -> None:
        if not self._require_write() or self._student_id is None:
            return
        class_id = self.class_combo.currentData()
        if class_id is None:
            self._feedback.info("Hãy chọn lớp trước khi ghi danh.", key="student-enrollment")
            return
        try:
            former = yield lambda: self._class_service.get_latest_restorable_enrollment(
                int(class_id), self._student_id
            )
            if former is None:
                action = "new"
            elif may_enroll_former_student():
                action = yield opening(
                    lambda: self._ask_about(former),
                    lambda: reads_before_asking(self._class_service, former),
                    title=None,
                )
            else:
                action = self._ask_about(former)
        except Exception as exc:
            self._feedback.system_error(exc, message="Chưa kiểm tra được các lần học trước ở lớp này.", key="student-enrollment")
            return
        if action == "restore":
            yield from self._restore(former)
        if action != "new":
            return
        pricing = yield opening(
            lambda: EnrollmentPricingDialog(
                self._enrollment_service, int(class_id), parent=self, student_ids=[self._student_id]
            ),
            lambda: EnrollmentPricingDialog.reads(self._enrollment_service, int(class_id), [self._student_id]),
            title="Học phí khi ghi danh", size=(480, 460),
        )
        # Terms that could not be saved are offered again as the user left them.
        while pricing.exec() == QDialog.DialogCode.Accepted:
            if not (yield from self._enroll_with(pricing, int(class_id))):
                return

    def _ask_about(self, former) -> str:
        """What to do about an earlier withdrawal: "restore", "new" or "cancel"."""
        if may_enroll_former_student():
            return ask_existing_enrollment_action(self, self._class_service, former)
        class_name = former.class_name or f"#{former.class_id}"
        self._feedback.warning(
            f"Học sinh này từng học rồi nghỉ lớp {class_name} nên chưa được ghi danh. "
            f"{FOR_MANAGER_TEXT}",
            title=FOR_MANAGER_TITLE, key="student-enrollment",
        )
        return "cancel"

    def _restore(self, former) -> Generator:
        reason = ask_restore_reason(self, self._unsaved_restore_reasons.pop(former.id, ""))
        if reason is None:
            return
        operation_id = "student-enrollment-restore"
        if not self._feedback.begin_operation(operation_id, "Đang khôi phục ghi danh…"):
            return
        try:
            yield lambda: self._class_service.restore_student(
                former.class_id, former.student_id, former.id, reason=reason
            )
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.finish_operation(operation_id)
            self._feedback.success("Đã khôi phục ghi danh", key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.warning(str(exc), title="Chưa ghi danh được", key="student-enrollment")
        except PermissionDeniedError:
            self._feedback.finish_operation(operation_id)
            self._leave_to_manager()
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            self._unsaved_restore_reasons[former.id] = reason
            self._feedback.system_error(exc, message="Chưa khôi phục được ghi danh.", key="student-enrollment")

    def _leave_to_manager(self) -> None:
        """The service refused; its text may name a permission, so it is not shown."""
        self._feedback.warning(
            "Tài khoản của bạn không có quyền ghi danh học sinh này vào lớp. Hãy nhờ quản lý xử lý.",
            title=FOR_MANAGER_TITLE, key="student-enrollment",
        )

    def _enroll_with(
        self, pricing: EnrollmentPricingDialog, class_id: int
    ) -> Generator[Any, Any, bool]:
        """Save the accepted terms; True asks to open them again."""
        operation_id = "student-enrollment-create"
        if not self._feedback.begin_operation(operation_id, "Đang ghi danh…"):
            return False
        try:
            yield lambda: self._enrollment_service.enroll(
                self._student_id, class_id, **pricing.enrollment_kwargs()
            )
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.finish_operation(operation_id)
            self._feedback.success("Đã ghi danh", key="student-enrollment")
        except (EnrollmentAlreadyActiveError, EnrollmentCapacityError, EnrollmentError) as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.warning(str(exc), title="Chưa ghi danh được", key="student-enrollment")
        except PermissionDeniedError:
            self._feedback.finish_operation(operation_id)
            self._leave_to_manager()
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.system_error(exc, message="Chưa ghi danh được học sinh.", key="student-enrollment")
            return pricing.unsaved_line.explain(exc)
        return False

    @in_background("Đang lưu…")
    def _transition(self, enrollment_id: int, action: str) -> None:
        if not self._require_write():
            return
        verb, question = (
            ("Hoàn thành khóa", "Ghi là em này đã học xong khóa?") if action == "complete"
            else ("Cho nghỉ", "Cho em này nghỉ lớp?")
        )
        dialog = ConfirmationDialog(
            verb,
            question,
            confirm_text=verb,
            dangerous=action == "withdraw",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        operation_id = f"student-enrollment-{action}-{enrollment_id}"
        if not self._feedback.begin_operation(operation_id, "Đang lưu…"):
            return
        try:
            if action == "complete":
                yield lambda: self._enrollment_service.complete(enrollment_id)
                success_text = "Đã hoàn thành khóa"
            else:
                yield lambda: self._enrollment_service.withdraw(enrollment_id)
                success_text = "Đã cho nghỉ"
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.finish_operation(operation_id)
            self._feedback.success(success_text, key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.warning(str(exc), title="Chưa ghi danh được", key="student-enrollment")
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.system_error(exc, message="Chưa cập nhật được ghi danh.", key="student-enrollment")

    def _require_write(self) -> bool:
        if self._write_enabled:
            return True
        self._feedback.warning(
            "Bấm “Bắt đầu sửa” trước khi thay đổi ghi danh.",
            title="Đang ở chế độ chỉ xem",
            key="student-enrollment-write",
        )
        return False

    def _update_action_state(self) -> None:
        has_class = self.class_combo.count() > 0 and self.class_combo.currentData() is not None
        self.class_combo.setEnabled(self._write_enabled)
        restrict(self.class_combo, "EnrollmentService.enroll")
        self.enroll_btn.setEnabled(self._write_enabled and self._student_id is not None and has_class)
        restrict(self.enroll_btn, "EnrollmentService.enroll")

    @staticmethod
    def _clear(layout) -> None:
        while layout.count():
            item = layout.takeAt(0)
            if item.widget():
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()
