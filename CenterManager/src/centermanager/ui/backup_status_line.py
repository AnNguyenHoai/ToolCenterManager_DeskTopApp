# -*- coding: utf-8 -*-
"""Tells administrators when the server last copied its data to another place."""
from __future__ import annotations

import logging
from collections.abc import Generator, Mapping
from typing import TYPE_CHECKING, Any, Optional

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QWidget

from centermanager.core.clock import get_clock
from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import COLORS, SPACING, TYPOGRAPHY
from centermanager.ui.edit_access import can, server_mode

if TYPE_CHECKING:
    from centermanager.client import RemoteBackend

logger = logging.getLogger(__name__)

BACKUP_STATUS = "BackupStatusService.get_status"


def _last(status: Mapping[str, Any]) -> str:
    instant = status["last_success"]
    if instant is None:
        return "Chưa có bản sao lưu nào."
    return f"Sao lưu gần nhất: {get_clock().to_local(instant):%H:%M ngày %d/%m/%Y}."


def warning_text(status: Mapping[str, Any]) -> Optional[str]:
    """What an administrator has to know at once; None if all is well."""
    parts = []
    if status["overdue"]:
        parts.append(f"Dữ liệu đã quá 24 giờ chưa được sao lưu. {_last(status)}")
        if status["problem"]:
            parts.append(f"Lý do: {status['problem']}.")
    if status["damaged"]:
        parts.append("Kho sao lưu có phần bị hỏng, có thể không khôi phục được.")
    if not parts:
        return None
    return " ".join([*parts, "Kiểm tra trên máy chủ bằng lệnh: sudo deploy/cm.sh status"])


def settings_text(status: Mapping[str, Any]) -> str:
    if not status["monitored"]:
        return "Máy chủ này không tự sao lưu."
    warning = warning_text(status)
    if warning is not None:
        return warning
    problem = f" Lần chạy sau đó chưa được: {status['problem']}." if status["problem"] else ""
    return _last(status) + problem


def may_see_backups() -> bool:
    """False in the local app, for other roles and on a server that is older."""
    return server_mode() and can(BACKUP_STATUS)


class BackupWarningLine(QFrame):
    """Hidden unless the last backup is too old or the store is damaged."""

    def __init__(self, backend: RemoteBackend, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._service = backend.service("BackupStatusService")
        self.setObjectName("BackupWarningLine")
        self.setStyleSheet(
            f"QFrame#BackupWarningLine {{ background: {COLORS['state_warning_bg']}; "
            f"border-bottom: 1px solid {COLORS['state_warning']}; }}"
            f"QFrame#BackupWarningLine QLabel {{ color: {COLORS['text_primary']}; "
            f"font-size: {TYPOGRAPHY['body']}px; }}"
        )
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.close_button = QPushButton("Đóng", self)
        self.close_button.setAutoDefault(False)
        self.close_button.clicked.connect(self.hide)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["sm"], SPACING["lg"], SPACING["sm"])
        layout.addWidget(self.label, 1)
        layout.addWidget(self.close_button)
        self.hide()

    @in_background(locks=False)
    def check(self) -> Generator:
        """Ask the server; done after each sign-in."""
        self.hide()
        if not may_see_backups():
            return
        try:
            text = warning_text((yield lambda: self._service.get_status()))
        except Exception as exc:
            # The main window reports a lost connection; nothing else depends on this.
            logger.warning("The backup status was not read: %s", type(exc).__name__)
            return
        if text is not None:
            self.label.setText(text)
            self.show()


__all__ = ["BACKUP_STATUS", "BackupWarningLine", "may_see_backups", "settings_text", "warning_text"]
