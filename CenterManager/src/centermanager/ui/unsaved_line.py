# -*- coding: utf-8 -*-
"""One line inside an open form about a save that the server did not confirm.

The banner of the main window is behind an open form and cannot be used while
the form is modal, so the form itself says what happened to its content.
"""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import QLabel, QWidget

from centermanager.client import (
    RemoteHTTPError,
    ServerUnavailable,
    SessionExpired,
    WriteOutcomeUnknown,
)
from centermanager.ui.design_system.tokens import RADIUS, SPACING, STATES, TYPOGRAPHY
from centermanager.ui.remote_errors import UPGRADE_REQUIRED, shown_by_main_window
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT


def unsaved_text(error: BaseException, action: Optional[str] = None) -> str:
    """Text for an error that ``shown_by_main_window`` accepts.

    ``action`` says what was not done ("Chưa xóa") when the user pressed
    something else than the save button of a form.
    """
    if isinstance(error, WriteOutcomeUnknown):
        return OUTCOME_UNKNOWN_TEXT
    status = error.status_code if isinstance(error, RemoteHTTPError) else None
    if isinstance(error, SessionExpired):
        reason, remedy = "phiên đăng nhập đã hết hạn", "đăng nhập lại"
    elif isinstance(error, ServerUnavailable):
        reason, remedy = "mất kết nối tới máy chủ", "kiểm tra mạng"
    elif status == UPGRADE_REQUIRED:
        reason, remedy = "phiên bản CenterManager này đã cũ", "cập nhật ứng dụng"
        if action is None:
            return (
                f"Chưa lưu: {reason}. Nội dung vẫn còn trong form, "
                f"hãy chép lại trước khi {remedy}."
            )
    else:
        reason, remedy = f"máy chủ gặp lỗi (mã {status})", "chờ một lát"
    if action is None:
        return f"Chưa lưu: {reason}. Nội dung vẫn còn trong form, {remedy} rồi bấm Lưu lại."
    return f"{action}: {reason}. Hãy {remedy} rồi thử lại."


class UnsavedLine(QLabel):
    """Hidden until a save fails for a reason that the main window reports."""

    def __init__(
        self, parent: Optional[QWidget] = None, *, instead_of: Optional[QWidget] = None
    ) -> None:
        """``instead_of`` is hidden while the line is shown, where room is scarce."""
        super().__init__(parent)
        self._instead_of = instead_of
        danger = STATES["danger"]
        self.setObjectName("UnsavedLine")
        self.setWordWrap(True)
        self.setStyleSheet(
            f"QLabel#UnsavedLine {{ color: {danger['foreground']}; "
            f"background: {danger['background']}; border: 1px solid {danger['border']}; "
            f"border-radius: {RADIUS['md']}px; padding: {SPACING['sm']}px; "
            f"font-size: {TYPOGRAPHY['body_small']}px; }}"
        )
        self.hide()

    def clear(self) -> None:
        """Forget the last attempt; call it when the user tries again."""
        super().clear()
        self.setMinimumHeight(0)
        if self._instead_of is not None and not self.isHidden():
            self._instead_of.show()
        self.hide()

    def explain(self, error: BaseException, action: Optional[str] = None) -> bool:
        """Show the line for a connection, session or server problem.

        Returns False, and shows nothing, for every other error and in local
        mode: the form then reports the error as it always did.
        """
        if not shown_by_main_window(error):
            return False
        self.setText(unsaved_text(error, action))
        if self._instead_of is not None:
            self._instead_of.hide()
        # Before its first layout a label is very narrow, and so wrongly high.
        self.resize(self.window().width(), self.height())
        self._keep_readable()
        self.show()
        return True

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._keep_readable()

    def _keep_readable(self) -> None:
        """A crowded layout would squeeze wrapped text to an unreadable strip."""
        if self.text():
            self.setMinimumHeight(self.heightForWidth(self.width()))


__all__ = ["UnsavedLine", "unsaved_text"]
