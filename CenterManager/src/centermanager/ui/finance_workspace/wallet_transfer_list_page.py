# -*- coding: utf-8 -*-
"""Transfers between the Cash and the Bank wallet in the selected period (FEAT-014)."""
import logging
from datetime import date
from typing import Optional

from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QHBoxLayout, QInputDialog, QLabel, QMenu, QMessageBox,
    QVBoxLayout, QWidget,
)

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.data_areas import DataArea
from centermanager.core.wallet import Wallet
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.platform.collaboration import CollaborationManager
from centermanager.services.opening_balance import format_money
from centermanager.services.wallet_transfer_service import WalletTransferService
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system import PrimaryButton, SecondaryButton
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import restrict
from centermanager.ui.finance_workspace.action_state import PERIOD_CLOSED_TEXT, can_mutate
from centermanager.ui.finance_workspace.wallet_transfer_detail_dialog import (
    WalletTransferDetailDialog,
)
from centermanager.ui.finance_workspace.wallet_transfer_form_dialog import (
    WALLET_LABELS, WalletTransferFormDialog,
)
from centermanager.ui.page_loading import Read, load_rows, refresh_page, show_change
from centermanager.ui.remote_errors import show_not_loaded, shown_by_main_window
from centermanager.ui.shared import DataTable, TableDensity
from centermanager.ui.shared.row_actions import RowAction, add_row_actions, run_main

logger = logging.getLogger(__name__)

_STATUS_LABELS = {
    WalletTransfer.STATUS_ACTIVE: "Hiệu lực",
    WalletTransfer.STATUS_VOIDED: "Đã hủy",
}


class WalletTransferListPage(QWidget):
    SHOWN_AREAS = frozenset({DataArea.FINANCE})

    def __init__(
        self,
        service: WalletTransferService,
        collaboration_manager: CollaborationManager,
        notification_service=None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._collaboration_manager = collaboration_manager
        self._notification_service = notification_service
        self._transfers: list[WalletTransfer] = []
        self._current_page = 1
        self._page_size = 20
        self._sort_by = "transfer_date"
        self._sort_ascending = False
        self._write_enabled = False
        self._period_closed = False
        self._period_start: Optional[date] = None
        self._period_end: Optional[date] = None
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
        row = QHBoxLayout(toolbar)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Trạng thái:"))
        self.status_combo = QComboBox()
        for value, label in _STATUS_LABELS.items():
            self.status_combo.addItem(label, value)
        self.status_combo.addItem("Tất cả", None)
        self.status_combo.currentIndexChanged.connect(self._on_status_changed)
        row.addWidget(self.status_combo)
        row.addStretch()
        self.refresh_btn = SecondaryButton("Làm mới")
        self.refresh_btn.clicked.connect(lambda: refresh_page(self))
        row.addWidget(self.refresh_btn)
        self.export_btn = SecondaryButton("Xuất CSV")
        self.export_btn.clicked.connect(self._export_csv)
        restrict(self.export_btn, "WalletTransferService.export_transfers_csv_text")
        row.addWidget(self.export_btn)
        self.void_btn = SecondaryButton("Hủy khoản đã chọn")
        self.void_btn.clicked.connect(self._void_selected)
        row.addWidget(self.void_btn)
        self.add_btn = PrimaryButton("Thêm chuyển tiền")
        self.add_btn.clicked.connect(self._show_add_dialog)
        row.addWidget(self.add_btn)
        layout.addWidget(toolbar)

        self.data_table = DataTable([
            {"key": "transfer_date", "label": "Ngày chuyển", "sortable": True},
            {"key": "from_wallet", "label": "Từ ví", "sortable": False},
            {"key": "to_wallet", "label": "Đến ví", "sortable": False},
            {"key": "amount", "label": "Số tiền", "sortable": True},
            {"key": "note", "label": "Ghi chú", "sortable": False},
            {"key": "created_by", "label": "Người ghi", "sortable": False},
            {"key": "status", "label": "Trạng thái", "sortable": False},
            {"key": "void_reason", "label": "Lý do hủy", "sortable": False},
        ], page_size=self._page_size, density=TableDensity.COMPACT)
        self.data_table.sort_requested.connect(self._on_sort)
        self.data_table.page_requested.connect(self._on_page_requested)
        self.data_table.selection_changed.connect(self._on_selection_changed)
        self.data_table.context_menu_requested.connect(self._on_context_menu)
        self.data_table.row_double_clicked.connect(self._on_row_double_clicked)
        layout.addWidget(self.data_table)

        self.totals_label = QLabel(self)
        self.totals_label.setWordWrap(True)
        self.totals_label.setStyleSheet(
            f"color: {COLORS['text_secondary']}; padding: {SPACING['sm']}px {SPACING['md']}px;"
        )
        layout.addWidget(self.totals_label)
        self._apply_action_state()

    def _notify(self, message: str, level: str = "warning") -> None:
        if self._notification_service is not None and hasattr(self._notification_service, "notify"):
            self._notification_service.notify(message, level)
        else:
            logger.warning("Finance notification fallback: %s", message)

    # ---- Reading ----

    def _take_scope(self, period_start=None, period_end=None,
                    period_configured=None, period_closed=None, **_kwargs) -> None:
        if period_closed is not None:
            self._period_closed = bool(period_closed)
        if period_configured is False:
            self._period_start = self._period_end = None
            self._period_closed = False
            self._current_page = 1
        elif period_start is not None and period_end is not None:
            if (period_start, period_end) != (self._period_start, self._period_end):
                self._current_page = 1
            self._period_start, self._period_end = period_start, period_end

    def page_reads(self, **scope):
        self._take_scope(**scope)
        if self._period_start is not None and self._period_end is not None:
            yield [
                Read(self._service, "list_transfers", **self._page_request()),
                Read(self._service, "sum_by_direction", self._period_start, self._period_end),
            ]

    def refresh(self, *_args, **scope) -> None:
        """The workspace passes its period; the button of the page reads the same again."""
        self._take_scope(**scope)
        self._load_page()

    def _filters(self) -> dict:
        return {
            "date_from": self._period_start, "date_to": self._period_end,
            "status": self.status_combo.currentData(),
        }

    def _load_page(self) -> None:
        try:
            self._read_page()
        except Exception as exc:
            logger.exception("Failed to load wallet transfers")
            self.show_not_loaded()
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi", str(exc))
        self._apply_action_state()

    def _read_page(self) -> None:
        if self._period_start is None or self._period_end is None:
            self._transfers = []
            self.data_table.set_server_data([], 0, page=1, page_size=self._page_size)
            self.totals_label.clear()
            return
        items, total = self._read_items()
        last_page = max(1, (total + self._page_size - 1) // self._page_size)
        if self._current_page > last_page:
            self._current_page = last_page
            items, total = self._read_items()
        received = self._service.sum_by_direction(self._period_start, self._period_end)
        self._transfers = items
        self.data_table.set_server_data(
            [{
                "_id": item.id,
                "transfer_date": item.transfer_date.strftime("%d/%m/%Y"),
                "from_wallet": WALLET_LABELS[item.from_wallet],
                "to_wallet": WALLET_LABELS[item.to_wallet],
                "amount": format_money(item.amount),
                "note": item.note or "",
                "created_by": item.created_by or "-",
                "status": _STATUS_LABELS[item.status],
                "void_reason": item.void_reason or "",
            } for item in items],
            total, page=self._current_page, page_size=self._page_size,
        )
        self.totals_label.setText(
            "Khoản còn hiệu lực trong kỳ. "
            f"Tiền mặt → Ngân hàng: {format_money(received[Wallet.BANK.value])} · "
            f"Ngân hàng → Tiền mặt: {format_money(received[Wallet.CASH.value])}. "
            "Không tính vào thu hay chi."
        )

    def _page_request(self) -> dict:
        return dict(
            self._filters(), page=self._current_page, per_page=self._page_size,
            sort_by=self._sort_by, ascending=self._sort_ascending,
        )

    def _read_items(self):
        return self._service.list_transfers(**self._page_request())

    def show_not_loaded(self) -> None:
        self._transfers = []
        show_not_loaded(self.data_table)
        self.totals_label.clear()

    def _on_status_changed(self, *_args) -> None:
        self._current_page = 1
        load_rows(self, self._load_page, self.data_table)

    def _on_sort(self, key: str, ascending: bool) -> None:
        self._sort_by, self._sort_ascending, self._current_page = key, ascending, 1
        load_rows(self, self._load_page, self.data_table)

    def _on_page_requested(self, page: int, page_size: int) -> None:
        self._current_page, self._page_size = page, page_size
        load_rows(self, self._load_page, self.data_table)

    @in_background("Đang xuất…")
    def _export_csv(self) -> None:
        if self._period_start is None:
            self._notify("Chưa cấu hình kỳ tài chính.")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Xuất chuyển ví", "wallet_transfers.csv", "CSV Files (*.csv)"
        )
        if not path:
            return
        try:
            count = yield lambda: self._service.export_transfers_csv(
                path, **self._filters(), sort_by=self._sort_by, ascending=self._sort_ascending
            )
            self._notify(f"Đã xuất {count} khoản chuyển ví.", "success")
        except Exception as exc:
            logger.exception("Wallet transfer CSV export failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Lỗi xuất CSV", str(exc))

    # ---- Writing ----

    def _can(self, capability) -> bool:
        return can_mutate(
            write_enabled=self._write_enabled, capability=capability,
            domain_allowed=self._period_start is not None and not self._period_closed,
        )

    def _restrict(self, control, method: str) -> None:
        restrict(
            control, f"WalletTransferService.{method}",
            unavailable=PERIOD_CLOSED_TEXT if self._period_closed else "",
        )

    def _apply_action_state(self) -> None:
        self.add_btn.setEnabled(self._can(Capability.FINANCE_EXPENSE_CREATE))
        self._restrict(self.add_btn, "create_transfer")
        self._on_selection_changed()

    def _selected(self) -> Optional[WalletTransfer]:
        rows = self.data_table.selected_data_indices()
        if len(rows) != 1 or not 0 <= rows[0] < len(self._transfers):
            return None
        return self._transfers[rows[0]]

    def _on_selection_changed(self, *_args) -> None:
        transfer = self._selected()
        self.void_btn.setEnabled(
            transfer is not None and transfer.is_active
            and self._can(Capability.FINANCE_EXPENSE_DELETE)
        )
        self._restrict(self.void_btn, "void_transfer")

    def _row_actions(self, transfer: WalletTransfer) -> list[RowAction]:
        return [RowAction("Xem chi tiết", lambda: self._show_detail(transfer), main=True)]

    def _on_row_double_clicked(self, row: int) -> None:
        if 0 <= row < len(self._transfers):
            run_main(self._row_actions(self._transfers[row]))

    def _show_detail(self, transfer: WalletTransfer) -> None:
        WalletTransferDetailDialog(transfer, _STATUS_LABELS[transfer.status], parent=self).exec()

    def _on_context_menu(self, pos, row: int) -> None:
        if not 0 <= row < len(self._transfers):
            return
        transfer = self._transfers[row]
        menu = QMenu(self)
        add_row_actions(menu, self._row_actions(transfer))
        if transfer.is_active:
            menu.addSeparator()
            action = menu.addAction("Hủy…", lambda: self._void(transfer))
            action.setEnabled(self._can(Capability.FINANCE_EXPENSE_DELETE))
            self._restrict(action, "void_transfer")
        menu.exec(pos)

    def _ensure_write(self, capability) -> bool:
        if not self._can(capability):
            self._notify("Cần quyền ghi chi phí, phiên WRITE và kỳ tài chính chưa chốt.")
            return False
        if self._collaboration_manager is not None and not self._collaboration_manager.ensure_write():
            self._notify("Cần lấy quyền WRITE trước khi chuyển tiền.")
            return False
        return True

    def _default_date(self) -> date:
        """Today, or the last day of a period that is over."""
        return min(get_clock().today(), self._period_end)

    def _show_add_dialog(self) -> None:
        if not self._ensure_write(Capability.FINANCE_EXPENSE_CREATE):
            return
        dialog = WalletTransferFormDialog(
            self._service, initial_date=self._default_date(), parent=self
        )
        if dialog.exec() == WalletTransferFormDialog.DialogCode.Accepted:
            self._current_page = 1
            show_change(self, self.refresh)

    def _void_selected(self) -> None:
        transfer = self._selected()
        if transfer is not None:
            self._void(transfer)

    @in_background("Đang hủy…", done="Đã hủy")
    def _void(self, transfer: WalletTransfer) -> None:
        if not self._ensure_write(Capability.FINANCE_EXPENSE_DELETE):
            return
        reason, accepted = QInputDialog.getText(
            self, "Hủy khoản chuyển ví",
            f"Hủy khoản {format_money(transfer.amount)} ngày {transfer.transfer_date:%d/%m/%Y}, "
            f"từ {WALLET_LABELS[transfer.from_wallet]} sang {WALLET_LABELS[transfer.to_wallet]}. "
            "Khoản này vẫn còn trong danh sách với trạng thái Đã hủy.\n\nLý do hủy *:",
        )
        if not accepted:
            return
        if not reason.strip():
            QMessageBox.warning(self, "Thiếu lý do", "Vui lòng nhập lý do hủy.")
            return
        try:
            yield lambda: self._service.void_transfer(transfer.id, reason.strip())
        except Exception as exc:
            logger.exception("Void wallet transfer failed")
            if not shown_by_main_window(exc):
                QMessageBox.critical(self, "Chưa hủy được", str(exc))
        # Also after a refusal: somebody else may have voided it already.
        show_change(self, self.refresh)

    def set_write_enabled(self, enabled: bool) -> None:
        self._write_enabled = bool(enabled)
        self._apply_action_state()
