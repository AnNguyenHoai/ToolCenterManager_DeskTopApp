# -*- coding: utf-8 -*-
"""What the lists of Finance have in common: their filters and their head."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import date
from typing import Optional

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import QDateEdit, QHBoxLayout, QLabel, QSizePolicy, QWidget

from centermanager.models.income import Income
from centermanager.services.expense_service import ExpenseService
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.foundation import Button, ButtonVariant, Input, Select
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.words import wallet_text

INCOME_STATUS_WORDS = {Income.STATUS_ACTIVE: "Đang hiệu lực", Income.STATUS_VOIDED: "Đã hủy"}
PERSONAL_ACCOUNT = "Tài khoản cá nhân"


def expense_source_text(expense) -> str:
    """Whose money it was, and how it was paid."""
    method = expense.payment_method
    if ExpenseService.is_personal_method(method):
        return PERSONAL_ACCOUNT
    label = wallet_text(method)
    return f"{label} (hoàn trả)" if getattr(expense, "funding_source", None) == "PERSONAL" else label


def expense_status_text(expense) -> str:
    funding = getattr(expense, "funding_source", None)
    if funding == "PERSONAL":
        return "Chưa hoàn trả" if expense.status == "Pending" else "Đã hoàn trả"
    if funding == "COMPANY":
        return "Đã chi"
    return {"Pending": "Chờ xem lại", "Completed": "Đã chi", "Paid": "Đã chi"}.get(
        expense.status, expense.status
    )


def income_status_text(status: str) -> str:
    return INCOME_STATUS_WORDS.get(status, status)


class FinanceSearch(Input):
    """The words to look for; grows with the window."""

    search_changed = Signal(str)

    def __init__(self, placeholder: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(placeholder, clearable=True, parent=parent)
        self.setMinimumWidth(200)
        self.setMaximumWidth(360)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(placeholder)
        self.textChanged.connect(self.search_changed)


def choice_box(
    name: str, options: Iterable[tuple[str, object]], changed: Callable, parent: QWidget,
) -> Select:
    """A filter. Its first option says what it is about: “Mọi lớp”."""
    box = Select(list(options), parent=parent)
    box.setAccessibleName(name)
    box.setToolTip(name)
    box.currentIndexChanged.connect(changed)
    return box


class DateRange(QWidget):
    """From one day to another, both included."""

    def __init__(self, changed: Callable, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(SPACING["sm"])
        self.first, self.last = QDateEdit(self), QDateEdit(self)
        for text, name, box in (("Từ", "Từ ngày", self.first), ("đến", "Đến ngày", self.last)):
            box.setCalendarPopup(True)
            box.setDisplayFormat("dd/MM/yyyy")
            box.setAccessibleName(name)
            row.addWidget(set_role(QLabel(text, self), "quiet"))
            row.addWidget(box)
        self.reset(None, None)
        for box in (self.first, self.last):
            box.dateChanged.connect(changed)

    def reset(self, first: Optional[date], last: Optional[date]) -> None:
        """Without telling anybody; without a period the last 30 days."""
        today = QDate.currentDate()
        for box, day, other in (
            (self.first, first, today.addDays(-30)), (self.last, last, today),
        ):
            previous = box.blockSignals(True)
            box.setDate(other if day is None else QDate(day.year, day.month, day.day))
            box.blockSignals(previous)


def clear_button(clear: Callable[[], None], parent: QWidget) -> Button:
    button = Button("Xóa bộ lọc", variant=ButtonVariant.GHOST, parent=parent)
    button.clicked.connect(lambda _checked=False: clear())
    return button


__all__ = [
    "INCOME_STATUS_WORDS", "PERSONAL_ACCOUNT", "DateRange", "FinanceSearch", "choice_box",
    "clear_button", "expense_source_text", "expense_status_text", "income_status_text",
]
