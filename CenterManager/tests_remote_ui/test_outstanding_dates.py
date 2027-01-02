"""BUG-043 (Issue #145): what Outstanding shows for an older period, local and in server mode."""

from __future__ import annotations

from datetime import date

import pytest
from PySide6.QtWidgets import QFileDialog, QLabel

from centermanager.ui.finance_workspace import outstanding_list_page
from test_finance_detail_in_place import finance, many_books  # noqa: F401
from test_finance_workspace import _on_screen
from test_rpc_finance_reads import (  # noqa: F401
    DEBTS, DECEMBER, NOVEMBER, TODAY, UNIT_FEE, make_books,
)

WITHOUT_PERIOD = "Tính đến 05/12/2026 · không phụ thuộc kỳ đang chọn"
ENROLLMENTS = "Ghi danh"


def _choose_period(shell, start: date) -> None:
    combo = shell.period_combo
    combo.setCurrentIndex(next(
        n for n in range(combo.count()) if combo.itemData(n).period_start == start))


def _choose(combo, text: str) -> None:
    index = combo.findText(text)
    assert index >= 0, text
    combo.setCurrentIndex(index)


def _column(page, label: str) -> list[str]:
    grid = page.data_table.table
    column = next(n for n in range(grid.columnCount())
                  if grid.horizontalHeaderItem(n).text().startswith(label))
    return [grid.item(row, column).text() for row in range(grid.rowCount())]


@pytest.fixture
def outstanding(finance, monkeypatch, tmp_path):  # noqa: F811
    """The page, and what it shows and exports for a period."""
    opened = finance("finance")
    shell = opened.shell
    shell.navigate_to("outstanding")
    page = shell.outstanding_page
    target = tmp_path / "outstanding.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *_args, **_kwargs: (str(target), "")))

    def read(period: date, view: str) -> dict:
        _choose(page.view_combo, view)
        _choose_period(shell, period)
        page.export_btn.click()
        return {
            **_on_screen(page), "csv": target.read_bytes(),
            "classes": [page.class_combo.itemText(n) for n in range(page.class_combo.count())],
        }

    opened.page, opened.read = page, read
    yield opened
    assert opened.messages == []


@pytest.mark.parametrize("view", ["Tất cả khóa (số dư lũy kế)", "Công nợ còn mở (tất cả kỳ)"])
def test_an_older_period_shows_the_same_debts(outstanding, view) -> None:
    current = outstanding.read(DECEMBER["period_start"], view)
    assert outstanding.page.as_of_label.text() == WITHOUT_PERIOD
    assert outstanding.page.outstanding_kpi.text() != "Còn nợ: 0 VND"
    assert current["classes"][1:] and b"Student SHORT" in current["csv"]
    for period in (NOVEMBER["period_start"], date(2026, 10, 1)):
        assert outstanding.read(period, view) == current


def test_the_view_of_a_period_and_its_detail_stop_at_the_same_day(outstanding, monkeypatch) -> None:
    page = outstanding.page
    asked = []

    def record(service, number, *_args, as_of_date, **_kwargs):
        detail = yield lambda: service.get_detail(number, as_of_date=as_of_date)
        asked.append(detail)

    monkeypatch.setattr(outstanding_list_page, "open_tuition_detail", record)
    for period, day, lessons in (
        (NOVEMBER, date(2026, 11, 30), 2), (DECEMBER, TODAY, 3),
    ):
        outstanding.read(period["period_start"], "Enrollment giao kỳ (số dư lũy kế)")
        page.search_bar.setText("SHORT")
        page._filters_changed()
        assert page.as_of_label.text() == f"Tính đến {day:%d/%m/%Y}"
        (item,) = page._items
        assert item.expected_tuition == lessons * UNIT_FEE
        page._show_detail(item)
        detail = asked.pop()
        assert (detail.as_of_date, detail.balance) == (day, item.outstanding)


def test_the_list_shows_and_filters_the_state_of_the_contract(outstanding) -> None:
    page = outstanding.page
    outstanding.read(NOVEMBER["period_start"], "Công nợ còn mở (tất cả kỳ)")
    _choose(page.class_combo, "PY1")
    shown = dict(zip(_column(page, "Mã HS"), _column(page, ENROLLMENTS), strict=True))
    assert shown == {"SHORT": "Đang học", "ADJUSTED": "Đang học", "LEFT": "Đã nghỉ"}
    _choose(page.enrollment_combo, "Đã nghỉ")
    assert _column(page, "Mã HS") == ["LEFT"]
    assert page.outstanding_kpi.text() == f"Còn nợ: {int(DEBTS['LEFT']):,} VND"
    _choose(page.enrollment_combo, "Đã hoàn thành")
    assert page._items == []
    page._clear_filters()
    assert page.enrollment_combo.currentText() == "Tất cả" and len(page._items) > 3


def test_the_debt_cards_of_the_dashboard_do_not_follow_the_period(outstanding) -> None:
    shell = outstanding.shell
    shell.navigate_to("dashboard")
    cards = {}
    for period in (DECEMBER, NOVEMBER):
        _choose_period(shell, period["period_start"])
        cards[period["period_start"]] = [
            [label.text() for label in card.findChildren(QLabel)]
            for card in shell.dashboard_page.stats_grid._cards
        ]
    december, november = cards.values()
    debts = [card for card in december if "(all courses)" in str(card).replace("\\n", " ")]
    assert len(debts) == 2 and "0" not in str(debts[1]).split()
    assert [card for card in november if card in debts] == debts
    assert december != november  # the other cards do follow it
