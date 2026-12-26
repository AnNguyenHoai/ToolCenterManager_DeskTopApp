# -*- coding: utf-8 -*-
"""Sign-in dialog for server mode."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton

from centermanager.core.application_identity import DOWNLOAD_PAGE
from centermanager.ui.login_dialog import LoginDialog
from centermanager.ui.remote_errors import UPDATE_REQUIRED_TEXT, connection_error_text


class RemoteLoginDialog(LoginDialog):
    """LoginDialog that explains server problems and can keep the same account."""

    # Result of exec() when the user wants another server; no QDialog.DialogCode.
    CHANGE_SERVER = 2

    def __init__(
        self,
        permission_service,
        *,
        username: Optional[str] = None,
        server_name: Optional[str] = None,
    ) -> None:
        """With ``username``, only that account can continue the open window.

        With ``server_name``, the dialog shows the server and offers to change it.
        """
        super().__init__(permission_service)
        self.error_label.setWordWrap(True)
        self.download_label = QLabel(f'<a href="{DOWNLOAD_PAGE}">Mở trang tải bản mới</a>')
        self.download_label.setOpenExternalLinks(True)
        self.download_label.setVisible(False)
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self.error_label) + 1, self.download_label)
        if server_name is not None:
            self._add_server_line(server_name)
        if username is not None:
            self.username_edit.setText(username)
            self.username_edit.setReadOnly(True)
            self.password_edit.setFocus()

    def _add_server_line(self, server_name: str) -> None:
        self.server_label = QLabel(f"Máy chủ: {server_name}")
        self.server_label.setTextFormat(Qt.TextFormat.PlainText)
        self.server_label.setWordWrap(True)
        self.change_server_button = QPushButton("Đổi máy chủ")
        self.change_server_button.setAutoDefault(False)  # Enter signs in
        self.change_server_button.clicked.connect(lambda: self.done(self.CHANGE_SERVER))
        line = QHBoxLayout()
        line.addWidget(self.server_label, 1)
        line.addWidget(self.change_server_button)
        self.layout().addLayout(line)

    def _show_error(self, message: str) -> None:
        super()._show_error(message)
        self.download_label.setVisible(message == UPDATE_REQUIRED_TEXT)

    def _login_error_text(self, exc: Exception) -> str:
        # RemotePermissionService keeps the HTTP error as the cause.
        return (
            connection_error_text(exc.__cause__)
            or connection_error_text(exc)
            or super()._login_error_text(exc)
        )


__all__ = ["RemoteLoginDialog"]
