# -*- coding: utf-8 -*-
"""Income Workspace list: real pagination, server sorting, lifecycle and export."""
from decimal import Decimal
import logging
from datetime import date
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QDate, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QDateEdit,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.core.invoice import (
    INVOICE_CHOICES,
    UNCLASSIFIED,
    UNCLASSIFIED_LABEL,
    invoice_label,
)
from centermanager.models.income import Income
from centermanager.platform.collaboration import CollaborationManager
from centermanager.services.class_service import ClassService
from centermanager.services.income_service import IncomeService
from centermanager.services.student_service import StudentService
from centermanager.ui.background_action import in_background, opening
from centermanager.ui.design_system import (
    PrimaryButton,
    SecondaryButton,
)
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import restrict, server_mode
from centermanager.ui.file_transfer import FileTransfer
from centermanager.ui.finance_workspace.action_state import (
    PERIOD_CLOSED_TEXT,
    can_mutate,
)
from centermanager.ui.finance_workspace.income_detail_dialog import IncomeDetailDialog
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.page_loading import Read, at_once, load_rows, refresh_page, show_change
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable, FilterSummaryBar, LoadingWidget, SearchToolbar, TableDensity
from centermanager.ui.shared.row_actions import RowAction, add_row_actions, run_main

logger = logging.getLogger(__name__)


class IncomeListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.FINANCE, DataArea.STUDENTS, DataArea.CLASSES})

    income_selected = Signal(int)

    def __init__(
        self,
        income_service: IncomeService,
        student_service: StudentService,
        class_service: ClassService,
        collaboration_manager: CollaborationManager,
        notification_service=None,
        parent: Optional[QWidget] = None,
        attachment_service=None,
    ) -> None:
        super().__init__(parent)
        self._attachment_service = attachment_service
        self._income_service = income_service
        self._student_service = student_service
        self._class_service = class_service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service

        self._incomes = []
        self._write_enabled = False
        self._period_closed = False
        self._target_date = get_clock().today()
        self._period_start: Optional[date] = None
        self._period_end: Optional[date] = None
        self._period_configured = None

        self._current_page = 1
        self._page_size = 20
        self._total_rows = 0
        self._filtered_amount = Decimal("0")
        self._sort_by = "payment_date"
        self._sort_ascending = False

        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = QWidget()
        toolbar.setStyleSheet(
            f"background: {COLORS['surface_page']}; "
            f"padding: {SPACING['sm']}px {SPACING['md']}px; "
            f"border-bottom: 1px solid {COLORS['border_default']};"
        )
        toolbar_layout = QVBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)

        top_row = QHBoxLayout()
        self.search_bar = SearchToolbar(placeholder="Tìm theo học sinh, mã HS, lớp, loại, ghi chú, người thu...")
        self.search_bar.search_changed.connect(self._schedule_search)
        top_row.addWidget(self.search_bar)

        # Up here, because the row of the other filters is as wide as a small screen.
        self.invoice_combo = QComboBox()
        self.invoice_combo.addItem("Tất cả", "")
        for value, label in (*INVOICE_CHOICES, (UNCLASSIFIED, UNCLASSIFIED_LABEL)):
            self.invoice_combo.addItem(label, value)
        self.invoice_combo.currentIndexChanged.connect(self._filters_changed)
        top_row.addWidget(QLabel("Hóa đơn:"))
        top_row.addWidget(self.invoice_combo)

        self.refresh_btn = SecondaryButton("Làm mới")
        self.refresh_btn.clicked.connect(lambda: refresh_page(self))
        top_row.addWidget(self.refresh_btn)

        self.export_btn = SecondaryButton("Xuất CSV")
        self.export_btn.clicked.connect(self._export_csv)
        self.zip_export_btn = SecondaryButton("Xuất ZIP + chứng từ")
        self.zip_export_btn.clicked.connect(self._export_zip)
        restrict(self.export_btn, "IncomeService.export_incomes_csv")
        # The ZIP has an endpoint of its own, so no RPC method stands for it.
        restrict(self.zip_export_btn, capability=Capability.FINANCE_VIEW)
        top_row.addWidget(self.export_btn)
        top_row.addWidget(self.zip_export_btn)

        self.add_btn = PrimaryButton("Thêm thu nhập")
        self.add_btn.clicked.connect(self._show_add_dialog)
        top_row.addWidget(self.add_btn)
        toolbar_layout.addLayout(top_row)

        filters = QHBoxLayout()

        self.type_combo = QComboBox()
        self.type_combo.addItem("Tất cả loại", "")
        for value in ["Tuition", "Book", "Robot Kit", "Material", "Other"]:
            self.type_combo.addItem(value, value)
        self.type_combo.currentIndexChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Loại:"))
        filters.addWidget(self.type_combo)

        self.method_combo = QComboBox()
        self.method_combo.addItem("Tất cả wallet", "")
        self.method_combo.addItem("Cash", "CASH")
        self.method_combo.addItem("Bank", "BANK")
        self.method_combo.currentIndexChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Wallet:"))
        filters.addWidget(self.method_combo)

        self.status_combo = QComboBox()
        self.status_combo.addItem("Đang hiệu lực", Income.STATUS_ACTIVE)
        self.status_combo.addItem("Đã void", Income.STATUS_VOIDED)
        self.status_combo.addItem("Tất cả trạng thái", "ALL")
        self.status_combo.currentIndexChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Trạng thái:"))
        filters.addWidget(self.status_combo)

        self.date_from_edit = QDateEdit()
        self.date_from_edit.setCalendarPopup(True)
        self.date_from_edit.setDisplayFormat("dd/MM/yyyy")
        self.date_from_edit.setDate(QDate.currentDate().addDays(-30))
        self.date_from_edit.dateChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Từ:"))
        filters.addWidget(self.date_from_edit)

        self.date_to_edit = QDateEdit()
        self.date_to_edit.setCalendarPopup(True)
        self.date_to_edit.setDisplayFormat("dd/MM/yyyy")
        self.date_to_edit.setDate(QDate.currentDate())
        self.date_to_edit.dateChanged.connect(self._filters_changed)
        filters.addWidget(QLabel("Đến:"))
        filters.addWidget(self.date_to_edit)

        filters.addStretch()
        clear_btn = QPushButton("Xóa bộ lọc")
        clear_btn.clicked.connect(self._clear_filters)
        filters.addWidget(clear_btn)
        toolbar_layout.addLayout(filters)
        self.transfer = FileTransfer(self, title="Chứng từ")
        self.transfer.busy_changed.connect(
            lambda busy: self.zip_export_btn.setEnabled(not busy)
        )
        toolbar_layout.addWidget(self.transfer)
        layout.addWidget(toolbar)

        columns = [
            {"key": "payment_date", "label": "Ngày", "sortable": True},
            {"key": "source", "label": "Nguồn thu", "sortable": False},
            {"key": "student_name", "label": "Học sinh", "sortable": False},
            {"key": "class_name", "label": "Lớp", "sortable": False},
            {"key": "income_type", "label": "Loại", "sortable": True},
            {"key": "amount", "label": "Số tiền", "sortable": True},
            {"key": "payment_method", "label": "Wallet", "sortable": True},
            {"key": "invoice", "label": "Hóa đơn", "sortable": False},
            {"key": "payment_period", "label": "Kỳ ghi chú", "sortable": True},
            {"key": "status", "label": "Trạng thái", "sortable": False},
            {"key": "received_by", "label": "Người thu", "sortable": True},
            {"key": "note", "label": "Ghi chú", "sortable": False},
        ]
        self.data_table = DataTable(columns, page_size=self._page_size, density=TableDensity.COMPACT)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        layout.addWidget(self.data_table)

        self.summary_bar = FilterSummaryBar(
            amount_label="Tổng giá trị thu theo bộ lọc:",
            parent=self,
        )
        layout.addWidget(self.summary_bar)

        self.loading = LoadingWidget()
        self.loading.setVisible(False)
        layout.addWidget(self.loading)

        self._search_debounce = QTimer(self)
        self._search_debounce.setSingleShot(True)
        self._search_debounce.setInterval(300)
        self._search_debounce.timeout.connect(self._apply_debounced_search)

        self._apply_action_state()

    def _notify(self, message: str, level: str = "warning") -> None:
        if self._notification_service is not None and hasattr(
            self._notification_service, "notify"
        ):
            self._notification_service.notify(message, level)
        else:
            logger.warning("Finance notification fallback: %s", message)

    @staticmethod
    def _to_qdate(value: date) -> QDate:
        return QDate(value.year, value.month, value.day)

    def _reset_date_filters_to_period(self) -> None:
        if self._period_start is None or self._period_end is None:
            return
        for widget, value in (
            (self.date_from_edit, self._period_start),
            (self.date_to_edit, self._period_end),
        ):
            previous = widget.blockSignals(True)
            widget.setDate(self._to_qdate(value))
            widget.blockSignals(previous)

    def _take_scope(
        self,
        target_date=None,
        period_start=None,
        period_end=None,
        period_configured=None,
        period_closed=None,
        **_kwargs,
    ) -> None:
        if target_date is not None:
            self._target_date = target_date
        period_changed = (
            period_start is not None
            and period_end is not None
            and (
                period_start != self._period_start
                or period_end != self._period_end
            )
        )
        if period_configured is not None:
            self._period_configured = period_configured
        if period_closed is not None:
            self._period_closed = bool(period_closed)
        if period_start is not None and period_end is not None:
            self._period_start = period_start
            self._period_end = period_end
            if period_changed:
                self._reset_date_filters_to_period()
                self._current_page = 1
        elif period_configured is False:
            self._period_start = None
            self._period_end = None
            self._period_closed = False
            self._current_page = 1

    def page_reads(self, **scope):
        self._take_scope(**scope)
        kwargs = self._filter_kwargs()
        if self._period_configured is not False and kwargs["date_from"] <= kwargs["date_to"]:
            yield [
                Read(self._income_service, "list_incomes", **self._page_request(kwargs)),
                Read(
                    self._income_service, "sum_incomes", **kwargs,
                    finance_period_start=self._period_start,
                ),
            ]

    def refresh(self, *_args, **scope) -> None:
        self._take_scope(**scope)
        self._apply_action_state()
        self.loading.setVisible(True)
        try:
            self._load_page()
        except Exception as exc:
            logger.exception("Failed to refresh Income Workspace")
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
        user_from = self.date_from_edit.date().toPython()
        user_to = self.date_to_edit.date().toPython()
        if self._period_start is None or self._period_end is None:
            return user_from, user_to
        return (
            max(user_from, self._period_start),
            min(user_to, self._period_end),
        )

    def _filter_kwargs(self) -> dict:
        date_from, date_to = self._effective_date_bounds()
        return {
            "income_type": self.type_combo.currentData() or None,
            "payment_method": self.method_combo.currentData() or None,
            "invoice_status": self.invoice_combo.currentData() or None,
            "date_from": date_from,
            "date_to": date_to,
            "search_text": self.search_bar.text().strip() or None,
            "status": self.status_combo.currentData() or Income.STATUS_ACTIVE,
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

    def _page_request(self, filters: dict) -> dict:
        return dict(
            filters,
            finance_period_start=self._period_start,
            page=self._current_page,
            per_page=self._page_size,
            sort_by=self._sort_by,
            ascending=self._sort_ascending,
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
            self._incomes = []
            self._total_rows = 0
            self._filtered_amount = Decimal("0")
            self._populate_table()
            return

        kwargs = self._filter_kwargs()
        if kwargs["date_from"] > kwargs["date_to"]:
            self._incomes = []
            self._total_rows = 0
            self._filtered_amount = Decimal("0")
            self._populate_table()
            return

        items, total = self._income_service.list_incomes(**self._page_request(kwargs))

        max_page = max(1, (total + self._page_size - 1) // self._page_size)
        if self._current_page > max_page:
            self._current_page = max_page
            items, total = self._income_service.list_incomes(**self._page_request(kwargs))

        self._incomes = items
        self._total_rows = total
        self._filtered_amount = self._income_service.sum_incomes(
            **kwargs,
            finance_period_start=self._period_start,
        )
        self._populate_table()

    def show_not_loaded(self) -> None:
        self._incomes = []
        self._total_rows = 0
        show_not_loaded(self.data_table)
        self.summary_bar.set_unknown()

    def _populate_table(self) -> None:
        data = []
        for income in self._incomes:
            linked = income.student_id is not None
            data.append(
                {
                    "_id": income.id,
                    "payment_date": income.payment_date.strftime("%d/%m/%Y"),
                    "source": "STUDENT_PAYMENT" if linked else "OTHER_INCOME",
                    "student_name": income.student.full_name if linked and income.student else "-",
                    "class_name": income.class_.name if linked and income.class_ else "-",
                    "income_type": income.income_type,
                    "amount": f"{income.amount:,.0f}",
                    "payment_method": income.payment_method,
                    "invoice": invoice_label(income.invoice_status),
                    "payment_period": income.payment_period or "-",
                    "status": income.status,
                    "received_by": income.received_by or "-",
                    "note": income.note or "-",
                }
            )
        self.data_table.set_server_data(
            data,
            self._total_rows,
            page=self._current_page,
            page_size=self._page_size,
        )
        self.summary_bar.set_summary(self._total_rows, self._filtered_amount)

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._current_page = page
        self._page_size = page_size
        load_rows(self, self._load_page, self.data_table)

    def _on_sort(self, key: str, ascending: bool) -> None:
        getters = {
            "payment_date": lambda item: item.payment_date,
            "income_type": lambda item: item.income_type or "",
            "amount": lambda item: item.amount,
            "payment_method": lambda item: item.payment_method or "",
            "payment_period": lambda item: item.payment_period or "",
            "received_by": lambda item: item.received_by or "",
        }
        getter = getters.get(key)
        if getter is None:
            return
        self._sort_by = key
        self._sort_ascending = ascending
        self._current_page = 1

        def fill() -> None:
            if self._load_page():
                self._incomes.sort(key=getter, reverse=not ascending)
                self._populate_table()

        load_rows(self, fill, self.data_table)

    def _on_row_double_clicked(self, row: int) -> None:
        if 0 <= row < len(self._incomes):
            run_main(self._row_actions(self._incomes[row]))

    def _row_actions(self, income: Income) -> list[RowAction]:
        """What only shows something; the menu adds the changes below."""
        actions = [RowAction("Xem", lambda: self._show_detail_dialog(income.id), main=True)]
        if self._attachment_service is not None:
            actions.append(RowAction("Chứng từ…", lambda: self._show_voucher_dialog(income.id)))
        records = RecordNavigator.of(self)
        if records is not None:
            if income.enrollment_id is not None:
                actions.append(RowAction("Chi tiết học phí", lambda: records.view_tuition(
                    income.enrollment_id, self
                )))
            actions += records.student_action(income.student_id)
            actions += records.class_action(income.class_id)
        return actions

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
        if row < 0 or row >= len(self._incomes):
            return

        income = self._incomes[row]
        menu = QMenu(self)
        add_row_actions(menu, self._row_actions(income))
        menu.addSeparator()

        if income.status == Income.STATUS_ACTIVE:
            edit_action = menu.addAction("Sửa", lambda: self._show_edit_dialog(income.id))
            edit_action.setEnabled(self._can(Capability.FINANCE_INCOME_UPDATE))
            self._restrict(edit_action, "IncomeService.get_income", "IncomeService.update_income")
            void_action = menu.addAction("Void", lambda: self._void_income(income.id))
            void_action.setEnabled(self._can(Capability.FINANCE_INCOME_DELETE))
            self._restrict(void_action, "IncomeService.void_income")
        elif income.status == Income.STATUS_VOIDED:
            delete_action = menu.addAction(
                "Xóa (soft delete)", lambda: self._delete_income(income.id)
            )
            delete_action.setEnabled(self._can(Capability.FINANCE_INCOME_DELETE))
            self._restrict(delete_action, "IncomeService.delete_income")

        menu.exec(pos)

    def _ensure_action(self, capability, action: str) -> bool:
        if not self._can(capability):
            self._notify(
                f"Cannot {action} income: WRITE mode, capability, and an open Finance period are required."
            )
            return False
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify(f"You must be in WRITE mode to {action} income.")
            return False
        return True

    def _can_attach_voucher(self) -> bool:
        # D-009: vouchers may be added even in settled periods.
        return any(
            can_mutate(write_enabled=self._write_enabled, capability=capability, domain_allowed=True)
            for capability in (Capability.FINANCE_INCOME_CREATE, Capability.FINANCE_INCOME_UPDATE)
        )

    @in_background()
    def _show_voucher_dialog(self, income_id: int) -> None:
        from centermanager.ui.finance_workspace.voucher_attachment_widget import VoucherAttachmentDialog
        can_modify = self._can_attach_voucher()
        if can_modify and self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            can_modify = False
        (yield opening(
            lambda: VoucherAttachmentDialog(
                self._attachment_service, "INCOME", income_id,
                title="Chứng từ khoản thu", can_modify=can_modify, parent=self,
            ),
            lambda: at_once(Read(self._attachment_service, "list_attachments", "INCOME", income_id)),
            title="Chứng từ khoản thu", size=(460, 260),
        )).exec()

    @in_background()
    def _show_add_dialog(self) -> None:
        if not self._ensure_action(Capability.FINANCE_INCOME_CREATE, "add"):
            return
        dialog = yield opening(
            lambda: IncomeFormDialog(
                self._income_service,
                self._student_service,
                self._class_service,
                initial_payment_date=self._default_transaction_date(),
                parent=self,
                attachment_service=self._attachment_service,
            ),
            lambda: IncomeFormDialog.reads(self._income_service, self._attachment_service),
            title="Thêm khoản thu", size=(620, 760),
        )
        if dialog.exec() == IncomeFormDialog.DialogCode.Accepted:
            self._current_page = 1
            show_change(self, self.refresh)

    @in_background()
    def _show_edit_dialog(self, income_id: int) -> None:
        if not self._ensure_action(Capability.FINANCE_INCOME_UPDATE, "edit"):
            return
        dialog = yield opening(
            lambda: IncomeFormDialog(
                self._income_service,
                self._student_service,
                self._class_service,
                income_id=income_id,
                parent=self,
                attachment_service=self._attachment_service,
            ),
            lambda: IncomeFormDialog.reads(self._income_service, self._attachment_service, income_id),
            title="Sửa khoản thu", size=(620, 640),
        )
        if dialog.exec() == IncomeFormDialog.DialogCode.Accepted:
            show_change(self, self.refresh)

    @in_background()
    def _show_detail_dialog(self, income_id: int) -> None:
        (yield opening(
            lambda: IncomeDetailDialog(self._income_service, income_id, parent=self),
            lambda: at_once(Read(self._income_service, "get_income", income_id)),
            title="Chi tiết thu nhập", size=(520, 560),
        )).exec()

    @in_background("Đang hủy…", done="Đã hủy")
    def _void_income(self, income_id: int) -> None:
        if not self._ensure_action(Capability.FINANCE_INCOME_DELETE, "void"):
            return
        reason, accepted = QInputDialog.getText(
            self,
            "Void khoản thu",
            "Lý do void *:",
        )
        if not accepted:
            return
        reason = reason.strip()
        if not reason:
            QMessageBox.warning(self, "Thiếu lý do", "Vui lòng nhập lý do void.")
            return
        try:
            yield lambda: self._income_service.void_income(income_id, reason)
            show_change(self, self.refresh)
        except Exception as exc:
            logger.exception("Void income failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", str(exc))

    @in_background("Đang xóa…", done="Đã xóa")
    def _delete_income(self, income_id: int) -> None:
        if not self._ensure_action(Capability.FINANCE_INCOME_DELETE, "delete"):
            return
        reply = QMessageBox.question(
            self,
            "Xác nhận xóa",
            "Khoản thu đã VOID sẽ được ẩn khỏi danh sách thông thường nhưng lịch sử/audit vẫn được giữ. Tiếp tục?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        try:
            yield lambda: self._income_service.delete_income(income_id)
            show_change(self, self.refresh)
        except Exception as exc:
            logger.exception("Delete income failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", str(exc))

    def _export_zip(self) -> None:
        if self._period_configured is False:
            self._notify("Finance period is not configured.")
            return
        kwargs = self._filter_kwargs()
        if kwargs["date_from"] > kwargs["date_to"]:
            self._notify("Khoảng ngày lọc không hợp lệ.")
            return
        filters = dict(
            **kwargs, finance_period_start=self._period_start,
            sort_by=self._sort_by, ascending=self._sort_ascending,
        )
        if server_mode():
            self.transfer.export("Xuất Income kèm chứng từ", "income_vouchers.zip", lambda path: (
                self._income_service.export_incomes_zip(path, **filters)
            ))
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất Income kèm chứng từ", "income_vouchers.zip", "ZIP Files (*.zip)")
        if not path:
            return
        if not path.lower().endswith(".zip"):
            path += ".zip"
        try:
            self._income_service.export_incomes_zip(path, **filters)
            self._notify("Xuất ZIP kèm chứng từ thành công.", "info")
        except Exception as exc:
            logger.exception("Income voucher ZIP export failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi xuất chứng từ", str(exc))

    @in_background("Đang xuất…")
    def _export_csv(self) -> None:
        if self._period_configured is False:
            self._notify("Finance period is not configured.")
            return
        kwargs = self._filter_kwargs()
        if kwargs["date_from"] > kwargs["date_to"]:
            self._notify("Khoảng ngày lọc không hợp lệ.")
            return

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Xuất Income CSV",
            "income_export.csv",
            "CSV files (*.csv)",
        )
        if not filename:
            return
        if not filename.lower().endswith(".csv"):
            filename += ".csv"

        try:
            csv_text = yield lambda: self._income_service.export_incomes_csv(
                **kwargs,
                finance_period_start=self._period_start,
                sort_by=self._sort_by,
                ascending=self._sort_ascending,
            )
            Path(filename).write_text(csv_text, encoding="utf-8-sig")
            self._notify("Xuất CSV thành công.", "info")
        except Exception as exc:
            logger.exception("Export income CSV failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi xuất CSV", str(exc))

    def _clear_filters(self) -> None:
        self._search_debounce.stop()
        widgets = (
            self.search_bar,
            self.type_combo,
            self.method_combo,
            self.invoice_combo,
            self.status_combo,
            self.date_from_edit,
            self.date_to_edit,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.search_bar.clear()
            self.type_combo.setCurrentIndex(0)
            self.method_combo.setCurrentIndex(0)
            self.invoice_combo.setCurrentIndex(0)
            self.status_combo.setCurrentIndex(0)
            if self._period_start is not None and self._period_end is not None:
                self.date_from_edit.setDate(self._to_qdate(self._period_start))
                self.date_to_edit.setDate(self._to_qdate(self._period_end))
            else:
                self.date_from_edit.setDate(QDate.currentDate().addDays(-30))
                self.date_to_edit.setDate(QDate.currentDate())
        finally:
            for widget in widgets:
                widget.blockSignals(False)

        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _apply_action_state(self) -> None:
        self.add_btn.setEnabled(self._can(Capability.FINANCE_INCOME_CREATE))
        self._restrict(self.add_btn, "IncomeService.create_income")

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._apply_action_state()
