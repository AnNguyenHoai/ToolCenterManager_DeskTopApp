# -*- coding: utf-8 -*-
"""Shows a temporary password once, with a button to copy it."""
from __future__ import annotations

from typing import Optional

from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)
from centermanager.ui.design_system.foundation import AppDialog

ONCE_TEXT = "Mật khẩu này chỉ hiện một lần. Hãy chép lại trước khi đóng."


class TemporaryPasswordDialog(AppDialog):
    def __init__(
        self, title: str, message: str, password: str, parent: Optional[QWidget] = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        layout = QVBoxLayout(self)
        label = QLabel(message)
        label.setWordWrap(True)
        layout.addWidget(label)

        row = QHBoxLayout()
        self.password_edit = QLineEdit(password)
        self.password_edit.setReadOnly(True)
        self.copy_btn = QPushButton("Chép mật khẩu")
        self.copy_btn.setAutoDefault(False)
        self.copy_btn.clicked.connect(self._copy)
        row.addWidget(self.password_edit, 1)
        row.addWidget(self.copy_btn)
        layout.addLayout(row)

        once = QLabel(ONCE_TEXT)
        once.setWordWrap(True)
        layout.addWidget(once)
        self.close_btn = QPushButton("Đóng")
        self.close_btn.clicked.connect(self.accept)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.close_btn)
        layout.addLayout(buttons)

    def _copy(self) -> None:
        QApplication.clipboard().setText(self.password_edit.text())
        self.copy_btn.setText("Đã chép")


__all__ = ["ONCE_TEXT", "TemporaryPasswordDialog"]
