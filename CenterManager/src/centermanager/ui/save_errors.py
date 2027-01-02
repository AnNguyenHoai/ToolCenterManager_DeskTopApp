# -*- coding: utf-8 -*-
"""Wording for a failed save that may in fact have been stored."""
from __future__ import annotations

from typing import Optional

from centermanager.client import WriteOutcomeUnknown
from centermanager.ui.words import money_text

OUTCOME_UNKNOWN_TEXT = (
    "Chưa chắc đã lưu: mất kết nối khi đang chờ máy chủ trả lời. "
    "Hãy tải lại để kiểm tra trước khi lưu lần nữa."
)


def save_error_text(error: Optional[BaseException], default: str) -> str:
    """Never tell the user that nothing was saved when that is not known."""
    return OUTCOME_UNKNOWN_TEXT if isinstance(error, WriteOutcomeUnknown) else default


def already_recorded_text(adjustment) -> str:
    """For a repeated refund or credit that an earlier attempt had saved."""
    what = "hoàn học phí" if adjustment.kind == "REFUND" else "giảm trừ học phí"
    return (
        f"Khoản {what} {money_text(adjustment.amount)} này đã được lưu ở lần bấm trước "
        f"(ngày {adjustment.adjustment_date:%d/%m/%Y}). Lần này không ghi thêm khoản nào."
    )


__all__ = ["OUTCOME_UNKNOWN_TEXT", "already_recorded_text", "save_error_text"]
