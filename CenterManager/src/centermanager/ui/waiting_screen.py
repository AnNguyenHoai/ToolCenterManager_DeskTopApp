# -*- coding: utf-8 -*-
"""What the user sees while the app signs in, loads or signs out."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from centermanager.ui.design_system.motion import Spinner
from centermanager.ui.design_system.tokens import COLORS, FONT_WEIGHTS, SPACING, TYPOGRAPHY

CENTER_NAME = "ANTECHKIDS"


class WaitingScreen(QWidget):
    """The center, a greeting, a spinner and the step that is going on."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("WaitingScreen")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setStyleSheet(
            f"QWidget#WaitingScreen {{ background: {COLORS['surface_page']}; }}"
            "QWidget#WaitingScreen QLabel { background: transparent; border: none; }"
            f"QLabel#WaitingCenter {{ color: {COLORS['action_primary']}; "
            f"font-size: {TYPOGRAPHY['page_title']}px; font-weight: {FONT_WEIGHTS['bold']}; }}"
            f"QLabel#WaitingGreeting {{ color: {COLORS['text_primary']}; "
            f"font-size: {TYPOGRAPHY['section_title']}px; }}"
            f"QLabel#WaitingStep {{ color: {COLORS['gray_700']}; "
            f"font-size: {TYPOGRAPHY['body']}px; }}"
        )
        center = self._label("WaitingCenter")
        center.setText(CENTER_NAME)
        self.greeting_label = self._label("WaitingGreeting")
        self.step_label = self._label("WaitingStep")
        self.spinner = Spinner(40, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*[SPACING["xl"]] * 4)
        layout.setSpacing(SPACING["md"])
        layout.addStretch()
        layout.addWidget(center)
        layout.addWidget(self.greeting_label)
        layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.step_label)
        layout.addStretch()

    def _label(self, name: str) -> QLabel:
        label = QLabel(self)
        label.setObjectName(name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        return label

    def say(self, step: str, *, greeting: str = "") -> None:
        self.step_label.setText(step)
        self.greeting_label.setText(greeting)
        self.greeting_label.setVisible(bool(greeting))

    def cover(self, window: QWidget) -> None:
        """Lie over the whole ``window``, also when its size changes."""
        self.setParent(window)
        window.installEventFilter(self)
        self.setGeometry(window.rect())
        self.show()
        self.raise_()

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QEvent.Type.Resize and watched is self.parent():
            self.setGeometry(watched.rect())
        return super().eventFilter(watched, event)


__all__ = ["CENTER_NAME", "WaitingScreen"]
