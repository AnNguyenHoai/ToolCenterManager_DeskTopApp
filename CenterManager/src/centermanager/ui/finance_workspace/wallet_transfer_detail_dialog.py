# -*- coding: utf-8 -*-
"""One transfer between the wallets, to look at; it is cancelled from the list."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QFormLayout, QLabel, QVBoxLayout, QWidget

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.services.opening_balance import format_money
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.finance_workspace.wallet_transfer_form_dialog import WALLET_LABELS


class WalletTransferDetailDialog(AppDialog):
    def __init__(
        self, transfer: WalletTransfer, status: str, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Chi tiết chuyển ví")
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        form = QFormLayout()
        rows = [
            ("Ngày chuyển", f"{transfer.transfer_date:%d/%m/%Y}"),
            ("Từ ví", WALLET_LABELS[transfer.from_wallet]),
            ("Sang ví", WALLET_LABELS[transfer.to_wallet]),
            ("Số tiền", format_money(transfer.amount)),
            ("Ghi chú", transfer.note),
            ("Người tạo", transfer.created_by),
            ("Trạng thái", status),
        ]
        if not transfer.is_active:
            rows += [
                ("Hủy lúc", transfer.voided_at and f"{transfer.voided_at:%d/%m/%Y %H:%M}"),
                ("Người hủy", transfer.voided_by),
                ("Lý do hủy", transfer.void_reason),
            ]
        for name, value in rows:
            label = QLabel(value or "-", self)
            label.setTextFormat(Qt.TextFormat.PlainText)  # Notes are shown as typed.
            label.setWordWrap(True)
            form.addRow(f"{name}:", label)
        layout.addLayout(form)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


__all__ = ["WalletTransferDetailDialog"]
