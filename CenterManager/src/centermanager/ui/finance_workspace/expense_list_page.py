# -*- coding: utf-8 -*-
"""Expense workspace with shared FinancePeriod, server paging/sort/filter and CSV export."""
from decimal import Decimal
import logging
from datetime import date
from typing import Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QMessageBox,
    QMenu, QFileDialog,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.services.expense_service import ExpenseService
from centermanager.ui.design_system import PrimaryButton, SecondaryButton
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.flow import FlowRow
from centermanager.ui.design_system.page import HeadBar, MoreButton
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.finance_workspace.list_parts import choice_box, clear_button, DateRange, expense_source_text, expense_status_text, FinanceSearch, PERSONAL_ACCOUNT
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page, show_change
from centermanager.ui.shared import DataTable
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
from centermanager.ui.words import amount_text, choice_text, EXPENSE_CATEGORIES, money_text, WALLETS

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
        layout.setSpacing(SPACING["md"])

        self.head_bar = HeadBar()
        self.files_btn = self.head_bar.add(MoreButton("Xuất file"))
        self.files_btn.setToolTip("Xuất các khoản chi đang lọc")
        self.export_action = self.files_btn.add("Danh sách (CSV)", self._export_csv)
        self.zip_export_action = self.files_btn.add("Danh sách và chứng từ (ZIP)", self._export_zip)
        restrict(self.export_action, "ExpenseService.export_expenses_csv_text")
        # The ZIP has an endpoint of its own, so no RPC method stands for it.
        restrict(self.zip_export_action, capability=Capability.FINANCE_VIEW)
        self.reimburse_btn = self.head_bar.add(SecondaryButton("Hoàn trả"))
        self.reimburse_btn.setToolTip("Hoàn trả khoản chi đang chọn trong bảng")
        self.reimburse_btn.clicked.connect(self._reimburse_selected)
        self.add_btn = self.head_bar.add(PrimaryButton("Ghi khoản chi"))
        self.add_btn.clicked.connect(self._show_add_dialog)
        self.refresh_action = self.head_bar.more.add("Tải lại", lambda: refresh_page(self))

        filters = FlowRow(self)
        self.search_bar = filters.add(FinanceSearch("Tìm theo nội dung, người chi, ghi chú", self))
        self.search_bar.search_changed.connect(self._schedule_search)
        changed = self._filters_changed
        self.category_combo = filters.add(choice_box(
            "Danh mục", [("Mọi danh mục", ""), *EXPENSE_CATEGORIES], changed, self
        ))
        self.method_combo = filters.add(choice_box("Nguồn chi", [
            ("Mọi nguồn chi", ""), *WALLETS, (f"{PERSONAL_ACCOUNT}, chưa hoàn trả", "PERSONAL"),
        ], changed, self))
        self.status_combo = filters.add(choice_box("Trạng thái", [
            ("Mọi trạng thái", ""), ("Đã chi hoặc đã hoàn trả", "Completed"),
            ("Chưa hoàn trả", "Pending"),
        ], changed, self))
        self.days = filters.add(DateRange(changed, self))
        self.date_from, self.date_to = self.days.first, self.days.last
        self.clear_btn = filters.add(clear_button(self._clear_filters, self))
        layout.addWidget(filters)

        self.transfer = FileTransfer(self, title="Chứng từ")
        self.transfer.busy_changed.connect(
            lambda busy: self.zip_export_action.setEnabled(not busy)
        )
        layout.addWidget(self.transfer)

        self.data_table = DataTable([
            {"key": "incurred_date", "label": "Ngày phát sinh", "sortable": False},
            {"key": "payment_date", "label": "Ngày chi", "sortable": True},
            {"key": "category", "label": "Danh mục", "sortable": True},
            {"key": "description", "label": "Nội dung", "sortable": True, "strong": True},
            {"key": "amount", "label": "Số tiền", "sortable": True, "align": "right"},
            {"key": "payment_method", "label": "Nguồn chi", "sortable": True},
            {"key": "paid_by", "label": "Người chi", "sortable": True},
            {"key": "status", "label": "Trạng thái", "sortable": True},
        ], page_size=self._page_size, empty_title="Không có khoản chi nào")
        self.data_table.selection_changed.connect(self._on_expense_selection_changed)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        layout.addWidget(self.data_table, 1)
        # BUG-003: separate the cash-flow total (same definition as the overview)
        # from rows not yet counted as outflow.
        self.cashflow_label = set_role(QLabel(self), "quiet")
        self.cashflow_label.setWordWrap(True)
        layout.addWidget(self.cashflow_label)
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

    def _reset_date_filters_to_period(self) -> None:
        if self._period_start is not None and self._period_end is not None:
            self.days.reset(self._period_start, self._period_end)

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
        try:
            self._load_page()
        except Exception as exc:
            logger.exception("Failed to refresh Expense Workspace")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", str(exc))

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
        self.data_table.set_totals(None)
        show_not_loaded(self.data_table)
        self.cashflow_label.setText("")

    def _populate_table(self) -> None:
        data = [{
            "_id": exp.id,
            "incurred_date": (exp.incurred_date or exp.payment_date).strftime("%d/%m/%Y"),
            "payment_date": (exp.payment_date.strftime("%d/%m/%Y")
                             if exp.status in ("Completed", "Paid") else "—"),
            "category": choice_text(EXPENSE_CATEGORIES, exp.category),
            "description": (exp.description or "")[:50] + ("..." if len(exp.description or "") > 50 else ""),
            "amount": amount_text(exp.amount, exact=True), "payment_method": expense_source_text(exp),
            "paid_by": exp.paid_by or "—", "status": self._status_label(exp),
            "_tones": {"status": "state_warning"} if self._is_personal_pending(exp) else {},
        } for exp in self._expenses]
        self.data_table.set_server_data(data, self._total_rows, page=self._current_page, page_size=self._page_size)
        filtered = self._filtered_amount or Decimal("0")
        realized = self._realized_amount or Decimal("0")
        self.data_table.set_totals({
            "incurred_date": "Tổng", "payment_date": f"{self._total_rows} khoản",
            "amount": amount_text(filtered, exact=True),
        })
        text = f"Đã chi, tính vào dòng tiền: {money_text(realized, exact=True)}"
        if filtered > realized:
            text += (
                f" · Chưa tính vào dòng tiền: {money_text(filtered - realized, exact=True)} "
                "(tài khoản cá nhân chờ hoàn trả hoặc khoản cũ cần xem lại)"
            )
        self.cashflow_label.setText(text)

    @staticmethod
    def _is_personal_pending(exp) -> bool:
        return getattr(exp, "funding_source", None) == "PERSONAL" and exp.status == "Pending"

    @staticmethod
    def _status_label(exp) -> str:
        return expense_status_text(exp)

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
            self._notify("Chưa cấu hình kỳ tài chính.")
            return
        filters = dict(
            **self._filter_kwargs(), finance_period_start=self._period_start,
            sort_by=self._sort_by, ascending=self._sort_ascending,
        )
        if server_mode():
            self.transfer.export("Xuất khoản chi kèm chứng từ", "expenses_vouchers.zip", lambda path: (
                self._service.export_expenses_zip(path, **filters)
            ))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất khoản chi kèm chứng từ", "expenses_vouchers.zip", "Tệp ZIP (*.zip)")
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
            self._notify("Chưa cấu hình kỳ tài chính.")
            return
        path, _ = QFileDialog.getSaveFileName(self, "Xuất khoản chi", "expenses.csv", "Tệp CSV (*.csv)")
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
        edit_action = menu.addAction("Sửa…", lambda: self._show_edit_dialog(exp.id)); edit_action.setEnabled(self._can(Capability.FINANCE_EXPENSE_UPDATE))
        self._restrict(edit_action, "ExpenseService.get_expense", "ExpenseService.update_expense")
        delete_action = menu.addAction("Xóa…", lambda: self._delete_expense(exp.id)); delete_action.setEnabled(self._can(Capability.FINANCE_EXPENSE_DELETE))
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
            self._notify("Chưa hoàn trả được: cần quyền sửa khoản chi và đang ở chế độ sửa.")
            return
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify("Bấm “Bắt đầu sửa” trước khi hoàn trả.")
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
                f"Chưa {action} được: cần quyền, đang ở chế độ sửa và kỳ tài chính chưa chốt."
            )
            return False
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify(f"Bấm “Bắt đầu sửa” trước khi {action}.")
            return False
        return True

    def _show_add_dialog(self) -> None:
        if not self._ensure_action(Capability.FINANCE_EXPENSE_CREATE, "ghi khoản chi"):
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
        if not self._ensure_action(Capability.FINANCE_EXPENSE_UPDATE, "sửa khoản chi"):
            return
        dialog = yield opening(
            lambda: ExpenseFormDialog(
                self._service, expense_id=expense_id, parent=self,
                attachment_service=self._attachment_service,
            ),
            lambda: ExpenseFormDialog.reads(self._service, self._attachment_service, expense_id),
            title="Sửa khoản chi", size=(480, 600),
        )
        if dialog.exec() == ExpenseFormDialog.DialogCode.Accepted: show_change(self, self.refresh)

    @in_background()
    def _show_detail_dialog(self, expense_id: int) -> None:
        (yield opening(
            lambda: ExpenseDetailDialog(self._service, expense_id, parent=self),
            lambda: at_once(Read(self._service, "get_expense", expense_id)),
            title="Chi tiết khoản chi", size=(450, 380),
        )).exec()

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_expense(self, expense_id: int) -> None:
        if not self._ensure_action(Capability.FINANCE_EXPENSE_DELETE, "xóa khoản chi"):
            return
        if QMessageBox.question(self, "Xóa khoản chi", "Xóa khoản chi này?", QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            try:
                yield lambda: self._service.delete_expense(expense_id)
                show_change(self, self.refresh)
            except Exception as exc:
                logger.exception("Delete expense failed")
                if not shown_by_main_window(exc):
                    QMessageBox.critical(self, "Lỗi", str(exc))

    def _clear_filters(self) -> None:
        self._search_debounce.stop()
        for box in (self.search_bar, self.category_combo, self.method_combo, self.status_combo):
            previous = box.blockSignals(True)
            box.clear() if box is self.search_bar else box.setCurrentIndex(0)
            box.blockSignals(previous)
        self.days.reset(self._period_start, self._period_end)
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _apply_action_state(self) -> None:
        self.add_btn.setEnabled(self._can(Capability.FINANCE_EXPENSE_CREATE))
        self._restrict(self.add_btn, "ExpenseService.create_expense")
        self._on_expense_selection_changed(self.data_table.selected_data_indices())

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._apply_action_state()
