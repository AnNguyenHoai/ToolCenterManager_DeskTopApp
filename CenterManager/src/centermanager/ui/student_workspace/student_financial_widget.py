# -*- coding: utf-8 -*-
"""Student finance summary migrated to Design System V2.

Finance remains the owner of money. This Student workspace surface only consumes
canonical Finance read APIs and projects permission/empty/error states.
"""
from __future__ import annotations

import logging
from datetime import date
from typing import List, Optional, Tuple

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QGridLayout, QLabel, QStackedWidget, QVBoxLayout, QWidget

from centermanager.dto.outstanding_dto import StudentOutstandingSummary
from centermanager.models.income import Income
from centermanager.services.class_service import ClassService
from centermanager.services.income_service import IncomeService
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionService
from centermanager.services.student_service import StudentService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.feedback import FeedbackController
from centermanager.ui.design_system.foundation import Button, ButtonVariant, Card
from centermanager.ui.design_system.state_patterns import PermissionState
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.page_loading import Read
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import DataTable
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.edit_access import restrict
from centermanager.ui.words import amount_text, choice_text, INCOME_TYPES, money_text, wallet_text

logger = logging.getLogger(__name__)


class StudentFinancialWidget(QWidget):
    financial_updated = Signal()
    open_finance_clicked = Signal()

    def __init__(
        self,
        income_service: IncomeService,
        student_service: StudentService,
        class_service: ClassService,
        permission_service: PermissionService,
        outstanding_service: OutstandingService,
        finance_period_service,
        parent: Optional[QWidget] = None,
        feedback_controller: Optional[FeedbackController] = None,
    ) -> None:
        super().__init__(parent)
        self._income_service = income_service
        self._student_service = student_service
        self._class_service = class_service
        self._permission_service = permission_service
        self._outstanding_service = outstanding_service
        self._feedback = feedback_controller or FeedbackController(self)
        self._student_id: Optional[int] = None
        self._incomes: List[Income] = []
        self._summary: Optional[StudentOutstandingSummary] = None
        self._requested_period_start: Optional[date] = None
        self._requested_on_date: Optional[date] = None
        self._resolved_period_start: Optional[date] = None
        self._resolved_period_end: Optional[date] = None
        self._income_load_failed = False
        self._summary_load_failed = False

        self._finance_period_service = finance_period_service

        self._setup_ui()
        self._show_empty()

    def set_feedback_controller(self, controller: FeedbackController) -> None:
        self._feedback = controller

    def _setup_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.state_stack = QStackedWidget(self)
        self.permission_state = PermissionState(
            title="Không xem được học phí",
            description="Tài khoản của bạn không có quyền xem tài chính.",
            parent=self.state_stack,
        )
        self.state_stack.addWidget(self.permission_state)

        self.content = QWidget(self.state_stack)
        layout = QVBoxLayout(self.content)
        layout.setContentsMargins(0, SPACING["md"], SPACING["sm"], 0)
        layout.setSpacing(SPACING["md"])

        header = QHBoxLayout()
        self.period_label = set_role(QLabel("", self.content), "quiet")
        self.period_label.setWordWrap(True)
        header.addWidget(self.period_label, 1)
        self.open_finance_btn = Button(
            "Mở mục Tài chính", variant=ButtonVariant.SECONDARY, parent=self.content
        )
        self.open_finance_btn.clicked.connect(self.open_finance_clicked.emit)
        restrict(self.open_finance_btn, "FinanceDashboardService.get_dashboard_data")
        header.addWidget(self.open_finance_btn)
        layout.addLayout(header)

        summary_wrap = QWidget(self.content)
        summary_layout = QGridLayout(summary_wrap)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setHorizontalSpacing(SPACING["md"])
        self.total_expected_label = self._create_summary_card("Học phí đến nay")
        self.total_paid_label = self._create_summary_card("Đã đóng, gồm giảm giá")
        self.outstanding_label = self._create_summary_card("Còn nợ")
        self.status_label = self._create_summary_card("Tình trạng")
        for column, card in enumerate((
            self.total_expected_label, self.total_paid_label,
            self.outstanding_label, self.status_label,
        )):
            summary_layout.addWidget(card, 0, column)
            summary_layout.setColumnStretch(column, 1)
        layout.addWidget(summary_wrap)

        layout.addWidget(set_role(QLabel("Học phí từng lớp"), "sectionTitle"))
        self.detail_data_table = DataTable(
            [
                {"key": "class", "label": "Lớp", "sortable": True, "strong": True},
                {"key": "expected", "label": "Học phí đến nay", "sortable": True, "align": "right"},
                {"key": "paid", "label": "Đã đóng", "sortable": True, "align": "right"},
                {"key": "outstanding", "label": "Còn lại", "sortable": True, "align": "right"},
                {"key": "status", "label": "Tình trạng", "sortable": True},
            ],
            page_size=20,
            empty_title="Chưa có học phí",
            empty_message="Học phí hiện ở đây khi em được ghi danh vào lớp có học phí.",
            sort_local_data=True,
            parent=self.content,
        )
        offer_row_actions(self.detail_data_table, self._tuition_actions)
        layout.addWidget(self.detail_data_table)

        layout.addWidget(set_role(QLabel("Các lần đóng học phí"), "sectionTitle"))
        self.payment_table = DataTable(
            [
                {"key": "date", "label": "Ngày", "sortable": True},
                {"key": "class", "label": "Lớp", "sortable": True},
                {"key": "type", "label": "Loại", "sortable": True},
                {"key": "amount", "label": "Số tiền", "sortable": True, "align": "right"},
                {"key": "method", "label": "Ví", "sortable": True},
                {"key": "received_by", "label": "Người thu", "sortable": True},
            ],
            page_size=20,
            empty_title="Chưa có lần đóng nào",
            empty_message="Các khoản học phí đã thu của em sẽ hiện ở đây.",
            sort_local_data=True,
            parent=self.content,
        )
        offer_row_actions(self.payment_table, self._payment_actions)
        layout.addWidget(self.payment_table, 1)

        self.state_stack.addWidget(self.content)
        root.addWidget(self.state_stack)
        self.state_stack.setCurrentWidget(self.content)

        # Compatibility aliases retained for older tests/callers.
        self.detail_table = self.detail_data_table.table
        self.table = self.payment_table.table

    def _tuition_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None:
            return []
        shown = self.detail_data_table.row_data(row)
        actions = []
        if shown["_id"] is not None and records.can_view_finance():
            # The dialog is over the profile of this very student.
            actions.append(RowAction("Xem chi tiết học phí", lambda: records.view_tuition(
                shown["_id"], self, as_of_date=self._cutoff(), may_open_student=False
            ), main=True))
        return actions + records.class_action(shown["_class_id"])

    def _payment_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None:
            return []
        return records.income_actions(self.payment_table.row_data(row)["_id"], self)

    def _create_summary_card(self, label: str) -> Card:
        card = Card(parent=self.content)
        name = set_role(QLabel(label, card), "quiet")
        name.setWordWrap(True)
        card.add_widget(name)
        value_widget = set_role(QLabel("—", card), "sectionTitle")
        value_widget.setWordWrap(True)
        card.add_widget(value_widget)
        card._value_widget = value_widget
        return card

    def _show_empty(self) -> None:
        self.detail_data_table.set_data([], 0)
        self.payment_table.set_data([], 0)
        self.total_expected_label._value_widget.setText("—")
        self.total_paid_label._value_widget.setText("—")
        self.outstanding_label._value_widget.setText("—")
        self.status_label._value_widget.setText("—")

    def _show_data(self) -> None:
        self.state_stack.setCurrentWidget(self.content)

    def set_finance_period(
        self,
        period_start: Optional[date] = None,
        on_date: Optional[date] = None,
    ) -> None:
        self._requested_period_start = period_start
        self._requested_on_date = on_date
        if self._student_id is not None:
            self.set_student(self._student_id)

    def set_student(self, student_id: int) -> None:
        self._student_id = student_id
        if not self._can_view_finance():
            self._incomes = []
            self._summary = None
            self._resolved_period_start = None
            self._resolved_period_end = None
            self._update_period_label()
            self._show_empty()
            self.state_stack.setCurrentWidget(self.permission_state)
            return

        self.state_stack.setCurrentWidget(self.content)
        self.detail_data_table.set_loading(True)
        self.payment_table.set_loading(True)
        self._income_load_failed = False
        self._summary_load_failed = False
        # Course tuition must remain available even when the accounting
        # FinancePeriod has not been configured. The selected date is only
        # an as-of cutoff, never a new billing bucket.
        target_date = self._cutoff()
        self._resolved_period_start = None
        self._resolved_period_end = None
        self._update_period_label()
        self._load_outstanding_summary(None, target_date)
        # Student tuition is an Enrollment lifetime balance, not an
        # accounting-period movement. Keep all payment history through cutoff.
        self._load_incomes(None, target_date)
        self._update_ui()

    @staticmethod
    def _income_request(student_id: int, period_start, period_end, *, per_page: int) -> dict:
        return dict(
            student_id=student_id,
            income_type="Tuition",
            page=1,
            per_page=per_page,
            finance_period_start=period_start,
            date_from=period_start,
            date_to=period_end,
            status=Income.STATUS_ACTIVE,
            sort_by="payment_date",
            ascending=False,
        )

    @staticmethod
    def _summary_request(period_start, target_date: date) -> dict:
        return dict(
            period_start=period_start,
            on_date=target_date,
            as_of_date=target_date,
            view=OutstandingService.VIEW_COURSE_BALANCES,
        )

    def reads_for(self, student_id: int):
        """What ``set_student`` reads; all payments need to know how many there are."""
        if not self._can_view_finance():
            return
        cutoff = self._cutoff()
        _summary, payments = yield [
            Read(
                self._outstanding_service, "get_student_summary", student_id,
                **self._summary_request(None, cutoff),
            ),
            Read(
                self._income_service, "list_incomes",
                **self._income_request(student_id, None, cutoff, per_page=1),
            ),
        ]
        if payments is not None and payments[1] > 1:
            yield [Read(
                self._income_service, "list_incomes",
                **self._income_request(student_id, None, cutoff, per_page=payments[1]),
            )]

    def _can_view_finance(self) -> bool:
        try:
            allowed = bool(self._permission_service.has_permission("finance.view"))
            self.open_finance_btn.setVisible(allowed)
            return allowed
        except Exception as exc:
            logger.exception("Failed to evaluate finance data permission")
            self.open_finance_btn.setVisible(False)
            self._feedback.system_error(
                exc,
                message="Chưa kiểm tra được quyền xem tài chính.",
                key="student-finance-permission",
            )
            return False

    def _resolve_finance_period_context(self) -> Tuple[date, Optional[date], Optional[date]]:
        target_date = self._requested_on_date or self._requested_period_start or date.today()
        if self._finance_period_service is None:
            return target_date, self._requested_period_start, None
        try:
            lookup_date = self._requested_period_start or target_date
            config = self._finance_period_service.get_active_period(lookup_date)
            if config is None:
                return target_date, None, None
            period_start, period_end = self._finance_period_service.get_period_bounds(
                config.effective_from,
                lookup_date,
                config.duration_months,
            )
            return target_date, period_start, period_end
        except Exception as exc:
            logger.exception("Failed to resolve Finance period for student financial view")
            self._feedback.system_error(
                exc,
                message="Chưa xác định được kỳ tài chính.",
                key="student-finance-period",
            )
            return target_date, self._requested_period_start, None

    def _cutoff(self) -> date:
        return self._requested_on_date or self._requested_period_start or date.today()

    def _update_period_label(self) -> None:
        cutoff = self._cutoff()
        self.period_label.setText(
            f"Học phí của mọi lần ghi danh, tính đến {cutoff:%d/%m/%Y}, không chia theo kỳ."
        )

    def _load_incomes(self, period_start: Optional[date], period_end: Optional[date]) -> None:
        if self._student_id is None or not self._can_view_finance():
            self._incomes = []
            return
        try:
            first_page, total = self._income_service.list_incomes(
                **self._income_request(self._student_id, period_start, period_end, per_page=1)
            )
            if total <= 1:
                self._incomes = first_page
                return
            items, _ = self._income_service.list_incomes(
                **self._income_request(self._student_id, period_start, period_end, per_page=total)
            )
            self._incomes = items
        except Exception as exc:
            logger.exception("Failed to load incomes for student")
            self._income_load_failed = True
            self._incomes = []
            self._feedback.system_error(
                exc,
                message="Chưa tải được các lần đóng học phí.",
                key="student-finance-payments",
            )

    def _load_outstanding_summary(self, period_start: Optional[date], target_date: date) -> None:
        if self._student_id is None or not self._can_view_finance():
            self._summary = None
            return
        try:
            self._summary = self._outstanding_service.get_student_summary(
                self._student_id, **self._summary_request(period_start, target_date)
            )
        except Exception as exc:
            logger.exception("Failed to load outstanding summary")
            self._summary_load_failed = True
            self._summary = None
            self._feedback.system_error(
                exc,
                message="Chưa tải được học phí của học sinh.",
                key="student-finance-summary",
            )

    def _update_ui(self) -> None:
        self._show_data()
        if self._summary_load_failed:
            self.detail_data_table.set_error(
                "Chưa tải được học phí từng lớp.",
                title="Chưa tải được",
                retry_callback=self.refresh,
            )
        else:
            self._update_summary()
            self._update_detail_table()

        if self._income_load_failed:
            self.payment_table.set_error(
                "Chưa tải được các lần đóng học phí.",
                title="Chưa tải được",
                retry_callback=self.refresh,
            )
        else:
            self._update_payment_history()

    def _update_summary(self) -> None:
        if self._summary is None:
            self.total_expected_label._value_widget.setText("—")
            self.total_paid_label._value_widget.setText("—")
            self.outstanding_label._value_widget.setText("—")
            self.status_label._value_widget.setText("—")
            return

        self.total_paid_label._value_widget.setText(money_text(self._summary.total_paid))
        has_unconfigured = bool(self._summary.has_unconfigured_tuition)
        if has_unconfigured and self._summary.total_expected == 0:
            self.total_expected_label._value_widget.setText("—")
            self.outstanding_label._value_widget.setText("—")
            self.status_label._value_widget.setText("Chưa có học phí")
            return

        self.total_expected_label._value_widget.setText(money_text(self._summary.total_expected))
        # Never net prepaid credit from one Enrollment against another
        # Enrollment's receivable: separate course wallets are independent.
        debt = self._summary.debt_amount
        prepaid = self._summary.prepaid_amount
        self.outstanding_label._value_widget.setText(money_text(debt))
        if has_unconfigured:
            status_text = "Có lớp chưa có học phí"
        elif debt > 0 and prepaid > 0:
            status_text = f"Còn nợ, lớp khác trả trước {money_text(prepaid)}"
        elif debt > 0:
            status_text = "Còn nợ"
        elif prepaid > 0:
            status_text = f"Trả trước {money_text(prepaid)}"
        else:
            status_text = "Đã đủ"
        self.status_label._value_widget.setText(status_text)

    def _update_detail_table(self) -> None:
        rows = []
        if self._summary and self._summary.details:
            for detail in self._summary.details:
                rows.append(
                    {
                        "_id": detail.enrollment_id,
                        "_class_id": detail.class_id,
                        "_sort": {
                            "expected": detail.expected_tuition if detail.tuition_configured else None,
                            "paid": detail.paid,
                            "outstanding": detail.outstanding if detail.tuition_configured else None,
                        },
                        "class": detail.class_name,
                        "expected": amount_text(detail.expected_tuition) if detail.tuition_configured else "—",
                        "paid": amount_text(detail.paid),
                        "outstanding": self._left_text(detail),
                        "status": self._state_text(detail),
                        "_tones": {"outstanding": "state_danger"} if (
                            detail.tuition_configured and detail.debt_amount > 0
                        ) else {},
                    }
                )
        self.detail_data_table.set_data(rows, len(rows))

    @staticmethod
    def _left_text(detail) -> str:
        if not detail.tuition_configured:
            return "—"
        if detail.debt_amount > 0:
            return f"Nợ {amount_text(detail.debt_amount)}"
        return f"Trả trước {amount_text(detail.prepaid_amount)}" if detail.prepaid_amount > 0 else "0"

    @staticmethod
    def _state_text(detail) -> str:
        if not detail.tuition_configured:
            return "Chưa có học phí"
        if detail.debt_amount > 0:
            return "Còn nợ"
        return "Trả trước" if detail.prepaid_amount > 0 else "Đã đủ"

    def _update_payment_history(self) -> None:
        rows = []
        for income in self._incomes:
            rows.append(
                {
                    "_id": income.id,
                    "_sort": {
                        "date": income.payment_date,
                        "class": income.class_.name if income.class_ else None,
                        "amount": income.amount,
                        "received_by": income.received_by,
                    },
                    "date": income.payment_date.strftime("%d/%m/%Y"),
                    "class": income.class_.name if income.class_ else "—",
                    "type": choice_text(INCOME_TYPES, income.income_type),
                    "amount": amount_text(income.amount),
                    "method": wallet_text(income.payment_method),
                    "received_by": income.received_by or "—",
                }
            )
        self.payment_table.set_data(rows, len(rows))

    def refresh(self) -> None:
        if self._student_id is not None:
            self.set_student(self._student_id)

    def set_write_enabled(self, _enabled: bool) -> None:
        """Finance is read-only from the Student workspace."""
        return
