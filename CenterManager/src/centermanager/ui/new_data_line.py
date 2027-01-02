# -*- coding: utf-8 -*-
"""One line that offers changes of other people without dropping what was entered."""
from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Optional

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QWidget

from centermanager.ui.background_action import in_background
from centermanager.ui.design_system.tokens import RADIUS, SPACING, STATES, TYPOGRAPHY
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.unsaved_line import RELOAD_QUESTION, unsaved_text

logger = logging.getLogger(__name__)

NEW_DATA_TEXT = "Có thay đổi mới từ người khác"
RELOAD_LABEL = "Tải lại"
_NOT_RELOADED = "Chưa tải lại được"


class NewDataLine(QFrame):
    """Hidden until somebody else changes what an input page or form shows."""

    def __init__(
        self, parent: Optional[QWidget] = None, *,
        has_unsaved_input: Callable[[], bool], reload: Callable[[], object],
    ) -> None:
        """``reload`` reads first and raises if it cannot, so the entered content stays."""
        super().__init__(parent)
        self._has_unsaved_input = has_unsaved_input
        self._reload = reload
        info = STATES["info"]
        self.setObjectName("NewDataLine")
        self.setStyleSheet(
            f"QFrame#NewDataLine {{ background: {info['background']}; "
            f"border: 1px solid {info['border']}; border-radius: {RADIUS['md']}px; }}"
            f"QLabel#NewDataText {{ color: {info['foreground']}; background: transparent; "
            f"border: none; font-size: {TYPOGRAPHY['body_small']}px; }}"
        )
        self._label = QLabel(NEW_DATA_TEXT, self)
        self._label.setObjectName("NewDataText")
        self.reload_button = QPushButton(RELOAD_LABEL, self)
        self.reload_button.setAutoDefault(False)  # Enter must not replace the content
        self.reload_button.clicked.connect(self._ask_and_reload)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACING["sm"], SPACING["xs"], SPACING["sm"], SPACING["xs"])
        layout.setSpacing(SPACING["sm"])
        layout.addWidget(self._label, 1)
        layout.addWidget(self.reload_button)
        self.hide()

    def text(self) -> str:
        return self._label.text()

    def announce(self) -> None:
        if self.isHidden():
            self._label.setText(NEW_DATA_TEXT)
            self.show()

    @in_background("Đang tải…", button="reload_button")
    def _ask_and_reload(self) -> None:
        if self._has_unsaved_input():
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
            self._label.setText(
                unsaved_text(exc, _NOT_RELOADED) if shown_by_main_window(exc)
                else f"{_NOT_RELOADED}: {exc}"
            )
            return
        self.hide()


__all__ = ["NEW_DATA_TEXT", "RELOAD_LABEL", "NewDataLine"]
