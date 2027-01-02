# -*- coding: utf-8 -*-
"""A row of controls that goes on below when the window is too narrow for it."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QMargins, QPoint, QRect, QSize, Qt
from PySide6.QtWidgets import QLayout, QLayoutItem, QSizePolicy, QWidget

from .tokens import SPACING


class FlowLayout(QLayout):
    """Left to right, then the next line. Controls that may grow share the rest of a line."""

    def __init__(self, parent: Optional[QWidget] = None, *, spacing: int = SPACING["sm"]) -> None:
        super().__init__(parent)
        self._items: list[QLayoutItem] = []
        self.setContentsMargins(QMargins())
        self.setSpacing(spacing)

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> Optional[QLayoutItem]:
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index: int) -> Optional[QLayoutItem]:
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation.Horizontal

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._arrange(QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self) -> QSize:
        shown = [item.sizeHint() for item in self._items if not item.isEmpty()]
        if not shown:
            return QSize()
        gaps = self.spacing() * (len(shown) - 1)
        return QSize(sum(size.width() for size in shown) + gaps, max(s.height() for s in shown))

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            if not item.isEmpty():
                size = size.expandedTo(item.minimumSize())
        return size

    def _arrange(self, rect: QRect, *, move: bool) -> int:
        """Place the controls; returns the height they take."""
        lines: list[list[tuple[QLayoutItem, int]]] = [[]]
        used = 0
        for item in self._items:
            if item.isEmpty():
                continue
            width = min(max(item.sizeHint().width(), item.minimumSize().width()), rect.width())
            if lines[-1] and used + self.spacing() + width > rect.width():
                lines.append([])
                used = 0
            used += width + (self.spacing() if lines[-1] else 0)
            lines[-1].append((item, width))
        top = rect.y()
        for line in lines:
            if not line:
                continue
            height = max(item.sizeHint().height() for item, _width in line)
            if move:
                self._place(line, rect, top, height)
            top += height + self.spacing()
        return max(0, top - self.spacing() - rect.y()) if lines[0] else 0

    def _place(self, line, rect: QRect, top: int, height: int) -> None:
        room = rect.width() - sum(width for _item, width in line) - self.spacing() * (len(line) - 1)
        growing = [
            item for item, _width in line
            if item.widget() is not None
            and item.widget().sizePolicy().horizontalPolicy() == QSizePolicy.Policy.Expanding
        ]
        left = rect.x()
        for item, width in line:
            if item in growing:
                width = min(width + room // len(growing), item.maximumSize().width())
            own = min(item.sizeHint().height(), height)
            item.setGeometry(QRect(QPoint(left, top + (height - own) // 2), QSize(width, own)))
            left += width + self.spacing()


class FlowRow(QWidget):
    """The filters above a table."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        policy = QSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)
        self._flow = FlowLayout(self)

    def add(self, widget: QWidget) -> QWidget:
        self._flow.addWidget(widget)
        return widget


__all__ = ["FlowLayout", "FlowRow"]
