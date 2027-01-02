# -*- coding: utf-8 -*-
import logging
from PySide6.QtWidgets import (
    QVBoxLayout, QFormLayout, QLabel, QMessageBox
)

from centermanager.services.expense_service import ExpenseService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import AppDialog, Button, button_row, ButtonVariant
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.finance_workspace.list_parts import expense_source_text, expense_status_text
from centermanager.ui.remote_errors import close_unloaded, shown_by_main_window
from centermanager.ui.words import EXPENSE_CATEGORIES, choice_text, money_text

logger = logging.getLogger(__name__)


class ExpenseDetailDialog(AppDialog):
    def __init__(self, expense_service: ExpenseService, expense_id: int, parent=None):
        super().__init__(parent)
        self._service = expense_service
        self._expense_id = expense_id
        self.setWindowTitle("Chi tiết khoản chi")
        self.setMinimumWidth(450)
        self.setModal(True)

        self._setup_ui()
        self._load_data()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        layout.setSpacing(SPACING["md"])

        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(SPACING["lg"])
        form.setVerticalSpacing(SPACING["sm"])

        self.category_label = QLabel()
        self.desc_label = QLabel()
        self.desc_label.setWordWrap(True)
        self.amount_label = QLabel()
        self.method_label = QLabel()
        self.incurred_date_label = QLabel()
        self.date_label = QLabel()
        self.paid_by_label = QLabel()
        self.status_label = QLabel()
        self.note_label = QLabel()
        self.note_label.setWordWrap(True)

        form.addRow("Danh mục", self.category_label)
        form.addRow("Nội dung", self.desc_label)
        form.addRow("Số tiền", self.amount_label)
        form.addRow("Nguồn chi", self.method_label)
        form.addRow("Ngày phát sinh", self.incurred_date_label)
        form.addRow("Ngày thanh toán", self.date_label)
        form.addRow("Người chi", self.paid_by_label)
        form.addRow("Trạng thái", self.status_label)
        form.addRow("Ghi chú", self.note_label)

        for row in range(form.rowCount()):
            set_role(form.itemAt(row, QFormLayout.ItemRole.LabelRole).widget(), "quiet")
        set_role(self.amount_label, "strong")
        layout.addLayout(form)

        close_btn = Button("Đóng", variant=ButtonVariant.SECONDARY, parent=self)
        close_btn.clicked.connect(self.accept)
        layout.addLayout(button_row(close_btn))

    def _load_data(self):
        try:
            exp = self._service.get_expense(self._expense_id)
            self.category_label.setText(choice_text(EXPENSE_CATEGORIES, exp.category) or "—")
            self.desc_label.setText(exp.description or "—")
            self.amount_label.setText(money_text(exp.amount, exact=True))
            self.method_label.setText(expense_source_text(exp) or "—")
            incurred = getattr(exp, "incurred_date", None) or exp.payment_date
            self.incurred_date_label.setText(incurred.strftime("%d/%m/%Y"))
            self.date_label.setText(
                exp.payment_date.strftime("%d/%m/%Y")
                if exp.status in ("Completed", "Paid") else "Chưa thanh toán"
            )
            self.paid_by_label.setText(exp.paid_by or "—")
            self.status_label.setText(expense_status_text(exp))
            self.note_label.setText(exp.note or "—")
        except Exception as exc:
            logger.exception("Load detail error")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", "Không tải được khoản chi.")
            close_unloaded(self)
