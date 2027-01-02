# -*- coding: utf-8 -*-
"""The strip above the pages: editing in the local app, and short messages.

In the local app one person edits at a time, so the strip says who does and holds "Bắt đầu
sửa" and "Kết thúc sửa". In server mode there are no edit sessions and nothing of it shows.
The operation signals wrap existing MainWindow slots; the strip never claims success of a
domain operation itself.
"""
from __future__ import annotations

import re
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QSizePolicy, QVBoxLayout, QWidget,
)

from centermanager.ui.design_system.desktop import ElidedLabel, set_role
from centermanager.ui.design_system.feedback import (
    FeedbackController,
    FeedbackHost,
    FeedbackRequest,
)
from centermanager.ui.design_system.foundation import Badge, Button, ComponentSize
from centermanager.ui.design_system.motion import Spinner
from centermanager.ui.design_system.page import MoreButton
from centermanager.ui.design_system.tokens import COLORS, COMPONENT_METRICS, SPACING

# The states of an edit session come from MainWindow in English, which the logic around
# them compares; only here do they become words for the user.
_WORDS = {
    "READ": "Chỉ xem",
    "WRITE": "Đang sửa",
    "FINISHING": "Đang kết thúc",
    "CONFLICT": "Có xung đột",
    "RECOVERY": "Cần khôi phục",
    "No active editor": "Chưa có ai sửa",
    "You are editing": "Bạn đang sửa",
    "Finishing your edit session": "Đang kết thúc phiên sửa của bạn",
    "Unable to verify WRITE authority": "Chưa xác nhận được quyền sửa",
    "WRITE lease safety window": "Quyền sửa sắp hết hạn",
    "Resolve before editing": "Cần xử lý trước khi sửa",
    "Inspect preserved local work before synchronization":
        "Cần xem lại phần việc còn giữ trên máy này",
    "Ready": "Sẵn sàng",
    "Editing": "Đang sửa",
    "Offline READ - cached data": "Không có mạng, đang xem dữ liệu đã tải",
    "Local data protected - recovery required": "Dữ liệu trên máy được giữ lại, cần khôi phục",
    "Finishing...": "Đang kết thúc…",
    "Waiting for collaboration...": "Đang chờ đồng bộ…",
    "Published - releasing edit lock": "Đã đồng bộ, đang trả quyền sửa",
    "Data changed on another computer": "Dữ liệu đã thay đổi ở máy khác",
    "Preparing edit access…": "Đang xin quyền sửa…",
    "Saving and syncing changes…": "Đang lưu và đồng bộ…",
    "Start editing": "Bắt đầu sửa",
    "Finish editing": "Kết thúc sửa",
}


def in_words(text: str) -> str:
    """What the user reads for a state of the edit session."""
    text = (text or "").strip()
    for mark in ("✏️ ", "🔒 ", "● ", "✓ ", "⚠️ "):
        text = text.removeprefix(mark)
    if text in _WORDS:
        return _WORDS[text]
    text = re.sub(r"^(.+) is editing$", r"\1 đang sửa", text)
    return re.sub(r"^Waiting \(pos (\d+)\)", r"Đang chờ (thứ \1)", text)


class _StateBadge(Badge):
    """A state of the edit session, always with its words."""

    _TONES = {"neutral", "info", "success", "warning", "danger"}

    def setText(self, text: str) -> None:  # noqa: N802 - Qt name
        super().setText(in_words(text))

    def set_tone(self, tone: str) -> None:
        super().set_tone(tone if tone in self._TONES else "neutral")


class StatusLine(ElidedLabel):
    """Short messages that used to stand at the lower edge of the window."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent=parent)
        set_role(self, "quiet")
        self._clearing = QTimer(self)
        self._clearing.setSingleShot(True)
        self._clearing.timeout.connect(self.clearMessage)

    def showMessage(self, text: str, timeout: int = 0) -> None:  # noqa: N802 - as QStatusBar
        self._clearing.stop()
        self.setText(text)
        if timeout > 0:
            self._clearing.start(timeout)

    def clearMessage(self) -> None:  # noqa: N802 - as QStatusBar
        self._clearing.stop()
        self.setText("")

    def currentMessage(self) -> str:  # noqa: N802 - as QStatusBar
        return self.text()


class ApplicationTopBar(QFrame):
    """The edit strip of the local app, with the host of short messages below it."""

    start_edit_requested = Signal()
    finish_edit_requested = Signal()
    cancel_edit_requested = Signal()

    def __init__(
        self,
        *,
        feedback_controller: Optional[FeedbackController] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("ApplicationTopBar")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self._editing_operation_id: Optional[str] = None
        self._mode = "READ"
        self._editor_text = "No active editor"
        self._transaction_text = "Ready"
        self._waiting_request_count = 0
        self._next_waiting_username = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.edit_strip = self._build_edit_strip()
        layout.addWidget(self.edit_strip)
        self.feedback_controller = feedback_controller or FeedbackController(self)
        self.feedback_host = FeedbackHost(self.feedback_controller, parent=self)
        layout.addWidget(self.feedback_host)
        self.setStyleSheet(
            f"""
            QFrame#ApplicationTopBar {{ background: transparent; border: none; }}
            QFrame#EditStrip {{
                background: {COLORS['surface_app']};
                border: none;
                border-bottom: 1px solid {COLORS['border_default']};
            }}
            """
        )
        # Names that MainWindow and older observers use.
        self.mode_label = self.mode_badge
        self.waiting_indicator = self.editor_badge
        self.tx_state_label = self.transaction_label
        self.start_edit_btn = self.start_edit_button
        self.finish_edit_btn = self.finish_edit_button
        self.cancel_btn = self.cancel_edit_button
        self._refresh_guidance()

    def _build_edit_strip(self) -> QFrame:
        strip = QFrame(self)
        strip.setObjectName("EditStrip")
        strip.setFixedHeight(COMPONENT_METRICS["edit_strip_height"])
        row = QHBoxLayout(strip)
        row.setContentsMargins(SPACING["xl"], 0, SPACING["xl"], 0)
        row.setSpacing(SPACING["sm"])

        self.mode_badge = _StateBadge("READ", tone="info", parent=strip)
        self.mode_badge.setAccessibleName("Chế độ xem hay sửa")
        self.editor_badge = _StateBadge("No active editor", tone="info", parent=strip)
        self.editor_badge.setAccessibleName("Ai đang sửa")
        self.transaction_label = _StateBadge("Ready", tone="success", parent=strip)
        self.waiting_request_badge = _StateBadge("", tone="warning", parent=strip)
        self.waiting_request_badge.setAccessibleName("Số người đang chờ sửa")
        self.waiting_request_badge.setVisible(False)
        for badge in (
            self.mode_badge, self.editor_badge, self.transaction_label, self.waiting_request_badge
        ):
            row.addWidget(badge)
        self.activity_indicator = Spinner(18, strip)
        self.activity_indicator.hide()
        row.addWidget(self.activity_indicator)

        self.guidance_label = ElidedLabel(parent=strip)
        set_role(self.guidance_label, "quiet")
        row.addWidget(self.guidance_label, 1)
        self.status_line = StatusLine(strip)
        row.addWidget(self.status_line)

        self.start_edit_button = Button("Bắt đầu sửa", size=ComponentSize.SMALL, parent=strip)
        self.finish_edit_button = Button(
            "Kết thúc sửa", variant="accent", size=ComponentSize.SMALL, parent=strip
        )
        self.cancel_edit_button = Button(
            "Hủy yêu cầu", variant="ghost", size=ComponentSize.SMALL, parent=strip
        )
        self.finish_edit_button.setVisible(False)
        self.cancel_edit_button.setVisible(False)
        self.start_edit_button.clicked.connect(self._request_start_editing)
        self.finish_edit_button.clicked.connect(self._request_finish_editing)
        self.cancel_edit_button.clicked.connect(self.cancel_edit_requested.emit)
        for button in (self.start_edit_button, self.finish_edit_button, self.cancel_edit_button):
            row.addWidget(button)
        return strip

    def add_menu(self, title: str) -> QMenu:
        """A menu at the right end of the strip, for what belongs to this computer."""
        button = MoreButton(title, parent=self.edit_strip)
        button.set_size(ComponentSize.SMALL)
        button.setToolTip("")
        self.edit_strip.layout().addWidget(button)
        return button.actions_menu

    def use_server_mode(self) -> None:
        """Every save goes to the server, so hide everything about edit sessions."""
        self.edit_strip.hide()

    def _refresh_guidance(self) -> None:
        mode = self._mode.upper()
        tx = self._transaction_text.lower()

        if "conflict" in mode or "changed on another" in tx:
            message = "Dữ liệu đã thay đổi ở máy khác. Hãy tải lại trước khi làm tiếp."
        elif "recover" in tx or "recovery" in tx or "paused" in tx or "stale" in tx:
            message = "Việc sửa đang tạm dừng. Hãy khôi phục phiên sửa trước khi đổi thêm dữ liệu."
        elif "finish" in tx or "saving" in tx or "publishing" in tx:
            message = "Đang lưu và đồng bộ thay đổi. Đừng đóng ứng dụng."
        elif "waiting" in tx:
            # Queue presence alone does not prove a competing editor exists.
            # Remote authority may be verifying lease/queue CAS or retrying handoff.
            if "no active editor" in self._editor_text.lower():
                message = (
                    "Yêu cầu sửa của bạn đang chờ. Chưa thấy ai đang sửa; "
                    "hệ thống còn kiểm tra khóa và chuyển lượt."
                )
            else:
                message = (
                    "Yêu cầu sửa của bạn đang chờ. Bạn được sửa sau khi "
                    "hệ thống kiểm tra xong khóa và dữ liệu mới nhất."
                )
        elif "failed" in tx or "offline" in tx:
            message = "Thay đổi chưa đồng bộ xong. Hãy xem lại tình trạng trước khi làm tiếp."
        elif (mode == "WRITE" or tx == "editing") and self._waiting_request_count > 0:
            if self._waiting_request_count == 1 and self._next_waiting_username:
                message = (
                    f"{self._next_waiting_username} đang chờ được sửa. "
                    "Bấm Kết thúc sửa khi bạn sẵn sàng chuyển lượt."
                )
            elif self._next_waiting_username:
                message = (
                    f"{self._waiting_request_count} người đang chờ được sửa, "
                    f"tiếp theo là {self._next_waiting_username}. Bấm Kết thúc sửa khi sẵn sàng."
                )
            else:
                message = (
                    f"{self._waiting_request_count} người đang chờ được sửa. "
                    "Bấm Kết thúc sửa khi bạn sẵn sàng chuyển lượt."
                )
        elif mode == "WRITE" or tx == "editing":
            message = "Sửa xong, hãy bấm Kết thúc sửa để lưu và đồng bộ thay đổi."
        else:
            message = "Bấm Bắt đầu sửa khi cần thay đổi dữ liệu. Xem thì không cần."
        self.guidance_label.setText(message)

    def _start_activity(self, message: str) -> None:
        """Show that something goes on, without claiming how far it is."""
        self.activity_indicator.show()
        self.set_transaction_text(message)

    def _stop_activity(self) -> None:
        self.activity_indicator.hide()

    def _request_start_editing(self) -> None:
        self._run_edit_operation("start-editing", "Preparing edit access…", self.start_edit_requested)

    def _request_finish_editing(self) -> None:
        self._run_edit_operation("finish-editing", "Saving and syncing changes…", self.finish_edit_requested)

    def _run_edit_operation(self, operation_id: str, message: str, signal) -> bool:
        """Project routine busy state inline; FeedbackHost is not used here."""
        if self._editing_operation_id is not None:
            return False
        self._editing_operation_id = operation_id
        if hasattr(self, "_start_activity"):
            self._start_activity(message)
        else:
            self.set_transaction_text(message)
        for button in (self.start_edit_button, self.finish_edit_button, self.cancel_edit_button):
            button.setEnabled(False)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        try:
            signal.emit()
            return True
        finally:
            QApplication.restoreOverrideCursor()
            self._editing_operation_id = None
            if hasattr(self, "_stop_activity"):
                self._stop_activity()
            waiting = self.start_edit_button.text().strip().lower().startswith("waiting")
            self.start_edit_button.setEnabled(not waiting)
            self.finish_edit_button.setEnabled(True)
            self.cancel_edit_button.setEnabled(True)

    def set_mode(self, mode: str, tone: str = "neutral") -> None:
        self._mode = mode
        self.mode_badge.setText(mode)
        self.mode_badge.set_tone("info" if tone == "neutral" else tone)
        self._refresh_guidance()

    def set_editor_state(self, text: str, tone: str = "neutral") -> None:
        self._editor_text = text
        self.editor_badge.setText(text)
        self.editor_badge.set_tone("info" if tone == "neutral" else tone)
        self._refresh_guidance()

    def set_transaction_text(self, text: str) -> None:
        self._transaction_text = text
        self.transaction_label.setText(text)
        lower = text.lower()
        if any(part in lower for part in ("failed", "conflict", "changed on another")):
            tone = "danger"
        elif any(part in lower for part in ("waiting", "finishing", "saving", "preparing", "publishing", "paused", "recovery")):
            tone = "warning"
        elif any(part in lower for part in ("ready", "editing", "published")):
            tone = "success"
        else:
            tone = "info"
        self.transaction_label.set_tone(tone)
        self._refresh_guidance()

    def set_waiting_requests(self, count: int, next_username: str = "") -> None:
        self._waiting_request_count = max(0, int(count or 0))
        self._next_waiting_username = (next_username or "").strip()
        if self._waiting_request_count > 0:
            label = (
                f"{self._waiting_request_count} người đang chờ"
            )
            self.waiting_request_badge.setText(label)
            self.waiting_request_badge.set_tone("warning")
            self.waiting_request_badge.setVisible(True)
        else:
            self.waiting_request_badge.setVisible(False)
        self._refresh_guidance()

    # ---- UI-PROD-07 feedback API ----
    def show_feedback(self, request: FeedbackRequest) -> FeedbackRequest:
        return self.feedback_controller.publish(request)

    def notify_info(self, message: str, **kwargs) -> FeedbackRequest:
        return self.feedback_controller.info(message, **kwargs)

    def notify_success(self, message: str, **kwargs) -> FeedbackRequest:
        return self.feedback_controller.success(message, **kwargs)

    def notify_warning(self, message: str, **kwargs) -> FeedbackRequest:
        return self.feedback_controller.warning(message, **kwargs)

    def notify_error(self, message: str, **kwargs) -> FeedbackRequest:
        return self.feedback_controller.error(message, **kwargs)

    def begin_operation(self, operation_id: str, message: str = "Đang xử lý…") -> bool:
        return self.feedback_controller.begin_operation(operation_id, message)

    def finish_operation(self, operation_id: str) -> bool:
        return self.feedback_controller.finish_operation(operation_id)


__all__ = ["ApplicationTopBar", "StatusLine", "in_words"]
