"""BUG-014: the money cards of the Finance dashboard in the real window at 1366x768 and smaller."""

from __future__ import annotations

from decimal import Decimal

import pytest
from PySide6.QtCore import QPoint, QRect
from PySide6.QtGui import QFontMetrics
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QScrollArea


@pytest.mark.parametrize("amount", [Decimal("45250000"), Decimal("987654321098")])
@pytest.mark.parametrize("width", [1366, 1000])
def test_every_digit_is_on_the_screen(desktop, amount, width) -> None:
    app = desktop("admin")
    page = app.open_finance("dashboard")
    app.window.resize(width, 768)
    app.window.show()
    page._update_kpis({
        "revenue_period": amount, "expense_period": amount,
        "net_cash_flow": -amount, "total_outstanding": amount,
        "revenue_today": amount, "expense_today": amount,
    })
    QTest.qWait(50)

    viewport = page.findChild(QScrollArea).viewport()
    values = [card.value_label for card in page.stats_grid._cards]
    assert values[2].text().startswith("-")
    for value in values:
        shown = QRect(value.mapTo(viewport, QPoint(0, 0)), value.size())
        needed = QFontMetrics(value.font()).horizontalAdvance(value.text())
        assert needed <= value.contentsRect().width(), value.text()
        assert 0 <= shown.left() and shown.right() < viewport.width(), value.text()
