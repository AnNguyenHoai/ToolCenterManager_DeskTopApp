# -*- coding: utf-8 -*-
"""Every active payment of one student, in all finance periods, to look at (FEAT-018)."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Optional

from PySide6.QtWidgets import QDialogButtonBox, QMessageBox, QVBoxLayout, QWidget

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.client.read_ahead import Read
from centermanager.core.invoice import invoice_label
from centermanager.services.income_service import IncomeService
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.page_loading import at_once, load_rows
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.remote_errors import close_unloaded, show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable, TableDensity
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions
from centermanager.ui.words import INCOME_TYPES, amount_text, choice_text, wallet_text

logger = logging.getLogger(__name__)


class StudentPaymentsDialog(AppDialog):
    def __init__(
        self, income_service: IncomeService, student_id: int, student_name: str,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = income_service
        self._student_id = student_id
        self._incomes = []
        self._page, self._page_size = 1, 20
        self._sort_by, self._sort_ascending = "payment_date", False
        self.setWindowTitle(f"Các khoản đã thu · {student_name}")
        self.resize(900, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        self.data_table = DataTable(
            [
                {"key": "date", "label": "Ngày", "sortable": True},
                {"key": "income_type", "label": "Loại", "sortable": True},
                {"key": "class_name", "label": "Lớp"},
                {"key": "amount", "label": "Số tiền", "sortable": True, "align": "right"},
                {"key": "payment_method", "label": "Hình thức", "sortable": True},
                {"key": "invoice", "label": "Hóa đơn"},
            ],
            page_size=self._page_size, density=TableDensity.COMPACT,
            empty_title="Chưa có khoản thu nào", empty_message="", parent=self,
        )
        self.data_table.page_requested.connect(self._on_page_requested)
        self.data_table.sort_requested.connect(self._on_sort)
        offer_row_actions(self.data_table, self._row_actions)
        layout.addWidget(self.data_table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self._load()

    def page_reads(self) -> Iterator[list[Read]]:
        return at_once(Read(
            self._service, "list_incomes",
            student_id=self._student_id, page=self._page, per_page=self._page_size,
            sort_by=self._sort_by, ascending=self._sort_ascending,
        ))

    def _load(self) -> None:
        try:
            self._incomes, total = self._service.list_incomes(
                student_id=self._student_id, page=self._page, per_page=self._page_size,
                sort_by=self._sort_by, ascending=self._sort_ascending,
            )
        except Exception as exc:
            logger.exception("Payments of student %s could not be read", self._student_id)
            self._incomes = []
            show_not_loaded(self.data_table)
            if not self.isVisible():
                close_unloaded(self)
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", "Không thể tải các khoản đã thu.")
            return
        self.data_table.set_server_data(
            [{
                "_id": income.id,
                "date": income.payment_date.strftime("%d/%m/%Y"),
                "income_type": choice_text(INCOME_TYPES, income.income_type),
                "class_name": income.class_.name if income.class_ else "—",
                "amount": amount_text(income.amount, exact=True),
                "payment_method": wallet_text(income.payment_method),
                "invoice": invoice_label(income.invoice_status),
            } for income in self._incomes],
            total, page=self._page, page_size=self._page_size,
        )

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._page, self._page_size = page, page_size
        load_rows(self, self._load, self.data_table)

    def _on_sort(self, key: str, ascending: bool) -> None:
        self._sort_by = "payment_date" if key == "date" else key
        self._sort_ascending, self._page = ascending, 1
        load_rows(self, self._load, self.data_table)

    def _row_actions(self, row: int) -> list[RowAction]:
        records = RecordNavigator.of(self)
        if records is None or not 0 <= row < len(self._incomes):
            return []
        return records.income_actions(self._incomes[row].id, self)


__all__ = ["StudentPaymentsDialog"]
