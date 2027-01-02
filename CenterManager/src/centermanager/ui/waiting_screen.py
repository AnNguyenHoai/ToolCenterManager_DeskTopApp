# -*- coding: utf-8 -*-
"""What the user sees while the app signs in, loads or signs out."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from centermanager.ui.assets import LOGO, asset_path
from centermanager.ui.design_system.motion import Spinner
from centermanager.ui.design_system.tokens import COLORS, FONT_WEIGHTS, SPACING, TYPOGRAPHY

CENTER_NAME = "ANTECHKIDS"


class WaitingScreen(QWidget):
    """A spinner, a greeting and the step that is going on.

    Over a whole window it carries the logo too; in the card of the sign-in page the logo
    stands beside it already.
    """

    def __init__(self, parent: Optional[QWidget] = None, *, in_card: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("WaitingScreen")
        if not in_card:
            self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        ground = COLORS["surface_page"] if not in_card else "transparent"
        self.setStyleSheet(
            f"QWidget#WaitingScreen {{ background: {ground}; }}"
            f"QLabel#WaitingGreeting {{ color: {COLORS['sign_in_title']}; "
            f"font-size: {TYPOGRAPHY['section_title'] + 2}px; "
            f"font-weight: {FONT_WEIGHTS['bold']}; }}"
            f"QLabel#WaitingStep {{ color: {COLORS['text_secondary']}; }}"
        )
        self.greeting_label = self._label("WaitingGreeting")
        self.step_label = self._label("WaitingStep")
        self.spinner = Spinner(40, self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*[SPACING["xl"]] * 4)
        layout.setSpacing(SPACING["lg"])
        layout.addStretch()
        if not in_card:
            logo = self._label("WaitingCenter")
            logo.setAccessibleName(CENTER_NAME)
            logo.setPixmap(QPixmap(asset_path(LOGO)).scaledToWidth(
                260, Qt.TransformationMode.SmoothTransformation
            ))
            layout.addWidget(logo)
        layout.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addWidget(self.greeting_label)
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
