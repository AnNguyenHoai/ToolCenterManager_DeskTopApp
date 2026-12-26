"""BUG-014: a money card shows every digit, also where the window is small."""

from __future__ import annotations

import os
from decimal import Decimal

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtCore import QPoint, QRect  # noqa: E402
from PySide6.QtGui import QFontMetrics  # noqa: E402
from PySide6.QtWidgets import QApplication, QScrollArea  # noqa: E402

from centermanager.ui.finance_workspace.finance_dashboard_page import (  # noqa: E402
    FinanceDashboardPage,
)
from centermanager.ui.shared import MetricCard, StatisticGrid  # noqa: E402

# Room for the page in the main window at 1366x768.
SMALL_SCREEN = (938, 494)
HUNDREDS_OF_BILLIONS = Decimal("987654321098")


class _Money:
    def __init__(self, amount: Decimal) -> None:
        self.amount = amount

    def get_dashboard_data(self, **_period) -> dict:
        return {
            "revenue_period": self.amount, "expense_period": self.amount,
            "net_cash_flow": -self.amount, "total_outstanding": self.amount,
            "revenue_today": self.amount, "expense_today": self.amount,
            "students_with_debt": 12, "unconfigured_tuition_count": 0,
        }


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _settle(qapp) -> None:
    for _ in range(20):
        qapp.processEvents()


def _is_whole(label) -> bool:
    needed = QFontMetrics(label.font()).horizontalAdvance(label.text())
    return needed <= label.contentsRect().width()


@pytest.mark.parametrize("amount", [
    Decimal(0), Decimal("45250000"), Decimal("1234567890"), HUNDREDS_OF_BILLIONS,
])
def test_the_dashboard_shows_every_digit_on_a_small_screen(qapp, amount) -> None:
    page = FinanceDashboardPage(_Money(amount))
    page.resize(*SMALL_SCREEN)
    page.show()
    page.refresh()
    _settle(qapp)

    viewport = page.findChild(QScrollArea).viewport()
    values = [card.value_label for card in page.stats_grid._cards]
    assert values[2].text() == f"{-amount:,.0f} VND"
    for value in values:
        shown = QRect(value.mapTo(viewport, QPoint(0, 0)), value.size())
        assert _is_whole(value), value.text()
        assert 0 <= shown.left() and shown.right() < viewport.width(), value.text()
    page.close()


def test_usual_amounts_keep_four_cards_in_a_row(qapp) -> None:
    page = FinanceDashboardPage(_Money(Decimal("4525000")))
    page.resize(*SMALL_SCREEN)
    page.show()
    page.refresh()
    _settle(qapp)

    assert len({card.y() for card in page.stats_grid._cards}) == 2
    page.close()


def test_the_cards_follow_the_width_and_the_amounts(qapp) -> None:
    grid = StatisticGrid()
    grid.set_metrics([{"label": str(n), "value": "1 VND"} for n in range(4)], columns=4)
    grid.resize(900, 200)
    grid.show()

    def rows() -> int:
        _settle(qapp)
        assert all(_is_whole(card.value_label) for card in grid._cards)
        return len({card.y() for card in grid._cards})

    assert rows() == 1
    grid.update_value(3, f"{-HUNDREDS_OF_BILLIONS:,.0f} VND")
    assert rows() == 2
    grid.resize(300, 500)
    assert rows() == 4
    grid.resize(1500, 200)
    assert rows() == 1
    grid.close()


def test_a_single_card_never_gets_too_narrow_for_its_value(qapp) -> None:
    card = MetricCard("income", "Income", "1 VND")
    card.show()
    card.set_value(f"{-HUNDREDS_OF_BILLIONS:,.0f} VND")
    _settle(qapp)
    card.resize(card.minimumSizeHint().width(), card.height())
    _settle(qapp)

    small = card.value_label.fontInfo().pixelSize()
    assert _is_whole(card.value_label)
    card.resize(600, card.height())
    _settle(qapp)
    assert _is_whole(card.value_label)
    assert card.value_label.fontInfo().pixelSize() > small
    card.close()
