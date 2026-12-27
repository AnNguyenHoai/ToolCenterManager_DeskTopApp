# -*- coding: utf-8 -*-
"""What a table offers for one row: double click, Enter and the context menu (FEAT-018).

The main action shows the row itself; it comes first in the menu, in bold, and a double
click and Enter do the same. An action that leads to another part of the app is never the
main one. An action the user may not use, or that the row has no link for, is left out.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractItemView, QListWidget, QMenu, QTableWidget


@dataclass(frozen=True)
class RowAction:
    text: str
    run: Callable[[], object]
    main: bool = False


class _EnterKey(QObject):
    """Reports Enter on a row; a dialog around the table must not take it for its button."""

    def __init__(self, table: QTableWidget | QListWidget, activated: Callable[[int], object]) -> None:
        super().__init__(table)
        self._table = table
        self._activated = activated
        table.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and self._table.currentRow() >= 0
        ):
            if not event.isAutoRepeat():
                self._activated(self._table.currentRow())
            return True
        return super().eventFilter(watched, event)


def on_enter(
    table: QTableWidget | QListWidget, activated: Callable[[int], object]
) -> None:
    """Call ``activated`` with the current row when the user presses Enter in ``table``."""
    _EnterKey(table, activated)


def run_main(actions: Sequence[RowAction]) -> None:
    for action in actions:
        if action.main:
            action.run()
            return


def add_row_actions(menu: QMenu, actions: Sequence[RowAction]) -> None:
    for action in sorted(actions, key=lambda item: not item.main):
        entry = menu.addAction(action.text, action.run)
        if action.main:
            menu.setDefaultAction(entry)
            # The style sheet of the app draws the default action like the others.
            font = entry.font()
            font.setBold(True)
            entry.setFont(font)


def offer_row_actions(table, actions_of: Callable[[int], Sequence[RowAction]]) -> None:
    """Serve a DataTable, a plain QTableWidget or a QListWidget that has no menu of its own.

    ``actions_of`` gets the row as shown. The actions must hold the record, not the row.
    """
    grid = table if isinstance(table, (QTableWidget, QListWidget)) else table.table

    def show_menu(position, row: int) -> None:
        actions = actions_of(row)
        if actions:
            menu = QMenu(grid)
            add_row_actions(menu, actions)
            menu.exec(position)

    if grid is not table:
        table.row_double_clicked.connect(lambda row: run_main(actions_of(row)))
        table.context_menu_requested.connect(show_menu)
        return

    grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    grid.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    grid.doubleClicked.connect(lambda index: run_main(actions_of(index.row())))
    on_enter(grid, lambda row: run_main(actions_of(row)))

    def menu_requested(position) -> None:
        index = grid.indexAt(position)
        if index.isValid():
            show_menu(grid.viewport().mapToGlobal(position), index.row())

    grid.customContextMenuRequested.connect(menu_requested)


__all__ = ["RowAction", "add_row_actions", "offer_row_actions", "on_enter", "run_main"]
