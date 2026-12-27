"""FEAT-018 and BUG-032: what a table offers for a row, and the order of Vietnamese text."""
from __future__ import annotations

import unicodedata
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QMenu, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from centermanager.services.student_overview_service import StudentOverviewService
from centermanager.ui.record_navigation import RecordNavigator
from centermanager.ui.shared import row_actions
from centermanager.ui.shared.data_table import DataTable
from centermanager.ui.shared.row_actions import RowAction, add_row_actions, offer_row_actions
from centermanager.ui.shared.sorting import sorted_records


@pytest.mark.parametrize("ordered", [
    ["An", "Án", "Ăn", "Ân", "Bình", "Cường", "Dũng", "Đạt", "Em", "Ếch", "Vy"],
    ["ma", "mà", "mả", "mã", "má", "mạ"],
    # The tone decides only between words that are otherwise the same.
    ["Ánh", "Bách", "Hoa", "Hòa", "Hoàng", "Nam", "Oanh", "Ông", "Ơn", "Uyên", "Ước"],
    ["Đỗ An", "Đỗ Bình", "Em An"],
])
def test_text_is_in_vietnamese_order(ordered) -> None:
    mixed = sorted(ordered)[::-1]
    assert sorted_records(mixed, str, True) == ordered
    assert sorted_records(mixed, str, False) == ordered[::-1]
    # The same word typed with separate marks has the same place.
    apart = [unicodedata.normalize("NFD", word) for word in mixed]
    assert [unicodedata.normalize("NFC", word) for word in sorted_records(apart, str, True)] == ordered


def _table(**options) -> DataTable:
    return DataTable(
        [{"key": "day", "label": "Day", "sortable": True},
         {"key": "money", "label": "Money", "sortable": True}],
        page_size=10, **options,
    )


def _rows(count: int = 25) -> list[dict]:
    return [{
        "_id": n, "day": f"{date(2026, 1 + n % 12, 28 - n):%d/%m/%Y}",
        "money": f"{(n * 7 % count) * 1000:,}",
        "_sort": {"day": date(2026, 1 + n % 12, 28 - n),
                  "money": Decimal(n * 7 % count) if n else None},
    } for n in range(count)]


def test_a_local_table_sorts_all_its_pages_by_value(qtbot) -> None:
    table = _table(sort_local_data=True)
    qtbot.addWidget(table)
    table.set_data(_rows(), 25)
    header = table.table.horizontalHeader()
    header.sectionClicked.emit(1)
    expected = [row["_id"] for row in sorted(_rows()[1:], key=lambda row: row["_sort"]["money"])]

    def shown() -> list[int]:
        return [table.table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                for row in range(table.table.rowCount())]

    assert shown() == expected[:10]
    table.next_btn.click()
    assert shown() == expected[10:20]
    assert [table.row_data(row)["_id"] for row in range(10)] == expected[10:20]
    table.set_data(_rows(), 25)  # Read again: the order chosen by the user stays.
    assert shown() == expected[:10]
    header.sectionClicked.emit(1)
    assert shown() == expected[::-1][:10]
    table.next_btn.click(), table.next_btn.click()
    assert shown()[-1] == 0  # Without a value: last in both directions.


def test_other_tables_leave_the_order_to_their_page(qtbot) -> None:
    table = _table()
    qtbot.addWidget(table)
    asked = []
    table.sort_requested.connect(lambda *args: asked.append(args))
    table.set_data(_rows(), 25)
    table.table.horizontalHeader().sectionClicked.emit(1)
    assert asked == [("money", True)] and table.row_data(0)["_id"] == 0


@pytest.fixture(params=("DataTable", "QTableWidget"))
def offered(request, qtbot, monkeypatch):
    """A dialog with a default button around a table whose row 3 has no main action."""
    done, menus = [], []

    class KeptMenu(QMenu):
        def exec(self, *_args):
            menus.append(self)

    monkeypatch.setattr(row_actions, "QMenu", KeptMenu)
    dialog = QDialog()
    qtbot.addWidget(dialog)
    layout = QVBoxLayout(dialog)
    if request.param == "DataTable":
        table = _table()
        table.set_data(_rows(5), 5)
        grid = table.table
    else:
        table = grid = QTableWidget(5, 2)
        for row in range(5):
            grid.setItem(row, 0, QTableWidgetItem(str(row)))
    layout.addWidget(table)
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)

    def actions(row: int) -> list[RowAction]:
        if row == 4:
            return []
        other = RowAction("Open class", lambda: done.append(("class", row)))
        main = RowAction("Show", lambda: done.append(("show", row)), main=True)
        return [other] if row == 3 else [other, main]

    offer_row_actions(table, actions)
    dialog.resize(600, 500)
    dialog.show()
    return SimpleNamespace(grid=grid, done=done, menus=menus, dialog=dialog)


def test_double_click_enter_and_the_first_entry_do_the_same(offered) -> None:
    grid, done = offered.grid, offered.done
    place = grid.visualItemRect(grid.item(2, 0)).center()
    QTest.mouseClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=place)
    QTest.mouseDClick(grid.viewport(), Qt.MouseButton.LeftButton, pos=place)
    assert done == [("show", 2)]
    QTest.keyClick(grid, Qt.Key.Key_Return)
    QTest.keyClick(grid, Qt.Key.Key_Enter)
    assert done == [("show", 2)] * 3
    assert offered.dialog.isVisible()  # Enter is not taken for the button of the dialog.
    grid.customContextMenuRequested.emit(place)
    [menu] = offered.menus
    assert [action.text() for action in menu.actions()] == ["Show", "Open class"]
    assert menu.defaultAction() is menu.actions()[0]
    assert [action.font().bold() for action in menu.actions()] == [True, False]
    menu.actions()[1].trigger()
    assert done[3:] == [("class", 2)]


def test_a_row_without_a_main_action_opens_no_other_part_by_double_click(offered) -> None:
    grid = offered.grid
    for row in (3, 4):
        grid.setCurrentCell(row, 0)
        grid.doubleClicked.emit(grid.model().index(row, 0))
        QTest.keyClick(grid, Qt.Key.Key_Return)
        grid.customContextMenuRequested.emit(grid.visualItemRect(grid.item(row, 0)).center())
    assert offered.done == []
    [menu] = offered.menus  # There is no empty menu for the last row.
    assert menu.defaultAction() is None and len(menu.actions()) == 1


def test_a_menu_without_a_main_action_has_no_bold_entry(qtbot) -> None:
    menu = QMenu()
    qtbot.addWidget(menu)
    add_row_actions(menu, [RowAction("Open", lambda: None)])
    assert not menu.actions()[0].font().bold()


def test_a_page_outside_the_main_window_has_no_navigator(qtbot) -> None:
    table = _table()
    qtbot.addWidget(table)
    assert RecordNavigator.of(table) is None and RecordNavigator.of(None) is None


def test_the_overview_names_the_classes_of_the_menu() -> None:
    student = SimpleNamespace(id=7, student_code="S7", full_name="An", status="ACTIVE")
    [row] = StudentOverviewService.compose(
        [student], [], [], {7: {"Python", "Art"}}, {7: {31: "Python", 12: "Art"}})
    assert row["classes"] == "Art, Python"
    assert row["class_links"] == [{"id": 12, "name": "Art"}, {"id": 31, "name": "Python"}]
    [row] = StudentOverviewService.compose([student], [], [])
    assert row["class_links"] == []
