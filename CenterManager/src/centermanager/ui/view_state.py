# -*- coding: utf-8 -*-
"""Keep the place of the user on a page while its data are read again.

Filters, search boxes and tabs are not touched by a refresh. Tables are filled anew,
so their page, selection and scroll position have to be put back.
"""
from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, Qt, QTimer
from PySide6.QtWidgets import (
    QAbstractItemView,
    QAbstractScrollArea,
    QApplication,
    QListWidget,
    QTableWidget,
    QWidget,
)
from shiboken6 import isValid

from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.shared.data_table import DataTable

_KEY = Qt.ItemDataRole.UserRole
_Flag = QItemSelectionModel.SelectionFlag


class ViewState:
    """Where the user is on ``page``. Rows are recognised by their id in column 0."""

    def __init__(self, page: QWidget) -> None:
        self._page = page
        self._focus = QApplication.focusWidget()
        if self._focus is not None and not page.isAncestorOf(self._focus):
            self._focus = None
        self._tables = [(table, table.current_page) for table in widgets_in(page, DataTable)]
        self._selections = []
        for view in [*widgets_in(page, QTableWidget), *widgets_in(page, QListWidget)]:
            rows = {index.row() for index in view.selectedIndexes()}
            keys = {self._key(view, row) for row in rows} - {None}
            if keys:
                self._selections.append((view, keys, self._key(view, view.currentRow())))
        self._scrolled = [
            (bar, bar.value())
            for area in widgets_in(page, QAbstractScrollArea)
            for bar in (area.verticalScrollBar(), area.horizontalScrollBar())
            if bar.value()
        ]

    @staticmethod
    def _key(view: QAbstractItemView, row: int):
        return view.model().index(row, 0).data(_KEY)

    def restore(self) -> None:
        for table, number in self._tables:
            if isValid(table):
                table.show_local_page(number)
        for view, keys, current in self._selections:
            if isValid(view):
                self._select(view, keys, current)
        self._scroll()
        # The new rows are laid out by the event loop; until then the range may be too short.
        QTimer.singleShot(0, self._page, self._scroll)
        if (
            self._focus is not None and isValid(self._focus)
            and self._focus.isVisible() and not self._focus.hasFocus()
        ):
            self._focus.setFocus()

    def _select(self, view: QAbstractItemView, keys: set, current) -> None:
        model, selection = view.model(), view.selectionModel()
        rows = [row for row in range(model.rowCount()) if self._key(view, row) in keys]
        if {index.row() for index in selection.selectedIndexes()} == set(rows):
            return
        selection.clearSelection()
        for row in rows:
            # First the current row: handlers of the selection look at it.
            if self._key(view, row) == current:
                selection.setCurrentIndex(model.index(row, 0), _Flag.NoUpdate)
        for row in rows:
            selection.select(model.index(row, 0), _Flag.Select | _Flag.Rows)

    def _scroll(self) -> None:
        for bar, value in self._scrolled:
            if isValid(bar):
                bar.setValue(value)


__all__ = ["ViewState"]
