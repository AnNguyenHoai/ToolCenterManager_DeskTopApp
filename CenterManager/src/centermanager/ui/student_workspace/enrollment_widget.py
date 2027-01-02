# -*- coding: utf-8 -*-
"""Student Enrollment UI migrated to Design System V2."""
from __future__ import annotations

import re
from decimal import Decimal
from collections.abc import Generator
from typing import Any, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QVBoxLayout, QWidget,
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
from centermanager.services.enrollment_transfer_service import EnrollmentTransferError
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentValidationError
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system.feedback import ConfirmationDialog, FeedbackController
from centermanager.ui.design_system.form_detail import EditStateBanner
from centermanager.ui.design_system.foundation import (
    Badge, Button, ButtonVariant, Card, ComponentSize, Select,
)
from centermanager.ui.design_system.tokens import COLORS, FONT_WEIGHTS, SPACING, TYPOGRAPHY
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.ui.contract_renewal_dialog import ContractRenewalDialog, may_renew
from centermanager.ui.enrollment_transfer_dialog import EnrollmentTransferDialog
from centermanager.ui.edit_access import restrict
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.former_student import (
    FOR_MANAGER_TEXT, FOR_MANAGER_TITLE, ask_existing_enrollment_action, ask_restore_reason,
    may_enroll_former_student, reads_before_asking,
)
from centermanager.ui.page_loading import show_change
from centermanager.ui.save_errors import already_recorded_text
from centermanager.ui.submission_keys import SubmissionKeys

_MONEY_INPUT = re.compile(r"(\d{1,3}(,\d{3})+|\d+)(\.\d{1,2})?")


class EnrollmentWidget(QWidget):
    """Student-facing projection of the canonical Enrollment lifecycle."""

    enrollment_changed = Signal()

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
        self._build_ui()

    def set_feedback_controller(self, controller: FeedbackController) -> None:
        self._feedback = controller

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        layout.setSpacing(SPACING["lg"])
        self.edit_state_banner = EditStateBanner("readonly", parent=self)
        layout.addWidget(self.edit_state_banner)
        self.overview_section = Card(
            "Academic summary",
            "Current learning, completed classes, and enrollment history.",
            parent=self,
        )
        overview_wrap = QWidget(self.overview_section)
        self.overview_layout = QGridLayout(overview_wrap)
        self.overview_layout.setContentsMargins(0, 0, 0, 0)
        self.overview_layout.setHorizontalSpacing(SPACING["sm"])
        self.overview_layout.setVerticalSpacing(SPACING["sm"])
        self.overview_layout.setColumnStretch(0, 1)
        self.overview_layout.setColumnStretch(1, 1)
        self.overview_section.add_widget(overview_wrap)
        layout.addWidget(self.overview_section)
        action_card = Card(
            "Enroll in a class",
            "Choose an active class that the student is not currently enrolled in.",
            parent=self,
        )
        action_wrap = QWidget(action_card)
        action = QHBoxLayout(action_wrap)
        action.setContentsMargins(0, 0, 0, 0)
        action.setSpacing(SPACING["sm"])
        self.class_combo = Select([], parent=action_wrap)
        self.class_combo.setMinimumWidth(220)
        self.class_combo.setAccessibleName("Class to enroll into")
        self.class_combo.setToolTip("Select an active class to enroll into")
        self.enroll_btn = Button("Enroll in class", variant=ButtonVariant.PRIMARY, parent=action_wrap)
        self.enroll_btn.clicked.connect(self._enroll_selected)
        self.class_combo.currentIndexChanged.connect(self._update_action_state)
        action.addWidget(self.class_combo, 1)
        action.addWidget(self.enroll_btn)
        action_card.add_widget(action_wrap)
        layout.addWidget(action_card)
        self.current_section = Card("Current enrollment", parent=self)
        self.current_container = QWidget(self.current_section)
        self.current_layout = QVBoxLayout(self.current_container)
        self.current_layout.setContentsMargins(0, 0, 0, 0)
        self.current_layout.setSpacing(SPACING["sm"])
        self.current_section.add_widget(self.current_container)
        layout.addWidget(self.current_section)
        self.history_section = Card("Academic history", parent=self)
        self.history_container = QWidget(self.history_section)
        self.history_layout = QVBoxLayout(self.history_container)
        self.history_layout.setContentsMargins(0, 0, 0, 0)
        self.history_layout.setSpacing(SPACING["sm"])
        self.history_section.add_widget(self.history_container)
        layout.addWidget(self.history_section)
        layout.addStretch()

    def set_student(self, student_id: int) -> None:
        self._student_id = student_id
        self.refresh()

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self.edit_state_banner.set_state("editing" if enabled else "readonly")
        self._update_action_state()

    def refresh(self) -> None:
        self._clear(self.overview_layout)
        self._clear(self.current_layout)
        self._clear(self.history_layout)
        history, history_error = [], None
        if self._student_id is not None:
            try:
                history = self._enrollment_service.get_student_history(self._student_id)
            except Exception as exc:
                history_error = exc
        self._reload_classes(history, history_error)
        if self._student_id is None:
            self._update_action_state()
            return
        if history_error is not None:
            self._add_message(self.current_layout, "Enrollment history could not be loaded.")
            self._feedback.system_error(
                history_error,
                message="Enrollment history could not be loaded.",
                retry_action_id="student-enrollment-refresh",
                key="student-enrollment-load",
            )
            self._update_action_state()
            return
        active = [item for item in history if item.status == EnrollmentStatus.ACTIVE.value]
        completed = [item for item in history if item.status == EnrollmentStatus.COMPLETED.value]
        withdrawn = [item for item in history if item.status == EnrollmentStatus.WITHDRAWN.value]
        past = [item for item in history if item.status != EnrollmentStatus.ACTIVE.value]
        self._populate_overview(active, completed, withdrawn, history)
        if active:
            for enrollment in active:
                self.current_layout.addWidget(self._card(enrollment, current=True))
        else:
            self._add_message(self.current_layout, "No active enrollment.")
        if past:
            for enrollment in past:
                self.history_layout.addWidget(self._card(enrollment, current=False))
        else:
            self._add_message(self.history_layout, "No academic history yet.")
        self._update_action_state()

    def _populate_overview(self, active, completed, withdrawn, history) -> None:
        metrics = (("Active", len(active)), ("Completed", len(completed)), ("Withdrawn", len(withdrawn)), ("Total records", len(history)))
        for index, (label, value) in enumerate(metrics):
            metric = Card(parent=self)
            value_label = QLabel(str(value), metric)
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value_label.setStyleSheet(
                f"color: {COLORS['text_primary']}; font-size: {TYPOGRAPHY['section_title']}px; font-weight: {FONT_WEIGHTS['semibold']};"
            )
            text_label = QLabel(label, metric)
            text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            text_label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: {TYPOGRAPHY['caption']}px;")
            metric.add_widget(value_label)
            metric.add_widget(text_label)
            self.overview_layout.addWidget(metric, index // 2, index % 2)

    def _reload_classes(self, history, history_error: Optional[Exception]) -> None:
        current = self.class_combo.currentData()
        self.class_combo.blockSignals(True)
        self.class_combo.clear()
        self.class_combo.addItem("Select class", None)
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
                    self.class_combo.addItem(f"{class_obj.name} — {class_obj.course or 'No course'}", class_obj.id)
        except Exception as exc:
            self.class_combo.clear()
            self.class_combo.addItem("Classes unavailable", None)
            self._feedback.system_error(exc, message="Available classes could not be loaded.", key="student-enrollment-classes")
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
        name = QLabel(enrollment.class_name or f"Class #{enrollment.class_id}", header)
        name.setWordWrap(True)
        name.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-size: {TYPOGRAPHY['body']}px; font-weight: {FONT_WEIGHTS['semibold']};"
        )
        header_layout.addWidget(name, 1)
        header_layout.addWidget(Badge.from_status(enrollment.status, parent=header))
        records = RecordNavigator.of(self)
        if records is not None and enrollment.class_id is not None and records.can_open_class():
            open_class = Button(
                "Mở lớp", variant=ButtonVariant.GHOST, size=ComponentSize.SMALL, parent=header
            )
            open_class.clicked.connect(
                lambda _=False, class_id=enrollment.class_id: records.open_class(class_id)
            )
            header_layout.addWidget(open_class)
        card.add_widget(header)
        metadata = []
        if enrollment.course_name:
            metadata.append(f"Course: {enrollment.course_name}")
        if enrollment.teacher_name:
            metadata.append(f"Teacher: {enrollment.teacher_name}")
        if enrollment.level:
            metadata.append(f"Level: {enrollment.level}")
        withdrawn_from = getattr(enrollment, "withdrawn_from_session", None)
        if withdrawn_from is not None:
            metadata.append(f"Withdrawn effective from Session #{withdrawn_from}")
        if getattr(enrollment, "reconciled_into_enrollment_id", None) is not None:
            metadata.append(
                f"Reconciled into Enrollment #{enrollment.reconciled_into_enrollment_id}"
            )
        if metadata:
            metadata_label = QLabel(" • ".join(metadata), card)
            metadata_label.setWordWrap(True)
            card.add_widget(metadata_label)
        dates = []
        if enrollment.start_date:
            dates.append(f"Start: {enrollment.start_date.strftime('%d/%m/%Y')}")
        if enrollment.end_date:
            dates.append(f"End: {enrollment.end_date.strftime('%d/%m/%Y')}")
        if dates:
            dates_label = QLabel("   ".join(dates), card)
            dates_label.setWordWrap(True)
            card.add_widget(dates_label)
        duration = self._format_duration(enrollment.start_date, enrollment.end_date, current)
        if duration:
            duration_label = QLabel(duration, card)
            duration_label.setStyleSheet(f"color: {COLORS['text_muted']};")
            card.add_widget(duration_label)
        freezes = list(getattr(enrollment, "freezes", None) or [])
        open_freeze = next((item for item in freezes if item.is_open), None)
        if freezes:
            latest = freezes[-1]
            if open_freeze is not None:
                text = f"Tuition paused from session {open_freeze.start_session} — {open_freeze.reason}"
            else:
                text = f"Latest tuition pause: sessions {latest.start_session}–{latest.end_session}"
            pause_label = QLabel(text, card)
            pause_label.setWordWrap(True)
            pause_label.setStyleSheet(f"color: {COLORS['text_muted']};")
            card.add_widget(pause_label)
        if current:
            actions = QWidget(card)
            actions_layout = QGridLayout(actions)
            actions_layout.setContentsMargins(0, 0, 0, 0)
            actions_layout.setHorizontalSpacing(SPACING["sm"])
            actions_layout.setVerticalSpacing(SPACING["sm"])
            transfer_btn = Button("Transfer class", variant=ButtonVariant.SECONDARY, parent=actions)
            transfer_btn.setEnabled(self._write_enabled and open_freeze is None)
            restrict(
                transfer_btn,
                "EnrollmentTransferService.preview",
                "EnrollmentTransferService.transfer",
                needs=Capability.ENROLLMENT_MANAGE.value,
            )
            transfer_btn.clicked.connect(lambda _=False, item=enrollment: self._transfer(item))
            refund_btn = Button("Refund tuition", variant=ButtonVariant.SECONDARY, parent=actions)
            refund_btn.setEnabled(self._write_enabled)
            restrict(
                refund_btn,
                "TuitionAdjustmentService.preview",
                "TuitionAdjustmentService.refund",
            )
            refund_btn.clicked.connect(lambda _=False, item=enrollment: self._refund(item))
            credit_btn = Button("Tuition credit", variant=ButtonVariant.SECONDARY, parent=actions)
            credit_btn.setEnabled(self._write_enabled)
            restrict(credit_btn, "TuitionAdjustmentService.credit_adjustment")
            credit_btn.clicked.connect(lambda _=False, item=enrollment: self._credit_adjustment(item))
            freeze_btn = Button("Pause tuition", variant=ButtonVariant.SECONDARY, parent=actions)
            freeze_btn.setEnabled(self._write_enabled and open_freeze is None)
            restrict(freeze_btn, "EnrollmentService.freeze", needs=Capability.ENROLLMENT_MANAGE.value)
            freeze_btn.clicked.connect(lambda _=False, item=enrollment: self._freeze(item))
            resume_btn = Button("Resume tuition", variant=ButtonVariant.SECONDARY, parent=actions)
            resume_btn.setEnabled(self._write_enabled and open_freeze is not None)
            restrict(resume_btn, "EnrollmentService.resume", needs=Capability.ENROLLMENT_MANAGE.value)
            resume_btn.clicked.connect(lambda _=False, item=enrollment, freeze=open_freeze: self._resume(item, freeze))
            complete = Button("Complete", variant=ButtonVariant.SECONDARY, parent=actions)
            complete.setEnabled(self._write_enabled and open_freeze is None)
            restrict(complete, "EnrollmentService.complete")
            complete.clicked.connect(lambda _=False, eid=enrollment.id: self._transition(eid, "complete"))
            withdraw = Button("Withdraw", variant=ButtonVariant.DANGER, parent=actions)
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
                actions_layout.addWidget(button, index // 3, index % 3)
            for column in range(3):
                actions_layout.setColumnStretch(column, 1)
            card.add_widget(actions)
        return card

    @staticmethod
    def _format_duration(start_date, end_date, current: bool) -> str:
        if not start_date:
            return ""
        end = end_date or get_clock().today()
        days = max((end - start_date).days, 0)
        suffix = "ongoing" if current and end_date is None else "duration"
        return f"{days} day(s) {suffix}"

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
            title="Transfer student", size=(520, 480),
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        show_change(self, self.refresh)
        self.enrollment_changed.emit()
        self._feedback.success(
            "Student transferred to target class",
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
            f"Tiền thật đã thu (đã trừ các lần hoàn): {preview['cash_collected']:,.0f}",
            f"Phần giảm giá: {preview['credit_balance']:,.0f}",
            f"Học phí đã học: {preview['accrued_tuition']:,.0f}",
            f"Được hoàn tối đa: {preview['refundable_amount']:,.2f}",
        ]
        if preview["credit_reversed"] > 0:
            lines.append(
                f"Phần giảm giá bị thu hồi nếu hoàn tối đa: {preview['credit_reversed']:,.0f} "
                "(hoàn ít hơn thì thu hồi theo cùng tỉ lệ)"
            )
        return "\n".join(lines) + "\n\n"

    def _ask_refund_amount(self, available: Decimal, basis: str = "") -> Optional[Decimal]:
        """Ask until the amount is valid; None when the user cancels."""
        label = f"{basis}Số tiền hoàn (tối đa {available:,.2f}, là phần đã đóng mà chưa học):"
        text, problem = f"{available:,.2f}", ""
        while True:
            text, ok = QInputDialog.getText(
                self, "Refund tuition", problem + label, QLineEdit.EchoMode.Normal, text
            )
            if not ok:
                return None
            # Strict, because "300.000" could mean 300 or 300,000.
            if _MONEY_INPUT.fullmatch(text.strip()) is None:
                problem = "Số tiền chưa đúng. Hãy nhập như 300000 hoặc 300,000.50.\n"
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
                self, "Refund tuition",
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
            self._feedback.warning(str(exc), title="Refund unavailable", key="student-enrollment")
            return
        if available <= 0:
            self._feedback.info(
                "Ghi danh này không còn tiền thật chưa học để hoàn. "
                "Phần giảm giá không được hoàn bằng tiền."
                if preview["credit_balance"] > 0
                else "This enrollment has no refundable tuition balance.",
                key="student-enrollment",
            )
            return
        amount = self._ask_refund_amount(available, self._refund_basis(preview))
        if amount is None:
            return
        wallet_label = "Refund from wallet:"
        if preview["credit_balance"] > 0:
            try:
                chosen = yield lambda: self._adjustment_service.preview(enrollment.id, amount=amount)
            except TuitionAdjustmentValidationError as exc:
                self._feedback.warning(str(exc), title="Refund unavailable", key="student-enrollment")
                return
            wallet_label = (
                f"Hoàn {amount:,.2f} và thu hồi {chosen['credit_reversed']:,.0f} giảm giá.\n{wallet_label}"
            )
        wallet, ok = QInputDialog.getItem(self, "Refund tuition", wallet_label, ["CASH", "BANK"], 0, False)
        if not ok:
            return
        invoice_status = self._ask_refund_invoice()
        if invoice_status is None:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Refund tuition", "Refund reason:")
        if not ok:
            return
        command = ("ui-refund", enrollment.id, amount, str(wallet), invoice_status, reason.strip())
        key, effective_date = self._submission_keys.begin(*command)
        try:
            recorded = yield lambda: self._adjustment_service.refund(
                enrollment.id,
                amount,
                str(wallet),
                effective_date,
                reason=reason,
                idempotency_key=key,
                invoice_status=invoice_status,
            )
            self._submission_keys.settle(*command)
            self.enrollment_changed.emit()
            self._report_recorded(recorded, "Tuition refund recorded")
        except TuitionAdjustmentValidationError as exc:
            self._submission_keys.settle(*command)
            self._feedback.warning(str(exc), title="Refund unavailable", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="The tuition refund could not be recorded.", key="student-enrollment")

    @in_background("Đang lưu…")
    def _credit_adjustment(self, enrollment) -> None:
        if not self._require_write():
            return
        amount, ok = QInputDialog.getDouble(
            self, "Tuition credit", "Non-cash credit amount:", 0.0, 0.01, 999999999.0, 2,
        )
        if not ok:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Tuition credit", "Credit reason:")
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
            self._report_recorded(recorded, "Tuition credit recorded")
        except TuitionAdjustmentValidationError as exc:
            self._submission_keys.settle(*command)
            self._feedback.warning(str(exc), title="Tuition credit unavailable", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="The tuition credit could not be recorded.", key="student-enrollment")

    @in_background("Đang lưu…")
    def _freeze(self, enrollment) -> None:
        if not self._require_write():
            return
        first = int(enrollment.enrolled_from_session or 1)
        last = int(enrollment.enrolled_until_session or first)
        start, ok = QInputDialog.getInt(
            self,
            "Pause tuition",
            "First session to pause tuition from:",
            first,
            first,
            last,
        )
        if not ok:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Pause tuition", "Reason:")
        if not ok:
            return
        try:
            yield lambda: self._enrollment_service.freeze(enrollment.id, start, reason)
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.success("Tuition paused", key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.warning(str(exc), title="Tuition pause unavailable", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="Tuition could not be paused.", key="student-enrollment")

    @in_background("Đang lưu…")
    def _resume(self, enrollment, freeze) -> None:
        if not self._require_write() or freeze is None:
            return
        last = int(enrollment.enrolled_until_session or freeze.start_session)
        end, ok = QInputDialog.getInt(
            self,
            "Resume tuition",
            "Last session that remains paused:",
            int(freeze.start_session),
            int(freeze.start_session),
            last,
        )
        if not ok:
            return
        reason, ok = QInputDialog.getMultiLineText(self, "Resume tuition", "Resume reason:")
        if not ok:
            return
        try:
            yield lambda: self._enrollment_service.resume(enrollment.id, end, reason)
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.success("Tuition resumed", key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.warning(str(exc), title="Tuition resume unavailable", key="student-enrollment")
        except Exception as exc:
            self._feedback.system_error(exc, message="Tuition could not be resumed.", key="student-enrollment")

    @in_background("Đang ghi danh…")
    def _enroll_selected(self) -> None:
        if not self._require_write() or self._student_id is None:
            return
        class_id = self.class_combo.currentData()
        if class_id is None:
            self._feedback.info("Select a class before enrolling the student.", key="student-enrollment")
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
            self._feedback.system_error(exc, message="The earlier enrollments of this class could not be checked.", key="student-enrollment")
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
            title="Enrollment tuition terms", size=(480, 460),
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
        if not self._feedback.begin_operation(operation_id, "Restoring enrollment…"):
            return
        try:
            yield lambda: self._class_service.restore_student(
                former.class_id, former.student_id, former.id, reason=reason
            )
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.finish_operation(operation_id)
            self._feedback.success("Enrollment restored", key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.warning(str(exc), title="Enrollment unavailable", key="student-enrollment")
        except PermissionDeniedError:
            self._feedback.finish_operation(operation_id)
            self._leave_to_manager()
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            self._unsaved_restore_reasons[former.id] = reason
            self._feedback.system_error(exc, message="The enrollment could not be restored.", key="student-enrollment")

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
        if not self._feedback.begin_operation(operation_id, "Enrolling student…"):
            return False
        try:
            yield lambda: self._enrollment_service.enroll(
                self._student_id, class_id, **pricing.enrollment_kwargs()
            )
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.finish_operation(operation_id)
            self._feedback.success("Student enrolled", key="student-enrollment")
        except (EnrollmentAlreadyActiveError, EnrollmentCapacityError, EnrollmentError) as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.warning(str(exc), title="Enrollment unavailable", key="student-enrollment")
        except PermissionDeniedError:
            self._feedback.finish_operation(operation_id)
            self._leave_to_manager()
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.system_error(exc, message="The student could not be enrolled.", key="student-enrollment")
            return pricing.unsaved_line.explain(exc)
        return False

    @in_background("Đang lưu…")
    def _transition(self, enrollment_id: int, action: str) -> None:
        if not self._require_write():
            return
        verb = "Complete" if action == "complete" else "Withdraw"
        dialog = ConfirmationDialog(
            f"{verb} enrollment",
            f"{verb} this enrollment record?",
            confirm_text=verb,
            dangerous=action == "withdraw",
            parent=self,
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        operation_id = f"student-enrollment-{action}-{enrollment_id}"
        if not self._feedback.begin_operation(operation_id, f"{verb}ing enrollment…"):
            return
        try:
            if action == "complete":
                yield lambda: self._enrollment_service.complete(enrollment_id)
                success_text = "Enrollment completed"
            else:
                yield lambda: self._enrollment_service.withdraw(enrollment_id)
                success_text = "Enrollment withdrawn"
            show_change(self, self.refresh)
            self.enrollment_changed.emit()
            self._feedback.finish_operation(operation_id)
            self._feedback.success(success_text, key="student-enrollment")
        except EnrollmentError as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.warning(str(exc), title="Enrollment unavailable", key="student-enrollment")
        except Exception as exc:
            self._feedback.finish_operation(operation_id)
            self._feedback.system_error(exc, message="The enrollment could not be updated.", key="student-enrollment")

    def _require_write(self) -> bool:
        if self._write_enabled:
            return True
        self._feedback.warning(
            "Start editing before changing enrollment.",
            title="Read-only mode",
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
                item.widget().deleteLater()

    @staticmethod
    def _add_message(layout, text: str) -> None:
        label = QLabel(text)
        label.setStyleSheet(f"color: {COLORS['text_muted']}; font-size: {TYPOGRAPHY['body_small']}px;")
        layout.addWidget(label)