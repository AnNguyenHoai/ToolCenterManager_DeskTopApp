# -*- coding: utf-8 -*-
"""Read-only explainable tuition detail dialog."""
from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from collections.abc import Generator
from typing import Any, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QGroupBox,
    QHeaderView,
    QLabel,
    QMessageBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from centermanager.client.read_ahead import Read
from centermanager.dto.outstanding_dto import (
    BALANCE_STATE_NO_TUITION_CONFIGURED,
    BALANCE_STATE_OWED,
    BALANCE_STATE_PAID,
    BALANCE_STATE_PREPAID,
)
from centermanager.services.tuition_detail_service import (
    TuitionDetailNotFoundError,
    TuitionDetailReadModel,
    TuitionDetailService,
)
from centermanager.ui.background_action import opening
from centermanager.ui.design_system.foundation import Tabs
from centermanager.ui.design_system.tokens import COLORS, FONT_FAMILY, FONT_WEIGHTS, SPACING, TYPOGRAPHY
from centermanager.ui.page_loading import at_once
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions

logger = logging.getLogger(__name__)

ENROLLMENT_GONE_TEXT = "Ghi danh này không còn trong dữ liệu. Có thể người khác vừa xóa."


def _money(value: Optional[Decimal]) -> str:
    if value is None:
        return "Chưa cấu hình"
    return f"{value:,.0f} VND"


class TuitionDetailDialog(QDialog):
    """Render a service-owned tuition read model without recalculating money."""

    _SETTLEMENT_KIND_LABELS = {
        "PAYMENT": "Thanh toán",
        "REFUND": "Hoàn tiền",
        "CREDIT_ADJUSTMENT": "Điều chỉnh tín dụng",
        "CREDIT_REVERSAL": "Thu hồi giảm giá",
        "TRANSFER_IN": "Chuyển vào",
        "TRANSFER_OUT": "Chuyển ra",
    }

    def __init__(
        self,
        detail: TuitionDetailReadModel,
        parent: Optional[QWidget] = None,
        *,
        can_open_student: bool,
    ) -> None:
        super().__init__(parent)
        self._detail = detail
        self._can_open_student = can_open_student
        # The user closed the dialog with "Mở học sinh"; the caller opens the record.
        self.student_requested = False
        self.setWindowTitle(f"Chi tiết học phí · {detail.student_name}")
        self.resize(1040, 740)
        self._setup_ui()

    @property
    def student_id(self) -> int:
        return self._detail.student_id

    @staticmethod
    def _balance_label(detail: TuitionDetailReadModel) -> str:
        labels = {
            BALANCE_STATE_OWED: f"Còn nợ {_money(detail.debt_amount)}",
            BALANCE_STATE_PAID: "Đã thanh toán đủ",
            BALANCE_STATE_PREPAID: f"Trả trước / Dư {_money(detail.prepaid_amount)}",
            BALANCE_STATE_NO_TUITION_CONFIGURED: "Chưa cấu hình học phí",
        }
        return labels.get(detail.balance_state, detail.status)

    @staticmethod
    def _readonly_item(value) -> QTableWidgetItem:
        item = QTableWidgetItem(str(value))
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        return item

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        layout.setSpacing(SPACING["md"])

        identity = QLabel(
            f"<b>{self._detail.student_name}</b> ({self._detail.student_code}) · "
            f"{self._detail.class_name} · {self._detail.course_name or '—'} · "
            f"Enrollment #{self._detail.enrollment_id}"
        )
        identity.setTextFormat(Qt.TextFormat.RichText)
        identity.setStyleSheet(
            f"color: {COLORS['text_primary']}; font-family: {FONT_FAMILY}; "
            f"font-size: {TYPOGRAPHY['section_title']}px; font-weight: {FONT_WEIGHTS['semibold']};"
        )
        layout.addWidget(identity)

        summary_box = QGroupBox("Tóm tắt học phí")
        summary = QGridLayout(summary_box)
        contract_range = "—"
        if (
            self._detail.enrolled_from_session is not None
            and self._detail.enrolled_until_session is not None
        ):
            contract_range = (
                f"Buổi {self._detail.enrolled_from_session}–"
                f"{self._detail.enrolled_until_session}"
            )
        values = [
            ("Học phí thỏa thuận", _money(self._detail.agreed_course_fee)),
            ("Số buổi kế hoạch", self._detail.planned_sessions or "Chưa cấu hình"),
            ("Phạm vi Enrollment", contract_range),
            ("Đơn giá / buổi", _money(self._detail.unit_fee)),
            ("Giảm giá hợp đồng", _money(self._detail.contract_discount)),
            ("Đã hoàn thành", self._detail.completed_sessions),
            ("Buổi tính phí", self._detail.billable_sessions),
            ("Phát sinh gộp", _money(self._detail.gross_accrued)),
            ("Giảm giá đã ghi nhận", _money(self._detail.recognized_discount)),
            ("Học phí đã phát sinh", _money(self._detail.net_accrued)),
            ("Đã đối soát", _money(self._detail.paid)),
            ("Số dư", self._balance_label(self._detail)),
        ]
        for index, (label, value) in enumerate(values):
            row = index // 3
            column = (index % 3) * 2
            label_widget = QLabel(f"{label}:")
            value_widget = QLabel(str(value))
            if label == "Số dư":
                value_widget.setStyleSheet("font-weight: 600;")
            summary.addWidget(label_widget, row, column)
            summary.addWidget(value_widget, row, column + 1)
        layout.addWidget(summary_box)

        note = QLabel(
            f"Số liệu tại ngày {self._detail.as_of_date:%d/%m/%Y}. "
            "Học phí phát sinh theo chính sách tính phí chuẩn. Số đã đối soát là tổng có dấu "
            "của thanh toán, hoàn tiền, điều chỉnh tín dụng và tín dụng chuyển lớp thuộc Enrollment, "
            "trừ giảm giá bị thu hồi khi hoàn tiền."
        )
        note.setWordWrap(True)
        note.setStyleSheet(
            f"color: {COLORS['text_muted']}; font-size: {TYPOGRAPHY['body_small']}px;"
        )
        layout.addWidget(note)

        tabs = Tabs(self)
        tabs.addTab(self._session_tab(), "Buổi học")
        tabs.addTab(self._settlement_tab(), "Đối soát học phí")
        tabs.addTab(self._payment_tab(), "Lịch sử thanh toán")
        layout.addWidget(tabs, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        if self._can_open_student:
            open_student = buttons.addButton(
                "Mở học sinh", QDialogButtonBox.ButtonRole.ActionRole
            )
            open_student.setAutoDefault(False)  # Enter still closes the dialog.
            open_student.clicked.connect(self._request_student)
        layout.addWidget(buttons)

    def _request_student(self) -> None:
        self.student_requested = True
        self.accept()

    def _session_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        table = QTableWidget(len(self._detail.sessions), 7)
        table.setHorizontalHeaderLabels(
            ["Buổi", "Ngày", "Trạng thái", "Tiêu đề", "Tính phí", "Đóng góp", "Giải thích"]
        )
        for row, session in enumerate(self._detail.sessions):
            table.setItem(row, 0, self._readonly_item(session.session_number))
            table.setItem(row, 1, self._readonly_item(session.effective_date.strftime("%d/%m/%Y")))
            table.setItem(row, 2, self._readonly_item(session.status))
            table.setItem(row, 3, self._readonly_item(session.title))
            table.setItem(row, 4, self._readonly_item("Có" if session.billable else "Không"))
            table.setItem(row, 5, self._readonly_item(_money(session.billing_contribution)))
            table.setItem(row, 6, self._readonly_item(session.explanation))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        offer_row_actions(table, self._session_actions)
        self.session_table = table
        layout.addWidget(table)
        return widget

    def _session_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or not records.can_view_session():
            return []
        number = self._detail.sessions[row].session_number
        return [RowAction(
            "Xem buổi học",
            lambda: records.view_numbered_session(self._detail.class_id, number, self),
            main=True,
        )]

    def _settlement_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        table = QTableWidget(len(self._detail.settlement_ledger), 7)
        table.setHorizontalHeaderLabels(
            ["Ngày", "Loại", "Số tiền", "Ví", "Tham chiếu", "Enrollment liên quan", "Ghi chú"]
        )
        for row, entry in enumerate(self._detail.settlement_ledger):
            table.setItem(row, 0, self._readonly_item(entry.effective_date.strftime("%d/%m/%Y")))
            table.setItem(
                row,
                1,
                self._readonly_item(self._SETTLEMENT_KIND_LABELS.get(entry.kind, entry.kind)),
            )
            table.setItem(row, 2, self._readonly_item(_money(entry.amount)))
            table.setItem(row, 3, self._readonly_item(entry.wallet or "—"))
            table.setItem(row, 4, self._readonly_item(entry.reference))
            table.setItem(
                row,
                5,
                self._readonly_item(
                    f"#{entry.counterparty_enrollment_id}"
                    if entry.counterparty_enrollment_id is not None
                    else "—"
                ),
            )
            table.setItem(row, 6, self._readonly_item(entry.note or ""))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(table)
        if not self._detail.settlement_ledger:
            layout.addWidget(QLabel("Chưa có thành phần đối soát học phí tại ngày chốt."))
        return widget

    def _payment_tab(self) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        table = QTableWidget(len(self._detail.payments), 6)
        table.setHorizontalHeaderLabels(
            ["Ngày", "Số tiền", "Ví", "Kỳ kế toán", "Tham chiếu", "Ghi chú"]
        )
        for row, payment in enumerate(self._detail.payments):
            table.setItem(row, 0, self._readonly_item(payment.payment_date.strftime("%d/%m/%Y")))
            table.setItem(row, 1, self._readonly_item(_money(payment.amount)))
            table.setItem(row, 2, self._readonly_item(payment.wallet))
            table.setItem(
                row,
                3,
                self._readonly_item(
                    payment.finance_period_start.strftime("%d/%m/%Y")
                    if payment.finance_period_start
                    else "—"
                ),
            )
            table.setItem(row, 4, self._readonly_item(payment.accounting_reference))
            table.setItem(row, 5, self._readonly_item(payment.note or ""))
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        table.horizontalHeader().setStretchLastSection(True)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        offer_row_actions(table, self._payment_actions)
        self.payment_table = table
        layout.addWidget(table)
        if not self._detail.payments:
            layout.addWidget(QLabel("Chưa có khoản Tuition ACTIVE nào được gắn với Enrollment này."))
        return widget

    def _payment_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None:
            return []
        return records.income_actions(self._detail.payments[row].income_id, self)


def open_tuition_detail(
    service: TuitionDetailService,
    enrollment_id: int,
    parent: QWidget,
    *,
    as_of_date: Optional[date],
    can_open_student: bool,
) -> Generator[Any, Any, Optional[TuitionDetailDialog]]:
    """Show the dialog until it is closed; None if it could not be read, which is reported.

    Steps of a handler ``in_background``: ``yield from`` them.
    """
    try:
        dialog = yield opening(
            lambda: TuitionDetailDialog(
                service.get_detail(enrollment_id, as_of_date=as_of_date), parent,
                can_open_student=can_open_student,
            ),
            lambda: at_once(Read(service, "get_detail", enrollment_id, as_of_date=as_of_date)),
            title="Chi tiết học phí", size=(900, 640),
        )
        dialog.exec()
    except TuitionDetailNotFoundError:
        QMessageBox.warning(parent, "Không mở được chi tiết học phí", ENROLLMENT_GONE_TEXT)
        return None
    except Exception as exc:
        logger.exception("Tuition detail could not be shown")
        if not shown_by_main_window(exc):
            QMessageBox.critical(parent, "Lỗi", f"Không thể tải chi tiết học phí.\n{exc}")
        return None
    return dialog
