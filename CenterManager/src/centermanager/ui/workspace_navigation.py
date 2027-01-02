# -*- coding: utf-8 -*-
"""The pages of one part of the app, shown in the menu below its item while it is open."""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QPushButton, QVBoxLayout, QWidget

from centermanager.ui.design_system.tokens import (
    COLORS, COMPONENT_METRICS, FONT_FAMILY, FONT_WEIGHTS, RADIUS, SPACING, TYPOGRAPHY,
)


class NavItem(QPushButton):
    """One page in the menu."""

    clicked_signal = Signal(str)

    def __init__(self, page_id: str, label: str, parent: Optional[QWidget] = None) -> None:
        # Qt takes a single "&" for the mark of a shortcut and does not show it.
        super().__init__(label.replace("&", "&&"), parent)
        self._page_id = page_id
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(label)
        self.setFixedHeight(COMPONENT_METRICS["menu_page_height"])
        self.setStyleSheet(
            f"""
            QPushButton {{
                text-align: left;
                min-height: {COMPONENT_METRICS['menu_page_height'] - 4}px;
                padding: 0 {SPACING['md']}px;
                border: 2px solid transparent;
                border-radius: {RADIUS['md'] - 1}px;
                background: transparent;
                color: {COLORS['menu_text']};
                font-family: {FONT_FAMILY};
                font-size: {TYPOGRAPHY['body_small']}px;
                font-weight: {FONT_WEIGHTS['regular']};
            }}
            QPushButton:hover {{ background: {COLORS['menu_item_hover']}; }}
            QPushButton:pressed {{ background: {COLORS['menu_item_active']}; }}
            QPushButton:checked {{
                background: {COLORS['menu_text']};
                color: {COLORS['menu_surface']};
                font-weight: {FONT_WEIGHTS['semibold']};
            }}
            QPushButton:focus {{ border-color: {COLORS['focus_on_dark']}; }}
            """
        )
        self.clicked.connect(lambda: self.clicked_signal.emit(self._page_id))


class WorkspaceNavigation(QWidget):
    """Made by the workspace that owns the pages; ``GlobalSidebar.hold_pages`` shows it."""

    page_selected = Signal(str)

    def __init__(
        self,
        workspace_name: str,
        pages: List[Dict[str, str]],
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._workspace_name = workspace_name
        self._pages = pages
        self.setObjectName("WorkspacePages")
        self.setAccessibleName(workspace_name)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(SPACING["md"] + 2, 2, 0, SPACING["sm"])
        layout.setSpacing(1)
        self._buttons: List[NavItem] = []
        for page in pages:
            button = NavItem(page["id"], page["label"], self)
            button.clicked_signal.connect(self.page_selected.emit)
            layout.addWidget(button)
            self._buttons.append(button)
        self.hide()  # until the menu holds it

    def active_page(self) -> str:
        return next(button._page_id for button in self._buttons if button.isChecked())

    def set_active_page(self, page_id: str) -> None:
        for button in self._buttons:
            if button._page_id == page_id:
                button.setChecked(True)
                return


__all__ = ["NavItem", "WorkspaceNavigation"]
