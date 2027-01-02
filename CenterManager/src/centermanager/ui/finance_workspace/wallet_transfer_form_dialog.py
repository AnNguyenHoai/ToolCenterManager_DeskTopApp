# -*- coding: utf-8 -*-
"""Enter one transfer between the Cash and the Bank wallet (FEAT-014)."""
import logging
from datetime import date
from collections.abc import Generator
from typing import Any, Optional
from uuid import uuid4

from PySide6.QtCore import QDate, QRegularExpression
from PySide6.QtGui import QRegularExpressionValidator
from PySide6.QtWidgets import (
    QComboBox, QDateEdit, QFormLayout, QHBoxLayout, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.core.clock import get_clock
from centermanager.core.wallet import Wallet
from centermanager.services.opening_balance import format_money
from centermanager.services.wallet_transfer_service import (
    WalletTransferService, WalletTransferValidationError,
)
from centermanager.ui.background_action import in_background
from centermanager.ui.finance_workspace.financial_settlement_page import MoneyLineEdit
from centermanager.ui.unsaved_line import UnsavedLine

logger = logging.getLogger(__name__)

WALLET_LABELS = {Wallet.CASH.value: "Tiền mặt (CASH)", Wallet.BANK.value: "Ngân hàng (BANK)"}


class WalletTransferFormDialog(AppDialog):
    def __init__(
        self,
        service: WalletTransferService,
        initial_date: Optional[date] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        # One key for the whole form: pressing Save again never records a second transfer.
        self._submission_key = f"wallet-transfer:{uuid4()}"
        # What was sent last. Its balance check is not repeated, because the transfer may
        # be recorded already although the answer was lost.
        self._sent: Optional[dict] = None
        self.setWindowTitle("Chuyển tiền giữa hai ví")
        self.setModal(True)
        self.setMinimumWidth(440)

        layout = QVBoxLayout(self)
        info = QLabel(
            "Dùng khi nộp tiền mặt vào ngân hàng hoặc rút tiền ra. Tổng tiền của trung tâm "
            "không đổi, nên khoản này không tính vào thu hay chi.", self,
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        form = QFormLayout()
        self.from_combo = QComboBox(self)
        for value, label in WALLET_LABELS.items():
            self.from_combo.addItem(label, value)
        form.addRow("Từ ví *", self.from_combo)
        # There are only two wallets, so the other one follows from the choice.
        self.to_label = QLabel(self)
        form.addRow("Đến ví", self.to_label)
        self.from_combo.currentIndexChanged.connect(self._show_target)
        self._show_target()

        self.amount_edit = MoneyLineEdit(optional=True, parent=self)
        self.amount_edit.setValidator(QRegularExpressionValidator(
            QRegularExpression(r"^(?:[0-9][0-9,]*(?:\.[0-9]{0,2})?)?$"), self.amount_edit
        ))
        form.addRow("Số tiền *", self.amount_edit)

        today = get_clock().today()
        initial = min(initial_date or today, today)
        self.date_edit = QDateEdit(self)
        self.date_edit.setCalendarPopup(True)
        self.date_edit.setDisplayFormat("dd/MM/yyyy")
        self.date_edit.setMaximumDate(QDate(today.year, today.month, today.day))
        self.date_edit.setDate(QDate(initial.year, initial.month, initial.day))
        form.addRow("Ngày chuyển *", self.date_edit)

        self.note_edit = QPlainTextEdit(self)
        self.note_edit.setPlaceholderText("Ví dụ: số giao dịch, người nộp tiền")
        self.note_edit.setMaximumHeight(60)
        form.addRow("Ghi chú", self.note_edit)
        layout.addLayout(form)

        self.unsaved_line = UnsavedLine(self)
        layout.addWidget(self.unsaved_line)

        buttons = QHBoxLayout()
        buttons.addStretch()
        self.save_btn = QPushButton("Lưu", self)
        self.cancel_btn = QPushButton("Đóng", self)
        buttons.addWidget(self.save_btn)
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)
        self.save_btn.clicked.connect(self._save)
        self.cancel_btn.clicked.connect(self.reject)

    def _target_wallet(self) -> str:
        source = self.from_combo.currentData()
        return next(value for value in WALLET_LABELS if value != source)

    def _show_target(self, *_args) -> None:
        self.to_label.setText(WALLET_LABELS[self._target_wallet()])

    @in_background("Đang lưu…", done="Đã lưu")
    def _save(self) -> None:
        self.unsaved_line.clear()
        try:
            amount = self.amount_edit.money_value()
            if amount is None or amount <= 0:
                raise WalletTransferValidationError("Số tiền phải lớn hơn 0.")
            content = {
                "transfer_date": self.date_edit.date().toPython(),
                "from_wallet": self.from_combo.currentData(),
                "to_wallet": self._target_wallet(),
                "amount": amount,
                "note": self.note_edit.toPlainText().strip() or None,
            }
            if content != self._sent and not (yield from self._accepts_balance(content)):
                return
            self._sent = content
            yield lambda: self._service.create_transfer(**content, idempotency_key=self._submission_key)
            self.accept()
        except WalletTransferValidationError as exc:
            QMessageBox.warning(self, "Chưa lưu được", str(exc))
        except Exception as exc:
            logger.exception("Save wallet transfer failed")
            if not self.unsaved_line.explain(exc):
                QMessageBox.critical(self, "Lỗi", str(exc))

    def _accepts_balance(self, content: dict) -> Generator[Any, Any, bool]:
        """Ask before the source wallet goes below zero; an unknown balance is no zero."""
        expected = yield lambda: self._service.get_expected_balance(
            content["from_wallet"], content["transfer_date"]
        )
        if expected is None or expected >= content["amount"]:
            return True
        answer = QMessageBox.question(
            self,
            "Số dư dự kiến bị âm",
            f"Ví {WALLET_LABELS[content['from_wallet']]} trong kỳ này dự kiến còn "
            f"{format_money(expected)}. Sau khi chuyển sẽ là "
            f"{format_money(expected - content['amount'])}.\n\nBạn vẫn muốn lưu?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes


__all__ = ["WALLET_LABELS", "WalletTransferFormDialog"]
