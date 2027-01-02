"""One month of bookkeeping: the accountant keeps it, the administrator closes it."""

from __future__ import annotations

from decimal import Decimal

import pytest
from PySide6.QtCore import QDate, QEvent
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox
from sqlalchemy import func, select

from centermanager.models.expense import Expense
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.ui.finance_workspace.action_state import PERIOD_CLOSED_TEXT
from centermanager.ui.finance_workspace.expense_form_dialog import ExpenseFormDialog
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from desktop_app import DesktopApp, button
from test_rpc_reads import PASSWORD

CREATE_INCOME = "IncomeService.create_income"
READS_OF_THE_INCOME_PAGE = {
    "FinancePeriodService.list_resolved_periods", "FinancePeriodService.is_period_closed",
    "IncomeService.list_incomes", "IncomeService.sum_incomes",
}
TUITION, SPENT = Decimal("200000"), Decimal("50000")


def _pay_tuition(dialog, day=None) -> None:
    results = dialog.tuition_picker.results
    results.setCurrentRow(next(
        row for row in range(results.count())
        if results.item(row).data(0x0100).student_code == "HS-MAIN"
    ))
    dialog.amount_spin.setValue(float(TUITION))
    dialog.invoice_combo.setCurrentIndex(1)
    if day is not None:
        dialog.date_edit.setDate(QDate(day.year, day.month, day.day))


def _pay_and_save(dialog) -> None:
    _pay_tuition(dialog)
    dialog.save_btn.click()
    assert not dialog.isVisible()


def _spend(dialog) -> None:
    dialog.desc_edit.setPlainText("Whiteboard pens")
    dialog.amount_spin.setValue(float(SPENT))
    dialog.save_btn.click()
    assert not dialog.isVisible()


def _money(text: str) -> Decimal:
    return Decimal(text.replace(".", "").replace(",", ".").replace("đ", "").strip())


def _debt(app, enrollment_id: int) -> Decimal:
    page = app.open_finance("outstanding")
    button(page.balance_choice, "Tất cả").click()  # all, a paid contract too
    app.settle()
    page._on_page_requested(1, 50)
    app.settle()
    return next(item for item in page._items if item.enrollment_id == enrollment_id).outstanding


def _cash_flow(app) -> tuple[Decimal, Decimal]:
    """Income and paid expense, as the dashboard writes them."""
    page = app.open_finance("dashboard")
    # The cards from before the last refresh wait here until they are deleted.
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    texts = [
        label.text() for label in widgets_in(page, QLabel)
        if label.text() and label.isVisible()
    ]
    return tuple(
        _money(texts[texts.index(title) + 1])
        for title in ("Thu trong kỳ", "Đã chi trong kỳ")
    )


def _cash_wallet(app) -> tuple[Decimal, Decimal, Decimal]:
    page = app.open_finance("settlement")
    return tuple(
        _money(label.text()) for label in (page.income_cash, page.expense_cash, page.expected_cash)
    )


def test_a_month_from_the_first_payment_to_the_closed_books(server, database) -> None:
    ids, month = database.ids, database.ids.lesson_day

    def run(username, work) -> DesktopApp:
        app = DesktopApp(server.url)
        app.run(username, PASSWORD, work)
        return app

    def keep_the_books(app) -> None:
        app.open_finance("outstanding", month)
        debt, flow, wallet = _debt(app, ids.enrollment), _cash_flow(app), _cash_wallet(app)

        income = app.open_finance("income")
        rows = income.data_table.table.rowCount()
        app.answer(IncomeFormDialog, _pay_and_save)
        income.add_btn.click()
        app.settle()
        assert income.data_table.table.rowCount() == rows + 1
        assert _debt(app, ids.enrollment) == debt - TUITION

        expense = app.open_finance("expense")
        app.answer(ExpenseFormDialog, _spend)
        expense.add_btn.click()

        assert _cash_flow(app) == (flow[0] + TUITION, flow[1] + SPENT)
        received, paid, expected = _cash_wallet(app)
        assert (received, paid) == (wallet[0] + TUITION, wallet[1] + SPENT)
        assert expected == wallet[2] + TUITION - SPENT

        page = app.open_finance("settlement")
        assert page.opening_cash.text() == "1.000 đ" and not page.opening_cash.isEnabled()
        page.actual_cash.setText(str(expected))
        page.actual_bank.setText(str(_money(page.expected_bank.text())))
        page.comment_edit.setPlainText("Counted by the accountant")
        page.save_btn.click()
        app.settle()
        assert page.difference_cash.text() == "0 đ" and not page.confirm_btn.isEnabled()

    assert run("finance", keep_the_books).boxes == []

    def close_the_books(app) -> None:
        page = app.open_finance("settlement", month)
        assert page.opening_cash.text() == "1.000 đ" and page.difference_cash.text() == "0 đ"
        assert page.comment_edit.toPlainText() == "Counted by the accountant"
        page.confirm_btn.click()
        app.settle()
        assert page.status_label.text() == "Đã chốt"

    assert [title for title, _ in run("admin", close_the_books).boxes] == ["Chốt sổ"]

    def pay_late(app) -> None:
        income = app.open_finance("income", month)
        assert not income.add_btn.isEnabled()
        assert income.add_btn.toolTip() == PERIOD_CLOSED_TEXT

        # A form of the open period, with a date in the closed one.
        def save(dialog) -> None:
            _pay_tuition(dialog, month)
            dialog.save_btn.click()
            assert dialog.isVisible(), "refused, and nothing typed is lost"
            assert dialog.amount_spin.value() == float(TUITION)
            dialog.reject()

        income = app.open_finance("income", app.window.finance_workspace.period_combo
                                  .itemData(0).period_start)
        app.answer(IncomeFormDialog, save)
        income.add_btn.click()

    (refusal,) = run("finance", pay_late).boxes
    assert "đã chốt" in refusal[1].lower() or "closed" in refusal[1].lower(), refusal

    def reopen(app) -> None:
        page = app.open_finance("settlement", month)
        page.reopen_btn.click()  # the reason is asked with QInputDialog.getText
        app.settle()
        assert page.status_label.text() == "Chưa chốt"

    assert run("admin", reopen).boxes == []

    def pay_again(app) -> None:
        income = app.open_finance("income", month)
        app.answer(IncomeFormDialog, _pay_and_save)
        income.add_btn.click()

    assert run("finance", pay_again).boxes == []

    with database.factory() as db:
        paid = db.scalars(select(Income).where(
            Income.enrollment_id == ids.enrollment, Income.id != ids.income
        )).all()
        assert [(item.amount, item.payment_method) for item in paid] == [(TUITION, "CASH")] * 2
        assert {item.finance_period_start for item in paid} == {month.replace(day=1)}
        assert db.scalar(select(func.count()).select_from(Expense).where(
            Expense.description == "Whiteboard pens")) == 1
        settlement = db.scalars(select(FinancialSettlement).where(
            FinancialSettlement.finance_period_start == month.replace(day=1))).one()
        assert settlement.status == "DRAFT"


@pytest.mark.parametrize("reload_first", (False, True))
def test_a_payment_whose_answer_was_lost_is_saved_once(
    server, database, link, reload_first
) -> None:
    network = link()
    app = DesktopApp(network.url)
    asked: list[str] = []

    def answer_box(box) -> None:
        asked.append(box.text())
        wanted = "Tải lại" if reload_first else "Đóng"
        next(item for item in box.buttons() if item.text() == wanted).click()

    def save_twice(dialog) -> None:
        _pay_tuition(dialog)
        network.lose_answer_to("create_income")
        app.answer(QMessageBox, answer_box)
        app.start_action()
        dialog.save_btn.click()
        # "Tải lại" reads the page behind the form at once, in a thread of its own.
        sent, *reads = app.transport.sent
        assert sent == CREATE_INCOME
        assert set(reads) <= (READS_OF_THE_INCOME_PAGE if reload_first else set())
        assert dialog.isVisible() and dialog.unsaved_line.text() == OUTCOME_UNKNOWN_TEXT
        assert asked == [OUTCOME_UNKNOWN_TEXT]
        dialog.save_btn.click()
        assert not dialog.isVisible()

    def work(app) -> None:
        income = app.open_finance("income", database.ids.lesson_day)
        app.answer(IncomeFormDialog, save_twice)
        income.add_btn.click()
        app.settle()
        assert income.data_table.total_rows == 1

    app.run("finance", PASSWORD, work)
    assert network.lost_answers == 1 and asked == [OUTCOME_UNKNOWN_TEXT] and app.boxes == []
    with database.factory() as db:
        assert db.scalar(select(func.count()).select_from(Income).where(
            Income.enrollment_id == database.ids.enrollment,
            Income.amount == TUITION)) == 1
