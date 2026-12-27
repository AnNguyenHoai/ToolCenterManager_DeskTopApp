"""Issue #105 (FEAT-017): the invoice label on the income form, list and settlement page."""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLabel, QMessageBox

from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.services.financial_settlement_service import INVOICE_SPLIT_FIELDS
from centermanager.ui.finance_workspace.financial_settlement_page import FinancialSettlementPage
from centermanager.ui.finance_workspace.income_detail_dialog import IncomeDetailDialog
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.finance_workspace.income_list_page import IncomeListPage
from tests.test_feat_017_income_invoice import (  # noqa: F401
    FEB, JAN, NO, TODAY, YES, _fill, center,
)


@pytest.fixture
def asked(monkeypatch):
    """Every message; the answer to a question is ``asked.answer``."""
    class Asked(list):
        answer = QMessageBox.StandardButton.No

    shown = Asked()

    def show(_parent, _title, text, *_args, **_kwargs):
        shown.append(text)
        return shown.answer

    for name in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(show))
    return shown


@pytest.fixture
def open_form(center, qtbot, asked):  # noqa: F811
    def open_(income_id=None):
        services = center.incomes
        form = IncomeFormDialog(
            services, services._student_service, services._class_service, income_id=income_id,
            initial_payment_date=TODAY)
        qtbot.addWidget(form)
        return form
    return open_


@pytest.fixture
def settlement(center, qtbot, asked):  # noqa: F811
    page = FinancialSettlementPage(
        center.settlements, SimpleNamespace(notify=lambda text, _level: asked.append(text)))
    qtbot.addWidget(page)
    page.set_write_enabled(True)
    page.settlement_changed.connect(page.refresh)
    return page


def _choices(form) -> list[str]:
    return [form.invoice_combo.itemText(row) for row in range(form.invoice_combo.count())]


# --- The form -----------------------------------------------------------------------------


@pytest.mark.parametrize("wallet", (0, 1))
def test_nothing_is_chosen_and_nothing_is_saved_without_a_choice(
    open_form, center, asked, wallet  # noqa: F811
) -> None:
    form = open_form()
    form.source_combo.setCurrentIndex(1)
    form.other_source_edit.setText("Books")
    form.amount_spin.setValue(5000)
    form.method_combo.setCurrentIndex(form.method_combo.findData(("CASH", "BANK")[wallet]))
    assert _choices(form) == ["— Chọn —", "Có hóa đơn", "Không hóa đơn"]
    assert form.invoice_combo.currentData() is None
    form._save()
    assert center.count() == 0 and len(asked) == 1 and "Hóa đơn" in asked[0]
    form.invoice_combo.setCurrentIndex(2)
    form._save()
    (income,), _total = center.incomes.list_incomes()
    assert income.invoice_status == NO and len(asked) == 1


def test_the_form_corrects_the_answer_and_cannot_take_it_away(open_form, center, asked) -> None:  # noqa: F811
    income_id = center.other(5000, YES)
    form = open_form(income_id)
    assert _choices(form) == ["Có hóa đơn", "Không hóa đơn"]
    assert form.invoice_combo.currentData() == YES
    form.invoice_combo.setCurrentIndex(1)
    form._save()
    assert asked == [] and center.label(income_id) == NO


def test_an_older_income_stays_unclassified_until_somebody_answers(open_form, center, asked) -> None:  # noqa: F811
    income_id = center.other(5000, YES)
    center.forget(income_id)
    form = open_form(income_id)
    assert form.invoice_combo.currentText() == "Chưa phân loại"
    form.note_edit.setText("Slip 4")
    form._save()
    assert asked == [] and center.label(income_id) is None
    assert center.incomes.get_income(income_id).note == "Slip 4"
    form = open_form(income_id)
    form.invoice_combo.setCurrentIndex(1)
    form._save()
    assert center.label(income_id) == YES


def test_only_the_label_of_a_refund_is_edited(open_form, center, asked) -> None:  # noqa: F811
    center.tuition(1000, YES)
    refund = center.refund(300, invoice_status=YES).linked_income_id
    form = open_form(refund)
    assert form.amount_spin.value() == -300
    assert not (form.amount_spin.isEnabled() or form.method_combo.isEnabled()
                or form.date_edit.isEnabled())
    form.invoice_combo.setCurrentIndex(1)
    form._save()
    income = center.incomes.get_income(refund)
    assert asked == [] and (income.amount, income.invoice_status) == (-300, NO)


# --- The list and the detail --------------------------------------------------------------


def test_the_list_shows_and_filters_the_answer(center, qtbot, asked) -> None:  # noqa: F811
    old = center.other(1, YES)
    center.other(2, NO)
    center.other(4, YES)
    center.forget(old)
    page = IncomeListPage(
        center.incomes, center.incomes._student_service, center.incomes._class_service, None)
    qtbot.addWidget(page)
    page.refresh(target_date=FEB, period_start=FEB.replace(day=1), period_end=FEB.replace(day=28),
                 period_configured=True, period_closed=False)
    table = page.data_table.table
    headers = [table.horizontalHeaderItem(n).text().split(" ▲")[0].split(" ▼")[0]
               for n in range(table.columnCount())]
    column = headers.index("Hóa đơn")

    def shown() -> list[str]:
        return sorted(table.item(row, column).text() for row in range(table.rowCount()))

    assert shown() == ["Chưa phân loại", "Có hóa đơn", "Không hóa đơn"]
    for label in shown():
        page.invoice_combo.setCurrentIndex(page.invoice_combo.findText(label))
        assert shown() == [label]
    page._clear_filters()
    assert page.invoice_combo.currentIndex() == 0 and len(shown()) == 3

    detail = IncomeDetailDialog(center.incomes, old)
    qtbot.addWidget(detail)
    assert detail.invoice_label.text() == "Chưa phân loại"


# --- The settlement page ------------------------------------------------------------------


def _rows(page) -> dict[str, tuple[str, str]]:
    return {part: tuple(page._split_labels[f"income_{part}_{wallet}"].text()
                        for wallet in ("cash", "bank"))
            for part in ("invoiced", "not_invoiced", "unclassified")}


def test_the_rows_below_the_income_show_its_parts(settlement, center) -> None:  # noqa: F811
    center.other(1000, YES)
    settlement.refresh(target_date=FEB)
    assert _rows(settlement)["invoiced"] == ("1,000 ₫", "0 ₫")
    assert all(widget.isHidden() for widget in settlement._unclassified_row)
    _fill(center)
    settlement.refresh(target_date=FEB)
    assert _rows(settlement) == {
        "invoiced": ("1,900 ₫", "0 ₫"), "not_invoiced": ("50.25 ₫", "180 ₫"),
        "unclassified": ("30 ₫", "7 ₫"),
    }
    assert not any(widget.isHidden() for widget in settlement._unclassified_row)


def test_unclassified_income_is_announced_and_does_not_stop_the_closing(
    settlement, center, asked  # noqa: F811
) -> None:
    center.forget(center.other(8, YES, day=JAN), center.other(9, YES, day=JAN))
    settlement.refresh(target_date=JAN)
    settlement.opening_cash.setText("0")
    settlement.opening_bank.setText("0")
    settlement.actual_cash.setText("17")
    settlement.actual_bank.setText("0")
    settlement.confirm_btn.click()
    assert len(asked) == 1 and "Còn 2 khoản thu chưa phân loại" in asked[0]
    assert settlement.status_label.text() != "CONFIRMED"
    asked.answer = QMessageBox.StandardButton.Yes
    settlement.confirm_btn.click()
    assert settlement.status_label.text() == "CONFIRMED"
    assert _rows(settlement)["unclassified"] == ("17 ₫", "0 ₫")


def test_a_fully_classified_period_is_closed_with_the_usual_question(
    settlement, center, asked  # noqa: F811
) -> None:
    center.other(8, YES, day=JAN)
    settlement.refresh(target_date=JAN)
    settlement.actual_cash.setText("8")
    settlement.actual_bank.setText("0")
    settlement.confirm_btn.click()
    assert len(asked) == 1 and "phân loại" not in asked[0]


def test_a_period_closed_before_says_that_there_are_no_data(settlement, center) -> None:  # noqa: F811
    center.other(8, YES, day=JAN)
    center.close()
    with center.factory.begin() as db:
        db.query(FinancialSettlement).update(dict.fromkeys(INVOICE_SPLIT_FIELDS))
    settlement.refresh(target_date=JAN)
    assert settlement.status_label.text() == "CONFIRMED"
    assert settlement.income_cash.text() == "8 ₫"
    rows = _rows(settlement)
    assert rows["invoiced"] == rows["not_invoiced"] == ("Không có dữ liệu",) * 2
    assert all(widget.isHidden() for widget in settlement._unclassified_row)


def test_the_added_controls_fit_a_small_screen(settlement, center, qtbot) -> None:  # noqa: F811
    """1366x768: the window frame, the navigation and the period bar take the rest."""
    _fill(center)
    settlement.refresh(target_date=FEB)
    assert settlement.minimumSizeHint().height() < 560

    def width(*, with_filter: bool) -> int:
        page = IncomeListPage(
            center.incomes, center.incomes._student_service, center.incomes._class_service, None)
        qtbot.addWidget(page)
        if not with_filter:
            page.invoice_combo.hide()
            for label in page.findChildren(QLabel):
                if label.text() == "Hóa đơn:":
                    label.hide()
        return page.minimumSizeHint().width()

    # Compared and not in pixels, because the fonts of each computer differ.
    assert width(with_filter=True) == width(with_filter=False)
