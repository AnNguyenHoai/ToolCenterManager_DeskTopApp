# -*- coding: utf-8 -*-
"""Responsive grid for shared workspace KPI cards."""
from __future__ import annotations

from typing import Dict, List, Optional

from PySide6.QtCore import QSize
from PySide6.QtWidgets import QGridLayout, QWidget

from centermanager.ui.design_system.tokens import SPACING
from centermanager.ui.shared.metric_card import MetricCard


class StatisticGrid(QWidget):
    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._layout = QGridLayout(self)
        self._layout.setHorizontalSpacing(SPACING["md"])
        self._layout.setVerticalSpacing(SPACING["md"])
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._cards: list[MetricCard] = []
        self._most_columns = self._columns = 1

    def set_metrics(
        self,
        metrics: List[Dict[str, str]],
        columns: Optional[int] = None,
    ) -> None:
        """Render metrics using a balanced column count unless explicitly supplied.

        Where the cards do not fit side by side, fewer columns are used.
        """
        self._clear()
        if not metrics:
            return

        resolved_columns = max(
            1,
            min(
                int(columns) if columns is not None else min(len(metrics), 4),
                len(metrics),
            ),
        )
        self._most_columns = resolved_columns
        for metric in metrics:
            self._cards.append(MetricCard(
                icon=metric.get("icon", "•"),
                label=metric.get("label", ""),
                value=metric.get("value", "0"),
                sub_value=metric.get("sub_value"),
                tone=metric.get("tone", "neutral"),
                compact=bool(metric.get("compact", False)),
                parent=self,
            ))
        self._arrange(self._columns_that_fit())

    def _narrowest_card(self) -> int:
        return max((card.minimumSizeHint().width() for card in self._cards), default=0)

    def _columns_that_fit(self) -> int:
        columns = self._most_columns
        spacing = self._layout.horizontalSpacing()
        needed = self._narrowest_card() + spacing
        while columns > 1 and columns * needed - spacing > self.width():
            columns = (columns + 1) // 2
        return columns

    def _arrange(self, columns: int) -> None:
        for column in range(self._layout.columnCount()):
            self._layout.setColumnStretch(column, 0)
        for column in range(columns):
            self._layout.setColumnStretch(column, 1)
        for index, card in enumerate(self._cards):
            self._layout.addWidget(card, index // columns, index % columns)
        self._columns = columns
        self.updateGeometry()

    def _rearrange(self) -> None:
        columns = self._columns_that_fit()
        if self._cards and columns != self._columns:
            for card in self._cards:
                self._layout.removeWidget(card)
            self._arrange(columns)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._rearrange()

    def minimumSizeHint(self) -> QSize:
        """One column is enough, so the page around it may get that narrow."""
        return QSize(self._narrowest_card(), super().minimumSizeHint().height())

    def _clear(self) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                # The new cards may stand elsewhere, so the old ones must not show through.
                item.widget().hide()
                item.widget().hide()  # It is only deleted by the next round of events.
                item.widget().deleteLater()
        self._cards.clear()

    def update_value(self, index: int, value: str) -> None:
        if 0 <= index < len(self._cards):
            self._cards[index].set_value(value)
            self._rearrange()


__all__ = ["StatisticGrid"]
