# -*- coding: utf-8 -*-
"""One line of the audit trail with its whole text (FEAT-018)."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialogButtonBox, QFormLayout, QLabel, QPlainTextEdit, QVBoxLayout, QWidget,
)

from centermanager.ui.design_system.foundation import AppDialog
from centermanager.models.audit_log import AuditLog
from centermanager.ui.design_system.tokens import SPACING


class AuditLogDetailDialog(AppDialog):
    def __init__(self, log: AuditLog, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Chi tiết Audit Log")
        self.resize(620, 480)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["lg"], SPACING["lg"], SPACING["lg"])
        form = QFormLayout()
        target = " · ".join(
            str(part) for part in (log.target_type, log.target_name, log.target_id) if part
        )
        for name, value in (
            ("Time", f"{log.created_at:%d/%m/%Y %H:%M:%S}"),
            ("Actor", log.actor_name or "System"),
            ("Action", log.action),
            ("Module", log.module),
            ("Target", target),
            ("Result", log.result),
            ("Summary", log.summary),
        ):
            label = QLabel(value or "-", self)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setWordWrap(True)
            form.addRow(f"{name}:", label)
        layout.addLayout(form)
        layout.addWidget(QLabel("Details:", self))
        self.details = QPlainTextEdit(log.details or "-", self)
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


__all__ = ["AuditLogDetailDialog"]
