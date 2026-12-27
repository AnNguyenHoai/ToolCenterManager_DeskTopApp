# -*- coding: utf-8 -*-
"""Whether an Income was issued an invoice (FEAT-017, D-026).

The answer is a label on the Income. It changes no total, wallet balance or debt,
and does not decide which income may go without an invoice.
"""
from __future__ import annotations

from typing import Optional

INVOICED = "INVOICED"
NOT_INVOICED = "NOT_INVOICED"
# A filter only. Income from before the label holds NULL, which is never guessed.
UNCLASSIFIED = "UNCLASSIFIED"

INVOICE_CHOICES = ((INVOICED, "Có hóa đơn"), (NOT_INVOICED, "Không hóa đơn"))
UNCLASSIFIED_LABEL = "Chưa phân loại"
_LABELS = dict(INVOICE_CHOICES)

INVOICE_CHOICE_MISSING = "Chưa chọn \"Hóa đơn\": Có hóa đơn hay Không hóa đơn."
# The caller may be a version from before the label, which shows this to its user.
INVOICE_REQUIRED = (
    f"{INVOICE_CHOICE_MISSING} Nếu màn hình không có mục này, hãy cập nhật ứng dụng lên bản mới."
)


class InvoiceStatusError(ValueError):
    """The value is missing or is none of the two answers."""


def validate_invoice_status(value: Optional[str]) -> str:
    """One of the two answers; a missing one is refused, never assumed."""
    if value is None or value == "":
        raise InvoiceStatusError(INVOICE_REQUIRED)
    if value not in _LABELS:
        raise InvoiceStatusError("Mục \"Hóa đơn\" chỉ nhận Có hóa đơn hoặc Không hóa đơn.")
    return value


def validate_invoice_filter(value: Optional[str]) -> Optional[str]:
    if value is not None and value != UNCLASSIFIED and value not in _LABELS:
        raise InvoiceStatusError(f"Unsupported invoice filter: {value!r}.")
    return value


def invoice_label(value: Optional[str]) -> str:
    return UNCLASSIFIED_LABEL if value is None else _LABELS[value]
