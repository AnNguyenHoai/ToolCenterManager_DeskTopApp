# -*- coding: utf-8 -*-
"""Column widths that follow the content, for every table of the app."""
from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QHeaderView, QTableWidget

from centermanager.ui.design_system.tokens import COMPONENT_METRICS, SPACING

_WIDEST = 380


class _ColumnWidths(QObject):
    """Gives each column the width of its longest text and shares out what is left.

    Too many columns scroll inside the frame of the table instead of cutting a name or
    an amount. A width that the user has set stays.
    """

    def __init__(self, table: QTableWidget) -> None:
        super().__init__(table)
        self._table = table
        self._fitting = False
        self._set_by_user = False
        self.totals: Optional[QTableWidget] = None  # a line of sums below, as wide
        header = table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(False)
        header.sectionResized.connect(self._resized)
        table.viewport().installEventFilter(self)
        model = table.model()
        # A table is filled cell by cell; measure it once, when that is over.
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self.fit)
        for changed in (model.rowsInserted, model.modelReset, model.dataChanged):
            changed.connect(lambda *_: self._later.start(0))

    def _resized(self, *_args) -> None:
        if not self._fitting and self._table.isVisible():
            self._set_by_user = True

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize:
            self.fit()
        return False

    def fit(self) -> None:
        table, header = self._table, self._table.horizontalHeader()
        if self._set_by_user:
            return
        columns = [c for c in range(table.columnCount()) if not table.isColumnHidden(c)]
        if not columns:
            return
        widths = [
            max(
                COMPONENT_METRICS["data_table_min_column_width"],
                min(_WIDEST, max(
                    table.sizeHintForColumn(column) + SPACING["sm"],
                    header.sectionSizeHint(column),
                    0 if self.totals is None or self.totals.isHidden()
                    else self.totals.sizeHintForColumn(column) + SPACING["sm"],
                )),
            )
            for column in columns
        ]
        room, needed = table.viewport().width(), sum(widths)
        if room > needed:
            widths = [width * room // needed for width in widths]
            widths[-1] += room - sum(widths)
        self._fitting = True
        try:
            for column, width in zip(columns, widths):
                table.setColumnWidth(column, width)
        finally:
            self._fitting = False


def fit_columns(table: QTableWidget, totals: Optional[QTableWidget] = None) -> None:
    """Once per table, when its columns are known; ``totals`` can come later."""
    widths = table.findChild(_ColumnWidths) or _ColumnWidths(table)
    if totals is not None:
        widths.totals = totals


def dress_table(table: QTableWidget) -> None:
    """The look of a ``DataTable`` for a plain table that the page fills itself."""
    table.setShowGrid(False)
    table.setWordWrap(False)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.verticalHeader().setVisible(False)
    table.verticalHeader().setDefaultSectionSize(
        COMPONENT_METRICS["data_table_row_height_comfortable"]
    )
    header = table.horizontalHeader()
    header.setFixedHeight(COMPONENT_METRICS["data_table_header_height"])
    header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    header.setHighlightSections(False)
    fit_columns(table)


def fit_rows(table: QTableWidget) -> None:
    """As high as its rows, for a short table on a page that scrolls as a whole."""
    rows = sum(table.rowHeight(row) for row in range(table.rowCount()))
    table.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    bar = table.horizontalScrollBar().sizeHint().height()
    table.setFixedHeight(table.horizontalHeader().height() + rows + 2 * table.frameWidth() + bar)


__all__ = ["dress_table", "fit_columns", "fit_rows"]
