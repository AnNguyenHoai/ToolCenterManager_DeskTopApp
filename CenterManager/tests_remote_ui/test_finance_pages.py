"""FEAT-023 part 3: the new finance pages show the same amounts as the books, and all of them."""

from __future__ import annotations

from decimal import Decimal
from itertools import product

import pytest
from PySide6.QtGui import QFontMetrics
from PySide6.QtWidgets import QApplication

from centermanager.models.expense import Expense
from centermanager.models.income import Income
from centermanager.ui.words import money_text, parse_money
from test_finance_detail_in_place import finance, many_books  # noqa: F401
from test_rpc_finance_reads import CREDITS, DEBTS, DECEMBER, NOVEMBER, make_books  # noqa: F401

EVERYTHING = dict(offset=0, limit=None, hide_settled_inactive=True)


def _rows(page) -> list[dict[str, str]]:
    """The rows of the page in front, by the key of the column."""
    table = page.data_table
    keys = [column["key"] for column in table._columns]
    return [
        {key: table.table.item(row, n).text() for n, key in enumerate(keys)}
        for row in range(table.table.rowCount())
    ]


def _total(page, key: str) -> str:
    table = page.data_table
    return table.totals.value([column["key"] for column in table._columns].index(key))


def _all_rows(page) -> list[dict[str, str]]:
    table = page.data_table
    found = _rows(page)
    while table.next_btn.isEnabled():
        table.next_btn.click()
        QApplication.processEvents()
        found += _rows(page)
    return found


def _amount(text: str) -> Decimal:
    return parse_money(text.removeprefix("Nợ ").removeprefix("Trả trước ")) or Decimal(0)


def _choose_period(shell, period: dict) -> None:
    combo = shell.period_combo
    combo.setCurrentIndex(next(
        n for n in range(combo.count())
        if combo.itemData(n).period_start == period["period_start"]
    ))


@pytest.fixture
def opened(finance):  # noqa: F811
    found = finance("finance")
    yield found
    assert found.messages == []


def test_the_debts_are_those_of_the_service_under_every_filter(opened) -> None:
    shell = opened.shell
    shell.navigate_to("outstanding")
    page = shell.outstanding_page
    classes = [page.class_combo.itemData(n) for n in range(page.class_combo.count())]
    states = ("OWED", "PREPAID", None, "PAID", "NO_TUITION_CONFIGURED")
    seen = 0
    for state, class_id, contract in product(states, classes, (None, "WITHDRAWN")):
        page.enrollment_combo.setCurrentIndex(page.enrollment_combo.findData(contract))
        page.class_combo.setCurrentIndex(page.class_combo.findData(class_id))
        page.balance_choice.choose(state)
        page._filters_changed()
        items, total, stats = page._service.get_outstanding_page(
            **EVERYTHING, class_id=class_id, status_filter=state, enrollment_status=contract,
            sort_by=page._sort_by, ascending=page._sort_ascending, view=page._view(),
        )
        shown = _all_rows(page)
        seen += len(shown)
        assert len(shown) == total == len(items), (state, class_id, contract)
        for row, item in zip(shown, items, strict=True):
            assert row["student_code"] == item.student_code
            assert row["paid"] == f"{item.paid:,.0f}".replace(",", ".")
            if item.tuition_configured:
                assert row["expected_tuition"] == f"{item.expected_tuition:,.0f}".replace(",", ".")
                assert _amount(row["outstanding"].replace("Đã đủ", "")) == Decimal(
                    f"{abs(item.outstanding):.0f}")
                assert ("Nợ" in row["outstanding"]) is (item.outstanding > 0)
            else:
                assert (row["expected_tuition"], row["outstanding"]) == (
                    "Chưa cấu hình", "Chưa xác định")
        if not items:
            continue
        # The last line is the sum of all pages of this filter, debt and prepaid apart.
        known = [item for item in items if item.tuition_configured]
        assert _total(page, "student_name") == f"Tổng {total} ghi danh"
        assert _amount(_total(page, "paid")) == Decimal(f"{sum(i.paid for i in known):.0f}")
        assert stats["total_paid"] == sum(item.paid for item in known)
        parts = dict(part.rsplit(" ", 1) for part in _total(page, "outstanding").split(" · "))
        owed = sum(item.outstanding for item in known if item.outstanding > 0)
        prepaid = -sum(item.outstanding for item in known if item.outstanding < 0)
        for name, amount in (("Nợ", owed), ("Trả trước", prepaid)):
            assert _amount(parts.get(name, "0")) == Decimal(f"{amount:.0f}"), (name, state)
    assert seen > 60


def test_the_head_counts_the_whole_center_whatever_is_filtered(opened) -> None:
    shell = opened.shell
    shell.navigate_to("outstanding")
    page = shell.outstanding_page
    items, _total, _stats = page._service.get_outstanding_page(**EVERYTHING)
    owing = [item for item in items if item.outstanding > 0]
    left = [item for item in owing if item.enrollment_status in ("WITHDRAWN", "COMPLETED")]
    assert {item.student_code for item in owing} >= DEBTS.keys() and left
    expected = (
        money_text(sum(item.outstanding for item in owing)),
        f"{len({item.student_id for item in owing})} em",
        f"{len({item.student_id for item in left})} em · "
        f"{money_text(sum(item.outstanding for item in left))}",
        money_text(-sum(item.outstanding for item in items if item.outstanding < 0)),
    )
    assert sum(CREDITS.values()) > 0

    def head() -> tuple[str, ...]:
        return tuple(label.text() for label in (
            page.debt_kpi, page.debt_students_kpi, page.ended_debt_kpi, page.prepaid_kpi))

    assert head() == expected
    page.balance_choice.button("PREPAID").click()
    page.search_bar.setText("OVER")
    page._filters_changed()
    assert head() == expected
    page.refresh()
    assert head() == expected and len(page._items) == 1


@pytest.mark.parametrize("period", [DECEMBER, NOVEMBER], ids=["december", "november"])
def test_income_and_its_sum_under_every_filter(opened, many_books, period) -> None:  # noqa: F811
    shell = opened.shell
    _choose_period(shell, period)
    shell.navigate_to("income")
    page = shell.income_page
    with many_books.server.factory() as db:
        stored = [
            (i.amount, i.status, i.payment_method, i.income_type, i.invoice_status)
            for i in db.query(Income).filter(
                Income.finance_period_start == period["period_start"], Income.deleted_at.is_(None))
        ]
    assert stored
    for status, method, kind in product(
        ("ACTIVE", "VOIDED", "ALL"), ("", "CASH", "BANK"), ("", "Tuition", "Other")
    ):
        for box, value in (
            (page.status_combo, status), (page.method_combo, method), (page.type_combo, kind),
        ):
            at = box.findData(value)
            box.setCurrentIndex(at if at >= 0 else 0)
        expected = sorted(
            row[0] for row in stored
            if status in (row[1], "ALL") and method in (row[2], "") and kind in (row[3], "")
        )
        shown = _all_rows(page)
        assert sorted(parse_money(row["amount"]) for row in shown) == expected, (status, method)
        if expected:
            assert parse_money(_total(page, "amount")) == sum(expected)
            assert _total(page, "student_name").startswith(str(len(expected)))


@pytest.mark.parametrize("period", [DECEMBER, NOVEMBER], ids=["december", "november"])
def test_expenses_and_their_sum_under_every_filter(opened, many_books, period) -> None:  # noqa: F811
    shell = opened.shell
    _choose_period(shell, period)
    shell.navigate_to("expense")
    page = shell.expense_page
    with many_books.server.factory() as db:
        stored = [
            (e.amount, e.status, e.payment_method) for e in db.query(Expense).filter(
                Expense.payment_date >= period["period_start"],
                Expense.payment_date <= period["period_end"], Expense.deleted_at.is_(None))
        ]
    page._clear_filters()
    shown = _all_rows(page)
    assert sorted(parse_money(row["amount"]) for row in shown) == sorted(row[0] for row in stored)
    if stored:
        assert parse_money(_total(page, "amount")) == sum(r[0] for r in stored)
    for method in ("CASH", "BANK"):
        page.method_combo.setCurrentIndex(page.method_combo.findData(method))
        expected = sorted(row[0] for row in stored if row[2] == method)
        assert sorted(parse_money(row["amount"]) for row in _all_rows(page)) == expected


def test_a_period_is_offered_only_where_it_counts(opened) -> None:
    shell = opened.shell
    shown = {}
    for page_id in (
        "dashboard", "income", "expense", "wallet_transfer", "outstanding", "settlement",
        "diagnostics",
    ):
        shell.navigate_to(page_id)
        shown[page_id] = not shell.period_combo.isHidden()
    assert shown == {
        "dashboard": True, "income": True, "expense": True, "wallet_transfer": True,
        "outstanding": False, "settlement": True, "diagnostics": False,
    }
    shell.navigate_to("outstanding")
    shell.outstanding_page.period_view_action.setChecked(True)
    assert not shell.period_combo.isHidden() and not shell.outstanding_page.period_strip.isHidden()
    shell.outstanding_page.period_view_action.setChecked(False)
    assert shell.period_combo.isHidden() and shell.outstanding_page.period_strip.isHidden()


@pytest.mark.parametrize("page_id", ["income", "expense", "wallet_transfer", "outstanding"])
def test_no_amount_is_cut_on_a_small_screen(opened, page_id) -> None:
    shell = opened.shell
    (opened.window or shell).resize(1366, 768)
    _choose_period(shell, DECEMBER)
    shell.navigate_to(page_id)
    QApplication.processEvents()
    table = shell.content_stack.currentWidget().data_table
    keys = [column["key"] for column in table._columns]
    money = [n for n, column in enumerate(table._columns) if column.get("align") == "right"]
    assert money and table.table.rowCount()
    for n in money:
        room = table.table.columnWidth(n)
        texts = [table.table.item(row, n).text() for row in range(table.table.rowCount())]
        totals = table.totals.value(n) if table.totals.isVisibleTo(table) else ""
        metrics = QFontMetrics(table.table.font())
        for text in (*texts, totals):
            assert metrics.horizontalAdvance(text) < room, (keys[n], text)
