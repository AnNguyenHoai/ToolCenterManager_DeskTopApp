# -*- coding: utf-8 -*-
"""Asks for the address of the server, before the sign-in."""
from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from centermanager.client.server_address import (
    ServerCheckError,
    ServerProblem,
    check_server,
    parse_server_address,
    server_display_name,
)
from centermanager.core.version import APPLICATION_VERSION
from centermanager.ui.background import run_in_background
from centermanager.ui.design_system.desktop import set_role, use_app_style
from centermanager.ui.design_system.foundation import AppDialog
from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.sign_in_page import (
    FIELD_STYLE, LARGE_WINDOW_FLAGS, LARGE_WINDOW_MINIMUM, BusyButton, SignInPage, card_layout,
    card_title,
)

logger = logging.getLogger(__name__)

INVALID_ADDRESS_TEXT = (
    "Địa chỉ không hợp lệ. Nhập tên máy chủ, ví dụ app.example.com. "
    "Máy chủ phải dùng HTTPS."
)
CHECKING_TEXT = "Đang kiểm tra kết nối…"
UNEXPECTED_TEXT = "Không kiểm tra được máy chủ. Hãy thử lại hoặc báo quản trị viên."
PROBLEM_TEXTS = {
    ServerProblem.NOT_FOUND: (
        "Không tìm thấy địa chỉ này. Kiểm tra lại chính tả và kết nối mạng của máy."
    ),
    ServerProblem.NO_CONNECTION: (
        "Không kết nối được tới máy chủ. Kiểm tra mạng, hoặc máy chủ đang tắt."
    ),
    ServerProblem.TIMEOUT: (
        "Hết thời gian chờ mà máy chủ chưa trả lời. Kiểm tra mạng rồi thử lại."
    ),
    ServerProblem.BAD_CERTIFICATE: (
        "Chứng chỉ bảo mật của máy chủ không hợp lệ nên app không kết nối. "
        "Kiểm tra ngày giờ của máy tính; nếu vẫn lỗi, hãy báo quản trị viên."
    ),
    ServerProblem.NOT_CENTERMANAGER: (
        "Địa chỉ này có trả lời nhưng không phải máy chủ CenterManager. "
        "Kiểm tra lại địa chỉ."
    ),
    ServerProblem.SERVER_FAILING: (
        "Máy chủ đang gặp lỗi. Hãy thử lại sau ít phút hoặc báo quản trị viên."
    ),
}


class RemoteServerDialog(AppDialog):
    """Accepted only with an address where a CenterManager server has just answered."""

    def __init__(
        self,
        *,
        address: str = "",
        problem: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._server_url: Optional[str] = None
        # The check whose answer counts; closing the dialog drops it.
        self._check: Optional[object] = None

        use_app_style()
        self.setWindowTitle("AnTechKids - Máy chủ")
        self.setWindowFlags(LARGE_WINDOW_FLAGS)
        self.setMinimumSize(*LARGE_WINDOW_MINIMUM)
        self.page = SignInPage(self)
        outside = QVBoxLayout(self)
        outside.setContentsMargins(0, 0, 0, 0)
        outside.addWidget(self.page)

        content = QWidget(self.page.card)
        layout = card_layout(content)
        layout.addWidget(card_title("Địa chỉ máy chủ", content))
        hint = set_role(
            QLabel("Nhập địa chỉ do quản trị viên cung cấp. App chỉ hỏi một lần."), "quiet"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addSpacing(SPACING["xs"])
        layout.addWidget(set_role(QLabel("Địa chỉ"), "strong"))
        self.address_edit = QLineEdit(address)
        self.address_edit.setPlaceholderText("app.example.com")
        self.address_edit.setAccessibleName("Địa chỉ máy chủ")
        self.address_edit.setStyleSheet(FIELD_STYLE)
        layout.addWidget(self.address_edit)
        self.status_label = QLabel()
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        # Room for the longest text, so the card does not jump.
        self.status_label.setMinimumHeight(self.fontMetrics().lineSpacing() * 4)
        layout.addWidget(self.status_label)
        layout.addStretch()

        self.check_button = BusyButton("Kiểm tra kết nối", content)
        self.continue_button = BusyButton("Tiếp tục", content)
        self.cancel_button = set_role(QPushButton("Hủy", content), "link")
        self.cancel_button.setAutoDefault(False)
        for button in (self.check_button, self.continue_button, self.cancel_button):
            layout.addWidget(button)
        self.page.add(content)

        self.address_edit.textEdited.connect(self._address_edited)
        self.check_button.clicked.connect(self.check_connection)
        self.continue_button.clicked.connect(self.accept)
        self.cancel_button.clicked.connect(self.reject)
        self._show("problem" if problem else "", problem or "")
        self.address_edit.setFocus()

    @property
    def server_url(self) -> Optional[str]:
        """The address that was checked, None before that."""
        return self._server_url

    def check_connection(self) -> None:
        self._server_url = None
        try:
            url = parse_server_address(self.address_edit.text())
        except ValueError:
            self._show("problem", INVALID_ADDRESS_TEXT)
            self.address_edit.setFocus()
            return
        check = self._check = object()
        self._show("checking", CHECKING_TEXT)

        def answered(_result) -> None:
            if self._check is check:
                self._check = None
                self._server_url = url
                self._show("ok", f"Đã kết nối được máy chủ {server_display_name(url)}.")
                self.continue_button.setFocus()

        def failed(error: Exception) -> None:
            if self._check is not check:
                return
            self._check = None
            if isinstance(error, ServerCheckError):
                text = PROBLEM_TEXTS[error.problem]
            else:
                logger.error("The check of the server failed: %s", type(error).__name__)
                text = UNEXPECTED_TEXT
            self._show("problem", text)
            self.address_edit.setFocus()

        run_in_background(self, lambda: check_server(url, APPLICATION_VERSION), answered, failed)

    def done(self, result: int) -> None:
        self._check = None
        super().done(result)

    def _address_edited(self) -> None:
        self._server_url = None
        self._show("", "")

    def _show(self, state: str, text: str) -> None:
        set_role(self.status_label, {"problem": "error", "ok": "done"}.get(state, "quiet"))
        self.status_label.setText(text)
        checking, checked = state == "checking", state == "ok"
        self.address_edit.setReadOnly(checking)
        self.check_button.set_busy("Đang kiểm tra…" if checking else None)
        self.continue_button.setEnabled(checked)
        # One button at a time: the one for the next step.
        self.check_button.setVisible(not checked)
        self.continue_button.setVisible(checked)
        # Enter does the next step.
        self.check_button.setDefault(not checked)
        self.continue_button.setDefault(checked)


__all__ = [
    "CHECKING_TEXT", "INVALID_ADDRESS_TEXT", "PROBLEM_TEXTS", "RemoteServerDialog",
]
