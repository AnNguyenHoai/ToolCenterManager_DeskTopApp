# -*- coding: utf-8 -*-
"""A part of the app on Home: its name, its figures, and the way to it."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from centermanager.ui.app_icon import AppIcon
from centermanager.ui.design_system.desktop import set_role
from centermanager.ui.design_system.tokens import COLORS, RADIUS, SPACING
from centermanager.ui.words import figures_text

# As in the menu on the left.
_PARTS = {
    "student": ("Học sinh", "student"), "teacher": ("Giáo viên", "teacher"),
    "class": ("Lớp học", "class"), "finance": ("Tài chính", "finance"),
    "employee": ("Nhân viên", "employee"), "admin": ("Quản trị", "settings"),
}


class WorkspaceCard(QFrame):
    """Permission-filtered workspace summary with one stable navigation action."""

    clicked = Signal(str)

    def __init__(
        self, workspace_id: str, name: str, summary_text: str, health_details: str = "",
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._workspace_id = workspace_id
        self._setup_ui(name, summary_text, health_details)

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    def _setup_ui(self, name: str, summary_text: str, health_details: str) -> None:
        name, icon = _PARTS.get(self._workspace_id, (name, "reports"))
        self.setObjectName("HomeWorkspaceCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["sm"], SPACING["sm"], SPACING["md"])
        layout.setSpacing(SPACING["xs"])
        head = QHBoxLayout()
        head.setSpacing(SPACING["sm"])
        head.addWidget(AppIcon(icon, size=18, color=COLORS["action_primary"], parent=self))
        self.name_label = set_role(QLabel(name, self), "strong")
        head.addWidget(self.name_label, 1)
        self.action_btn = set_role(QPushButton("Mở", self), "link")
        self.action_btn.setAccessibleName(f"Mở {name}")
        self.action_btn.clicked.connect(lambda: self.clicked.emit(self._workspace_id))
        head.addWidget(self.action_btn)
        layout.addLayout(head)
        self.summary_label = set_role(QLabel(figures_text(summary_text), self), "quiet")
        self.health_details_label = set_role(QLabel(figures_text(health_details), self), "attention")
        for label in (self.summary_label, self.health_details_label):
            label.setWordWrap(True)
            layout.addWidget(label)
        self.health_details_label.setVisible(bool(health_details.strip()))
        layout.addStretch(1)
        self.setStyleSheet(f"""
            QFrame#HomeWorkspaceCard {{
                background: {COLORS['surface_card']}; border: 1px solid {COLORS['border_default']};
                border-radius: {RADIUS['lg']}px;
            }}
            QFrame#HomeWorkspaceCard:hover {{
                background: {COLORS['surface_hover']}; border-color: {COLORS['border_strong']};
            }}
        """)

    def mousePressEvent(self, event) -> None:  # noqa: N802 - Qt
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self._workspace_id)
        super().mousePressEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802 - Qt
        """Enter on the button; Qt itself knows only the space bar."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clicked.emit(self._workspace_id)
        else:
            super().keyPressEvent(event)


__all__ = ["WorkspaceCard"]
