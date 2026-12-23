# -*- coding: utf-8 -*-
"""Wording for a failed save that may in fact have been stored."""
from __future__ import annotations

from typing import Optional

from centermanager.client import WriteOutcomeUnknown

OUTCOME_UNKNOWN_TEXT = (
    "Chưa chắc đã lưu: mất kết nối khi đang chờ máy chủ trả lời. "
    "Hãy tải lại để kiểm tra trước khi lưu lần nữa."
)


def save_error_text(error: Optional[BaseException], default: str) -> str:
    """Never tell the user that nothing was saved when that is not known."""
    return OUTCOME_UNKNOWN_TEXT if isinstance(error, WriteOutcomeUnknown) else default


__all__ = ["OUTCOME_UNKNOWN_TEXT", "save_error_text"]
