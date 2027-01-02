# -*- coding: utf-8 -*-
"""
Rating widget for overall score (0-5 stars).
"""
from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget, QHBoxLayout, QPushButton

from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.tokens import COLORS


_STAR = f"""
    QPushButton {{
        font-size: 18px; border: none; background: transparent; color: {COLORS["action_accent"]};
        min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; padding: 0;
    }}
    QPushButton:hover {{ background: {COLORS["surface_hover"]}; }}
"""


class RatingWidget(QWidget):
    """Star rating widget (0-5)."""
    value_changed = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._value = 0
        self._setup_ui()
        self.set_value(0)

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.buttons = []
        for number in range(1, 6):
            btn = QPushButton("☆")
            btn.setAccessibleName(f"{number} sao")
            btn.setStyleSheet(_STAR)
            btn.clicked.connect(lambda _checked=False, idx=number: self.set_value(idx))
            layout.addWidget(btn)
            self.buttons.append(btn)

        self.clear_btn = set_role(QPushButton("Xóa điểm"), "link")
        self.clear_btn.clicked.connect(lambda: self.set_value(0))
        layout.addWidget(self.clear_btn)
        layout.addStretch()

    def show_only(self) -> None:
        """A score to read: no buttons to press, in the same colors."""
        self.clear_btn.hide()
        for btn in self.buttons:
            btn.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    def set_value(self, value: int) -> None:
        """Set rating value (0-5)."""
        value = max(0, min(5, value))
        if value == self._value:
            return
        self._value = value
        self._update_display()
        self.value_changed.emit(value)

    def value(self) -> int:
        return self._value

    def _update_display(self) -> None:
        for number, btn in enumerate(self.buttons, start=1):
            btn.setText("★" if number <= self._value else "☆")
