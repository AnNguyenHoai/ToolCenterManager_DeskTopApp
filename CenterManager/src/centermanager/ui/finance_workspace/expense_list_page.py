# -*- coding: utf-8 -*-
"""Expense workspace with shared FinancePeriod, server paging/sort/filter and CSV export."""
from decimal import Decimal
import logging
from datetime import date
from typing import Optional

from PySide6.QtCore import QDate, QTimer, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel, QMessageBox,
    QMenu, QComboBox, QDateEdit, QFileDialog,
)

from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.services.expense_service import ExpenseService
from centermanager.ui.design_system import PrimaryButton, SecondaryButton
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page, show_change
from centermanager.ui.shared import DataTable, FilterSummaryBar, LoadingWidget, SearchToolbar, TableDensity
from centermanager.ui.shared.row_actions import RowAction, add_row_actions
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import FileTransfer
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.finance_workspace.action_state import (
    PERIOD_CLOSED_TEXT, can_mutate,
)
from centermanager.ui.finance_workspace.expense_form_dialog import ExpenseFormDialog
from centermanager.ui.finance_workspace.expense_detail_dialog import ExpenseDetailDialog
from centermanager.ui.finance_workspace.expense_reimburse_dialog import ExpenseReimburseDialog
from centermanager.platform.collaboration import CollaborationManager
from centermanager.ui.background_action import in_background, opening

logger = logging.getLogger(__name__)


class ExpenseListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.FINANCE})

    expense_selected = Signal(int)

    def __init__(self, expense_service: ExpenseService, collaboration_manager: CollaborationManager,
                 notification_service=None, parent: Optional[QWidget] = None,
                 attachment_service=None) -> None:
        super().__init__(parent)
        self._service = expense_service
        self._attachment_service = attachment_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._expenses = []
        self._total_rows = 0
        self._filtered_amount = Decimal("0")
        self._realized_amount = Decimal("0")
        self._current_page = 1
        self._page_size = 20
        self._sort_by = "payment_date"
        self._sort_ascending = False
        self._write_enabled = False
        self._period_closed = False
        self._target_date = get_clock().today()
        self._period_start: Optional[date] = None
        self._period_end: Optional[date] = None
        self._period_configured = None
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        toolbar = QWidget()
        toolbar.setStyleSheet(
            f"background: {COLORS['surface_page']}; padding: {SPACING['sm']}px {SPACING['md']}px; "
            f"border-bottom: 1px solid {COLORS['border_default']};"
        )
        toolbar_layout = QVBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)

        top_row = QHBoxLayout()
        self.search_bar = SearchToolbar(placeholder="Tìm kiếm theo nội dung, người chi, ghi chú...")
        self.search_bar.search_changed.connect(self._schedule_search)
        top_row.addWidget(self.search_bar)
        self.refresh_btn = SecondaryButton("Làm mới")
        self.refresh_btn.clicked.connect(lambda: refresh_page(self))
        top_row.addWidget(self.refresh_btn)
        self.export_btn = SecondaryButton("Xuất CSV")
        self.export_btn.clicked.connect(self._export_csv)
        self.zip_export_btn = SecondaryButton("Xuất ZIP + chứng từ")
        self.zip_export_btn.clicked.connect(self._export_zip)
        restrict(self.export_btn, "ExpenseService.export_expenses_csv_text")
        # The ZIP has an endpoint of its own, so no RPC method stands for it.
        restrict(self.zip_export_btn, capability=Capability.FINANCE_VIEW)
        top_row.addWidget(self.export_btn)
        top_row.addWidget(self.zip_export_btn)
        self.reimburse_btn = SecondaryButton("Hoàn trả khoản đã chọn")
        self.reimburse_btn.clicked.connect(self._reimburse_selected)
        top_row.addWidget(self.reimburse_btn)
        self.add_btn = PrimaryButton("Thêm chi phí")
        self.add_btn.clicked.connect(self._show_add_dialog)
        top_row.addWidget(self.add_btn)
        toolbar_layout.addLayout(top_row)

        filters = QHBoxLayout()
        self.category_combo = QComboBox()
        self.category_combo.addItem("Tất cả danh mục", "")
        for value in ["Teacher Salary", "Office Rent", "Electricity", "Water", "Internet", "Equipment", "Marketing", "Office Supply", "Maintenance", "Transportation", "Other"]:
            self.category_combo.addItem(value, value)
        self.category_combo.currentIndexChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Danh mục:")); filters.addWidget(self.category_combo)

        self.method_combo = QComboBox()
        self.method_combo.addItem("Tất cả nguồn chi", "")
        self.method_combo.addItem("CASH CÔNG TY", "CASH")
        self.method_combo.addItem("BANK CÔNG TY", "BANK")
        self.method_combo.addItem("TK CÁ NHÂN (chưa hoàn trả)", "PERSONAL")
        self.method_combo.currentIndexChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Nguồn chi:")); filters.addWidget(self.method_combo)

        self.status_combo = QComboBox()
        self.status_combo.addItem("Tất cả trạng thái", "")
        self.status_combo.addItem("ĐÃ CHI / ĐÃ HOÀN TRẢ", "Completed")
        self.status_combo.addItem("CHƯA HOÀN TRẢ", "Pending")
        self.status_combo.currentIndexChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Trạng thái:")); filters.addWidget(self.status_combo)

        self.date_from = QDateEdit(); self.date_from.setCalendarPopup(True); self.date_from.setDisplayFormat("dd/MM/yyyy")
        self.date_from.setDate(QDate.currentDate().addDays(-30)); self.date_from.dateChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Từ:")); filters.addWidget(self.date_from)
        self.date_to = QDateEdit(); self.date_to.setCalendarPopup(True); self.date_to.setDisplayFormat("dd/MM/yyyy")
        self.date_to.setDate(QDate.currentDate()); self.date_to.dateChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Đến:")); filters.addWidget(self.date_to)
        filters.addStretch()
        clear_btn = QPushButton("Xóa bộ lọc"); clear_btn.clicked.connect(self._clear_filters); filters.addWidget(clear_btn)
        toolbar_layout.addLayout(filters)
        self.transfer = FileTransfer(self, title="Chứng từ")
        self.transfer.busy_changed.connect(
            lambda busy: self.zip_export_btn.setEnabled(not busy)
        )
        toolbar_layout.addWidget(self.transfer)
        layout.addWidget(toolbar)

        columns = [
            {"key": "incurred_date", "label": "Ngày phát sinh", "sortable": False},
            {"key": "payment_date", "label": "Ngày thanh toán", "sortable": True},
            {"key": "category", "label": "Danh mục", "sortable": True},
            {"key": "description", "label": "Nội dung", "sortable": True},
            {"key": "amount", "label": "Số tiền", "sortable": True},
            {"key": "payment_method", "label": "Nguồn chi", "sortable": True},
            {"key": "paid_by", "label": "Người chi", "sortable": True},
            {"key": "status", "label": "Trạng thái", "sortable": True},
        ]
        self.data_table = DataTable(columns, page_size=self._page_size, density=TableDensity.COMPACT)
        self.data_table.selection_changed.connect(self._on_expense_selection_changed)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        layout.addWidget(self.data_table)
        self.summary_bar = FilterSummaryBar(
            amount_label="Tổng giá trị chi theo bộ lọc:",
            parent=self,
        )
        layout.addWidget(self.summary_bar)
        # BUG-003: separate the cash-flow total (same definition as the
        # Dashboard "Paid Expense") from rows not yet counted as outflow.
        self.cashflow_label = QLabel(self)
        self.cashflow_label.setWordWrap(True)
        self.cashflow_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; "
            f"padding: 0 {SPACING['md']}px {SPACING['sm']}px {SPACING['md']}px;"
        )
        layout.addWidget(self.cashflow_label)
        self.loading = LoadingWidget(); self.loading.setVisible(False); layout.addWidget(self.loading)
        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(300)
        self._search_debounce.timeout.connect(self._apply_debounced_search)
        self._apply_action_state()

    def _notify(self, message: str, level: str = "warning") -> None:
        if self._notification_service is not None and hasattr(self._notification_service, "notify"):
            self._notification_service.notify(message, level)
        else:
            logger.warning("Finance notification fallback: %s", message)

    @staticmethod
    def _to_qdate(value: date) -> QDate:
        return QDate(value.year, value.month, value.day)

    def _reset_date_filters_to_period(self) -> None:
        if self._period_start is None or self._period_end is None:
            return
        for widget, value in ((self.date_from, self._period_start), (self.date_to, self._period_end)):
            previous = widget.blockSignals(True); widget.setDate(self._to_qdate(value)); widget.blockSignals(previous)

    def _take_scope(self, target_date=None, period_start=None, period_end=None,
                    period_configured=None, period_closed=None, **_kwargs) -> None:
        if target_date is not None:
            self._target_date = target_date
        period_changed = period_start is not None and period_end is not None and (
            period_start != self._period_start or period_end != self._period_end
        )
        if period_configured is not None:
            self._period_configured = period_configured
        if period_closed is not None:
            self._period_closed = bool(period_closed)
        if period_start is not None and period_end is not None:
            self._period_start, self._period_end = period_start, period_end
            if period_changed:
                self._reset_date_filters_to_period(); self._current_page = 1
        elif period_configured is False:
            self._period_start = None; self._period_end = None; self._period_closed = False; self._current_page = 1

    def page_reads(self, **scope):
        self._take_scope(**scope)
        kwargs = self._filter_kwargs()
        if self._period_configured is False or kwargs["date_from"] > kwargs["date_to"]:
            return
        reads = [
            Read(self._service, "list_expenses", **self._page_request(kwargs)),
            Read(
                self._service, "sum_expenses", **kwargs,
                finance_period_start=self._period_start,
            ),
        ]
        if kwargs["status"] != "Pending":
            reads.append(Read(self._service, "sum_expenses", **self._realized_request(kwargs)))
        yield reads

    def refresh(self, *_args, **scope) -> None:
        self._take_scope(**scope)
        self._apply_action_state()
        self.loading.setVisible(True)
        try:
            self._load_page()
        except Exception as exc:
            logger.exception("Failed to refresh Expense Workspace")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", str(exc))
        finally:
            self.loading.setVisible(False)

    def _default_transaction_date(self) -> date:
        today = get_clock().today()
        if self._period_start is None or self._period_end is None:
            return self._target_date or today
        if self._period_start <= today <= self._period_end:
            return today
        if self._period_start <= self._target_date <= self._period_end:
            return self._target_date
        return self._period_start

    def _effective_date_bounds(self):
        user_from, user_to = self.date_from.date().toPython(), self.date_to.date().toPython()
        if self._period_start is None or self._period_end is None:
            return user_from, user_to
        return max(user_from, self._period_start), min(user_to, self._period_end)

    def _filter_kwargs(self) -> dict:
        date_from, date_to = self._effective_date_bounds()
        return {
            "category": self.category_combo.currentData() or None,
            "payment_method": self.method_combo.currentData() or None,
            "status": self.status_combo.currentData() or None,
            "date_from": date_from,
            "date_to": date_to,
            "search_text": self.search_bar.text().strip() or None,
        }

    def _schedule_search(self, _text: str) -> None:
        self._search_debounce.start()

    def _apply_debounced_search(self) -> None:
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _filters_changed(self, *_args) -> None:
        self._search_debounce.stop()
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _apply_filters(self) -> None:
        self._filters_changed()

    def _page_request(self, filters: dict) -> dict:
        return dict(
            filters, finance_period_start=self._period_start, page=self._current_page,
            per_page=self._page_size, sort_by=self._sort_by, ascending=self._sort_ascending,
        )

    def _realized_request(self, filters: dict) -> dict:
        return dict(
            filters, status=None, finance_period_start=self._period_start, realized_only=True
        )

    def _load_page(self) -> bool:
        """Read the page; False if the main window reports why it could not be read."""
        try:
            self._read_page()
        except Exception as exc:
            if not shown_by_main_window(exc):
                raise
            self.show_not_loaded()
            return False
        return True

    def _read_page(self) -> None:
        if self._period_configured is False:
            self._expenses = []; self._total_rows = 0; self._filtered_amount = Decimal("0"); self._realized_amount = Decimal("0"); self._populate_table(); return
        kwargs = self._filter_kwargs()
        if kwargs["date_from"] > kwargs["date_to"]:
            self._expenses = []; self._total_rows = 0; self._filtered_amount = Decimal("0"); self._realized_amount = Decimal("0"); self._populate_table(); return
        items, total = self._service.list_expenses(**self._page_request(kwargs))
        max_page = max(1, (total + self._page_size - 1) // self._page_size)
        if self._current_page > max_page:
            self._current_page = max_page
            items, total = self._service.list_expenses(**self._page_request(kwargs))
        self._expenses, self._total_rows = items, total
        self._filtered_amount = self._service.sum_expenses(
            **kwargs,
            finance_period_start=self._period_start,
        )
        if kwargs.get("status") == "Pending":
            self._realized_amount = Decimal("0")
        else:
            self._realized_amount = self._service.sum_expenses(**self._realized_request(kwargs))
        self._populate_table()

    def show_not_loaded(self) -> None:
        self._expenses = []
        self._total_rows = 0
        show_not_loaded(self.data_table)
        self.summary_bar.set_unknown()
        self.cashflow_label.setText("")

    def _populate_table(self) -> None:
        data = [{
            "_id": exp.id,
            "incurred_date": (exp.incurred_date or exp.payment_date).strftime("%d/%m/%Y"),
            "payment_date": (exp.payment_date.strftime("%d/%m/%Y")
                             if exp.status in ("Completed", "Paid") else "-"),
            "category": exp.category,
            "description": (exp.description or "")[:50] + ("..." if len(exp.description or "") > 50 else ""),
            "amount": f"{exp.amount:,.0f}", "payment_method": self._wallet_label(exp),
            "paid_by": exp.paid_by or "-", "status": self._status_label(exp),
        } for exp in self._expenses]
        self.data_table.set_server_data(data, self._total_rows, page=self._current_page, page_size=self._page_size)
        self.summary_bar.set_summary(self._total_rows, self._filtered_amount)
        not_counted = max((self._filtered_amount or Decimal("0")) - (self._realized_amount or Decimal("0")), Decimal("0"))
        self.cashflow_label.setText(
            f"Đã chi – tính vào dòng tiền (khớp Dashboard): {(self._realized_amount or Decimal('0')):,.0f} VND · "
            f"Chưa tính vào dòng tiền (TK cá nhân chờ hoàn trả / khoản cũ cần xem lại): {not_counted:,.0f} VND"
        )

    @staticmethod
    def _is_personal_pending(exp) -> bool:
        return getattr(exp, "funding_source", None) == "PERSONAL" and exp.status == "Pending"

    @staticmethod
    def _wallet_label(exp) -> str:
        method = exp.payment_method
        if ExpenseService.is_personal_method(method):
            return "TK CÁ NHÂN"
        label = {"CASH": "CASH CÔNG TY", "BANK": "BANK CÔNG TY"}.get(method, method)
        if getattr(exp, "funding_source", None) == "PERSONAL":
            return f"{label} (hoàn trả)"
        return label

    @staticmethod
    def _status_label(exp) -> str:
        funding = getattr(exp, "funding_source", None)
        if funding == "PERSONAL":
            return "CHƯA HOÀN TRẢ" if exp.status == "Pending" else "ĐÃ HOÀN TRẢ"
        if funding == "COMPANY":
            return "ĐÃ CHI"
        return exp.status

    def _on_expense_selection_changed(self, rows: list) -> None:
        """Keep one-click repayment available only for one pending personal advance."""
        selected = [self._expenses[row] for row in rows if 0 <= row < len(self._expenses)]
        enabled = (
            len(selected) == 1 and self._is_personal_pending(selected[0])
            and self._can_reimburse()
        )
        self.reimburse_btn.setEnabled(enabled)
        restrict(self.reimburse_btn, "ExpenseService.reimburse_expense")

    def _reimburse_selected(self) -> None:
        selected = self.data_table.table.selectionModel().selectedRows()
        if len(selected) != 1:
            return
        row = selected[0].row()
        if 0 <= row < len(self._expenses):
            expense = self._expenses[row]
            if self._is_personal_pending(expense):
                self._show_reimburse_dialog(expense)

    def _can_reimburse(self) -> bool:
        # Finance period of the reimbursement is checked by the service using
        # the dialog's actual payment date, not by the viewed/old expense period.
        return can_mutate(
            write_enabled=self._write_enabled,
            capability=Capability.FINANCE_EXPENSE_UPDATE,
            domain_allowed=True,
        )

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._current_page, self._page_size = page, page_size
        load_rows(self, self._load_page, self.data_table)

    def _on_search(self, _text: str) -> None:
        self._filters_changed()

    def _on_sort(self, key: str, ascending: bool) -> None:
        if key not in {"payment_date", "category", "description", "amount", "payment_method", "paid_by", "status"}:
            return
        self._sort_by, self._sort_ascending, self._current_page = key, ascending, 1
        load_rows(self, self._load_page, self.data_table)

    def _export_zip(self) -> None:
        if self._period_configured is False:
            self._notify("Finance period is not configured.")
            return
        filters = dict(
            **self._filter_kwargs(), finance_period_start=self._period_start,
            sort_by=self._sort_by, ascending=self._sort_ascending,
        )
        if server_mode():
            self.transfer.export("Xuất chi phí kèm chứng từ", "expenses_vouchers.zip", lambda path: (
                self._service.export_expenses_zip(path, **filters)
            ))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất chi phí kèm chứng từ", "expenses_vouchers.zip", "ZIP Files (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            count = self._service.export_expenses_zip(path, **filters)
            self._notify(f"Đã xuất {count} khoản chi và chứng từ.", "success")
        except Exception as exc:
            logger.exception("Expense voucher ZIP export failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi xuất chứng từ", str(exc))

    @in_background("Đang xuất…")
    def _export_csv(self) -> None:
        if self._period_configured is False:
            self._notify("Finance period is not configured.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Xuất chi phí", "expenses.csv", "CSV Files (*.csv)")
        if not path:
            return
        try:
            count = yield lambda: self._service.export_expenses_csv(
                path, **self._filter_kwargs(), finance_period_start=self._period_start,
                sort_by=self._sort_by, ascending=self._sort_ascending,
            )
            self._notify(f"Đã xuất {count} khoản chi.", "success")
        except Exception as exc:
            logger.exception("Expense CSV export failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi xuất CSV", str(exc))

    def _on_row_double_clicked(self, row: int) -> None:
        if 0 <= row < len(self._expenses): self._show_detail_dialog(self._expenses[row].id)

    def _can(self, capability) -> bool:
        return can_mutate(
            write_enabled=self._write_enabled,
            capability=capability,
            domain_allowed=not self._period_closed,
        )

    def _restrict(self, control, *methods: str) -> None:
        restrict(
            control, *methods, unavailable=PERIOD_CLOSED_TEXT if self._period_closed else ""
        )

    def _on_context_menu(self, pos, row: int) -> None:
        if row < 0 or row >= len(self._expenses): return
        exp = self._expenses[row]; menu = QMenu(self)
        add_row_actions(menu, [RowAction("Xem", lambda: self._show_detail_dialog(exp.id), main=True)])
        edit_action = menu.addAction("Sửa", lambda: self._show_edit_dialog(exp.id)); edit_action.setEnabled(self._can(Capability.FINANCE_EXPENSE_UPDATE))
        self._restrict(edit_action, "ExpenseService.get_expense", "ExpenseService.update_expense")
        delete_action = menu.addAction("Xóa", lambda: self._delete_expense(exp.id)); delete_action.setEnabled(self._can(Capability.FINANCE_EXPENSE_DELETE))
        self._restrict(delete_action, "ExpenseService.delete_expense")
        if self._attachment_service is not None:
            menu.addAction("Chứng từ…", lambda: self._show_voucher_dialog(exp.id))
        if self._is_personal_pending(exp):
            reimburse_action = menu.addAction("Hoàn trả…", lambda: self._show_reimburse_dialog(exp))
            reimburse_action.setEnabled(self._can_reimburse())
            restrict(reimburse_action, "ExpenseService.reimburse_expense")
        menu.exec(pos)

    def _can_attach_voucher(self) -> bool:
        # D-009: vouchers may be added even in settled periods; they never
        # change an amount. WRITE mode and an expense capability still apply.
        return any(
            can_mutate(write_enabled=self._write_enabled, capability=capability, domain_allowed=True)
            for capability in (Capability.FINANCE_EXPENSE_CREATE, Capability.FINANCE_EXPENSE_UPDATE)
        )

    @in_background()
    def _show_voucher_dialog(self, expense_id: int) -> None:
        from centermanager.ui.finance_workspace.voucher_attachment_widget import VoucherAttachmentDialog
        can_modify = self._can_attach_voucher()
        if can_modify and self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            can_modify = False
        (yield opening(
            lambda: VoucherAttachmentDialog(
                self._attachment_service, "EXPENSE", expense_id,
                title="Chứng từ khoản chi", can_modify=can_modify, parent=self,
            ),
            lambda: at_once(Read(self._attachment_service, "list_attachments", "EXPENSE", expense_id)),
            title="Chứng từ khoản chi", size=(460, 260),
        )).exec()

    def _show_reimburse_dialog(self, exp) -> None:
        if not self._can_reimburse():
            self._notify("Cần quyền sửa chi phí và phiên WRITE để hoàn trả.")
            return
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify("Cần lấy quyền WRITE trước khi hoàn trả.")
            return
        dialog = ExpenseReimburseDialog(
            self._service,
            exp.id,
            amount=exp.amount,
            incurred_date=getattr(exp, "incurred_date", None) or exp.payment_date,
            parent=self,
        )
        if dialog.exec() == ExpenseReimburseDialog.DialogCode.Accepted:
            show_change(self, self.refresh)

    def _ensure_action(self, capability, action: str) -> bool:
        if not self._can(capability):
            self._notify(
                f"Cannot {action} expense: WRITE mode, capability, and an open Finance period are required."
            )
            return False
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify(f"You must be in WRITE mode to {action} expense.")
            return False
        return True

    def _show_add_dialog(self) -> None:
        if not self._ensure_action(Capability.FINANCE_EXPENSE_CREATE, "add"):
            return
        dialog = ExpenseFormDialog(
            self._service,
            initial_payment_date=self._default_transaction_date(),
            parent=self,
            attachment_service=self._attachment_service,
        )
        if dialog.exec() == ExpenseFormDialog.DialogCode.Accepted:
            self._current_page = 1
            show_change(self, self.refresh)

    @in_background()
    def _show_edit_dialog(self, expense_id: int) -> None:
        if not self._ensure_action(Capability.FINANCE_EXPENSE_UPDATE, "edit"):
            return
        dialog = yield opening(
            lambda: ExpenseFormDialog(
                self._service, expense_id=expense_id, parent=self,
                attachment_service=self._attachment_service,
            ),
            lambda: ExpenseFormDialog.reads(self._service, self._attachment_service, expense_id),
            title="Edit Expense", size=(480, 600),
        )
        if dialog.exec() == ExpenseFormDialog.DialogCode.Accepted: show_change(self, self.refresh)

    @in_background()
    def _show_detail_dialog(self, expense_id: int) -> None:
        (yield opening(
            lambda: ExpenseDetailDialog(self._service, expense_id, parent=self),
            lambda: at_once(Read(self._service, "get_expense", expense_id)),
            title="Expense Detail", size=(450, 380),
        )).exec()

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_expense(self, expense_id: int) -> None:
        if not self._ensure_action(Capability.FINANCE_EXPENSE_DELETE, "delete"):
            return
        if QMessageBox.question(self, "Xác nhận xóa", "Bạn có chắc muốn xóa chi phí này?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._service.delete_expense(expense_id)
                show_change(self, self.refresh)
            except Exception as exc:
                logger.exception("Delete expense failed")
                if not shown_by_main_window(exc):
                    QMessageBox.critical(self, "Lỗi", str(exc))

    def _clear_filters(self) -> None:
        self._search_debounce.stop()
        self.search_bar.blockSignals(True)
        self.category_combo.blockSignals(True)
        self.method_combo.blockSignals(True)
        self.status_combo.blockSignals(True)
        self.date_from.blockSignals(True)
        self.date_to.blockSignals(True)
        try:
            self.search_bar.clear()
            self.category_combo.setCurrentIndex(0)
            self.method_combo.setCurrentIndex(0)
            self.status_combo.setCurrentIndex(0)
            if self._period_start is not None and self._period_end is not None:
                self.date_from.setDate(self._to_qdate(self._period_start))
                self.date_to.setDate(self._to_qdate(self._period_end))
            else:
                self.date_from.setDate(QDate.currentDate().addDays(-30))
                self.date_to.setDate(QDate.currentDate())
        finally:
            self.search_bar.blockSignals(False)
            self.category_combo.blockSignals(False)
            self.method_combo.blockSignals(False)
            self.status_combo.blockSignals(False)
            self.date_from.blockSignals(False)
            self.date_to.blockSignals(False)
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _apply_action_state(self) -> None:
        self.add_btn.setEnabled(self._can(Capability.FINANCE_EXPENSE_CREATE))
        self._restrict(self.add_btn, "ExpenseService.create_expense")
        self._on_expense_selection_changed(self.data_table.selected_data_indices())

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._apply_action_state()
