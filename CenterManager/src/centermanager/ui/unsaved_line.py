# -*- coding: utf-8 -*-
"""One line inside an open form about a save that the server did not confirm.

The banner of the main window is behind an open form and cannot be used while
the form is modal, so the form itself says what happened to its content. If
somebody else has changed the data since the form was opened, the line also
offers to load the new version; there is no way to overwrite it (D-017).
"""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Optional, TypeVar

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from centermanager.client import (
    RemoteHTTPError,
    ServerUnavailable,
    SessionExpired,
    WriteOutcomeUnknown,
)
from centermanager.services.exceptions import ConcurrentModificationError
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import RADIUS, SPACING, STATES, TYPOGRAPHY
from centermanager.ui.remote_errors import UPGRADE_REQUIRED, shown_by_main_window
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT

logger = logging.getLogger(__name__)

RELOAD_LABEL = "Tải bản mới"
RELOAD_QUESTION = (
    "Nội dung bạn đang nhập trong form sẽ được thay bằng dữ liệu mới nhất. "
    "Bạn có muốn tải bản mới không?"
)
CONFLICT_REASON = "dữ liệu đã được người khác thay đổi."
_NOT_RELOADED = "Chưa tải được bản mới"

_Row = TypeVar("_Row")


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


def found(row: Optional[_Row]) -> _Row:
    """``row``, for services that return None for a row that does not exist."""
    if row is None:
        raise LookupError("dữ liệu này không còn nữa.")
    return row


class UnsavedLine(QFrame):
    """Hidden until a save fails for a reason that the form can explain."""

    def __init__(
        self, parent: Optional[QWidget] = None, *, instead_of: Optional[QWidget] = None,
        reload: Optional[Callable[[], object]] = None,
    ) -> None:
        """``instead_of`` is hidden while the line is shown, where room is scarce.

        ``reload`` fills the form again from the service, for a form that edits a row
        that somebody else may change. It reads before it changes the form and raises
        if it cannot read, so that the entered content is never lost for nothing. It may
        be started again for each call that it makes.
        """
        super().__init__(parent)
        self._instead_of = instead_of
        self._reload = reload
        danger = STATES["danger"]
        self.setObjectName("UnsavedLine")
        self.setStyleSheet(
            f"QFrame#UnsavedLine {{ background: {danger['background']}; "
            f"border: 1px solid {danger['border']}; border-radius: {RADIUS['md']}px; }}"
            f"QLabel#UnsavedText {{ color: {danger['foreground']}; background: transparent; "
            f"border: none; font-size: {TYPOGRAPHY['body_small']}px; }}"
        )
        self._label = QLabel(self)
        self._label.setObjectName("UnsavedText")
        self._label.setWordWrap(True)
        self.reload_button = QPushButton(RELOAD_LABEL, self)
        self.reload_button.setAutoDefault(False)  # Enter must not replace the content
        self.reload_button.clicked.connect(self._ask_and_reload)
        self.reload_button.hide()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*[SPACING["sm"]] * 4)
        layout.setSpacing(SPACING["sm"])
        layout.addWidget(self._label, 1)
        layout.addWidget(self.reload_button)
        self.hide()

    def text(self) -> str:
        return self._label.text()

    def clear(self) -> None:
        """Forget the last attempt; call it when the user tries again."""
        self._label.clear()
        self.reload_button.hide()
        self.setMinimumHeight(0)
        if self._instead_of is not None and not self.isHidden():
            self._instead_of.show()
        self.hide()

    def explain(self, error: BaseException, action: Optional[str] = None) -> bool:
        """Show the line for a connection, session or server problem or a conflict.

        Returns False, and shows nothing, for every other error and in local
        mode: the form then reports the error as it always did.
        """
        if isinstance(error, ConcurrentModificationError) and self._reload is not None:
            self._show(f"{action or 'Chưa lưu'}: {CONFLICT_REASON}", offer_reload=True)
            return True
        if not shown_by_main_window(error):
            return False
        self._show(unsaved_text(error, action))
        return True

    def _show(self, text: str, *, offer_reload: bool = False) -> None:
        self._label.setText(text)
        self.reload_button.setVisible(offer_reload)
        if self._instead_of is not None:
            self._instead_of.hide()
        # Before its first layout a label is very narrow, and so wrongly high.
        self.resize(self.window().width(), self.height())
        self._keep_readable()
        self.show()

    @in_background("Đang tải…", button="reload_button")
    def _ask_and_reload(self) -> None:
        answer = QMessageBox.question(
            self, RELOAD_LABEL, RELOAD_QUESTION,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            yield self._reload
        except Exception as exc:
            logger.exception("Could not read the changed data again")
            self._show(
                unsaved_text(exc, _NOT_RELOADED) if shown_by_main_window(exc)
                else f"{_NOT_RELOADED}: {exc}",
                offer_reload=True,
            )
            return
        self.clear()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._keep_readable()

    def _keep_readable(self) -> None:
        """A crowded layout would squeeze wrapped text to an unreadable strip."""
        if self.text():
            self.setMinimumHeight(self.heightForWidth(self.width()))


__all__ = [
    "CONFLICT_REASON", "RELOAD_LABEL", "RELOAD_QUESTION", "UnsavedLine", "found", "unsaved_text",
]
