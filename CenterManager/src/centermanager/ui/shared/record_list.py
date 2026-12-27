# -*- coding: utf-8 -*-
"""A list whose rows are widgets, such as the recent activities or the students of a class."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QListWidget, QListWidgetItem, QWidget

from centermanager.ui.design_system.tokens import COLORS
from centermanager.ui.shared.row_actions import RowAction, offer_row_actions


class RecordList(QListWidget):
    """A row offers its actions like the row of a table (``row_actions``)."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._actions: list[Callable[[], Sequence[RowAction]]] = []
        self.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setStyleSheet(f"""
            QListWidget {{
                border: none;
                background: transparent;
            }}
            QListWidget::item {{
                padding: 0px;
            }}
            QListWidget QLabel {{
                background: transparent;
            }}
            QListWidget::item:selected {{
                background: {COLORS['action_primary_selected']};
            }}
        """)
        offer_row_actions(self, lambda row: self._actions[row]())

    def add_row(
        self, widget: QWidget, key: Optional[int] = None,
        actions: Callable[[], Sequence[RowAction]] = tuple,
    ) -> None:
        """``key`` tells the row apart from the others, so that a refresh keeps it selected."""
        self._actions.append(actions)
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, key)
        item.setSizeHint(widget.sizeHint())
        self.addItem(item)
        self.setItemWidget(item, widget)

    def add_text(self, text: str) -> None:
        self._actions.append(tuple)
        self.addItem(text)

    def clear(self) -> None:
        super().clear()
        self._actions.clear()

    def show_all_rows(self) -> None:
        """Take the height of the rows, for a list inside a page that scrolls itself."""
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFixedHeight(sum(self.item(row).sizeHint().height() for row in range(self.count())))
        self.setVisible(self.count() > 0)


__all__ = ["RecordList"]
