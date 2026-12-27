"""Issue #104 (FEAT-014): the transfer page and form, the settlement rows and the dashboard."""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QDate, QPoint
from PySide6.QtWidgets import QFileDialog, QInputDialog, QMenu, QLabel, QMessageBox

from centermanager.core.current_user import CurrentUserContext
from centermanager.ui.finance_workspace import wallet_transfer_list_page as page_module
from centermanager.ui.finance_workspace.finance_dashboard_page import FinanceDashboardPage
from centermanager.ui.finance_workspace.financial_settlement_page import FinancialSettlementPage
from centermanager.ui.finance_workspace.wallet_transfer_form_dialog import (
    WalletTransferFormDialog,
)
from centermanager.ui.finance_workspace.wallet_transfer_list_page import WalletTransferListPage
from tests.test_feat_014_wallet_transfer import (  # noqa: F401
    CLERK, DEC, FEB, JAN, MILLION, TODAY, books,
)

MONTH = {"period_start": date(2026, 2, 1), "period_end": date(2026, 2, 28)}


@pytest.fixture
def asked(monkeypatch):
    """Every message; the answer to a question is ``asked.answer``."""
    class Asked(list):
        answer = QMessageBox.StandardButton.No

    shown = Asked()

    def show(_parent, title, text, *_args, **_kwargs):
        shown.append((title, text))
        return shown.answer

    for name in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(show))
    return shown


@pytest.fixture
def page(qapp, books):  # noqa: F811
    page = WalletTransferListPage(books.transfers, None)
    page.set_write_enabled(True)
    page.refresh(**MONTH, period_configured=True, period_closed=False)
    yield page
    page.deleteLater()


@pytest.fixture
def form(qapp, books):  # noqa: F811
    dialog = WalletTransferFormDialog(books.transfers)
    yield dialog
    dialog.deleteLater()


def _cells(page, row: int) -> list[str]:
    table = page.data_table.table
    return [table.item(row, column).text() for column in range(table.columnCount())]


def test_the_page_lists_totals_and_exports_the_period(
    page, books, asked, monkeypatch, tmp_path  # noqa: F811
) -> None:
    books.move(Decimal("1500000.50"), note="Phiếu 7")
    books.move(200_000, source="BANK", target="CASH")
    books.move(999, JAN)  # another period
    page.refresh()
    assert page.data_table.table.rowCount() == 2
    first = next(_cells(page, row) for row in range(2) if "Phiếu 7" in _cells(page, row))
    assert first == ["20/02/2026", "Tiền mặt (CASH)", "Ngân hàng (BANK)",
                     "1,500,000.50 ₫", "Phiếu 7", "Admin", "Hiệu lực", ""]
    assert "Tiền mặt → Ngân hàng: 1,500,000.50 ₫" in page.totals_label.text()
    assert "Ngân hàng → Tiền mặt: 200,000 ₫" in page.totals_label.text()

    target = tmp_path / "out.csv"
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        staticmethod(lambda *_args, **_kwargs: (str(target), "")))
    page.export_btn.click()
    assert len(target.read_text("utf-8-sig").splitlines()) == 3 and asked == []


def test_cancelling_needs_a_reason_and_keeps_the_row(
    page, books, asked, monkeypatch  # noqa: F811
) -> None:
    books.move(500_000)
    page.refresh()
    assert not page.void_btn.isEnabled()
    page.data_table.table.selectRow(0)
    assert page.void_btn.isEnabled()

    for answer in (("Nhập nhầm", False), ("  ", True)):
        monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_args: answer))
        page.void_btn.click()
        assert books.rows()[0][-1] == "ACTIVE"
    assert [title for title, _text in asked] == ["Thiếu lý do"]

    monkeypatch.setattr(QInputDialog, "getText", staticmethod(lambda *_args: ("Nhập nhầm", True)))
    page.void_btn.click()
    assert books.rows()[0][-1] == "VOIDED"
    assert page.data_table.table.rowCount() == 0
    page.status_combo.setCurrentIndex(page.status_combo.findData(None))
    assert _cells(page, 0)[-2:] == ["Đã hủy", "Nhập nhầm"]
    page.data_table.table.selectRow(0)
    assert not page.void_btn.isEnabled()
    opened = []

    class KeptMenu(QMenu):
        def exec(self, *_args):
            opened.extend(action.text() for action in self.actions())

    monkeypatch.setattr(page_module, "QMenu", KeptMenu)
    page._on_context_menu(QPoint(), 0)
    assert opened == ["Xem chi tiết"], "a cancelled transfer can only be looked at"


def test_a_closed_period_locks_the_buttons(page, books) -> None:  # noqa: F811
    books.move(500_000)
    page.refresh(**MONTH, period_configured=True, period_closed=True)
    page.data_table.table.selectRow(0)
    for button in (page.add_btn, page.void_btn):
        assert not button.isEnabled()
    assert page.export_btn.isEnabled()


def test_without_the_write_session_nothing_can_be_changed(page, books) -> None:  # noqa: F811
    books.move(500_000)
    page.refresh()
    page.set_write_enabled(False)
    page.data_table.table.selectRow(0)
    assert not page.add_btn.isEnabled() and not page.void_btn.isEnabled()


def test_the_form_records_one_transfer(form, books, asked) -> None:  # noqa: F811
    books.earn(2 * MILLION, FEB, "BANK")
    assert form.to_label.text() == "Ngân hàng (BANK)"
    form.from_combo.setCurrentIndex(1)
    assert form.to_label.text() == "Tiền mặt (CASH)"
    form.save_btn.click()
    assert asked.pop() == ("Chưa lưu được", "Số tiền phải lớn hơn 0.") and books.rows() == []
    form.amount_edit.setText("1,250,000.50")
    form.date_edit.setDate(QDate(2030, 1, 1))
    assert form.date_edit.date().toPython() == TODAY, "no date to come"
    form.note_edit.setPlainText(" Rút quỹ ")
    form.save_btn.click()
    assert books.rows() == [(TODAY, "BANK", "CASH", Decimal("1250000.50"), "ACTIVE")]
    assert form.result() == form.DialogCode.Accepted and asked == []


@pytest.mark.parametrize("answer, stored", [
    (QMessageBox.StandardButton.No, 0), (QMessageBox.StandardButton.Yes, 1),
])
def test_a_known_balance_below_zero_is_a_warning_and_no_refusal(
    form, books, asked, answer, stored  # noqa: F811
) -> None:
    books.close(DEC, 0, 0, opening_cash=0, opening_bank=0)
    books.close(JAN, 100_000, 0)
    asked.answer = answer
    form.amount_edit.setText("100000")
    form._accepts_balance({"from_wallet": "CASH", "transfer_date": TODAY, "amount": Decimal(100000)})
    assert asked == [], "the whole balance may go"
    form.amount_edit.setText("150000")
    form.save_btn.click()
    ((title, text),) = asked
    assert title == "Số dư dự kiến bị âm"
    assert "Tiền mặt" in text and "100,000 ₫" in text and "-50,000 ₫" in text
    assert len(books.rows()) == stored


def test_an_unknown_balance_is_not_taken_for_zero(form, books, asked) -> None:  # noqa: F811
    books.close(DEC, 0, 0, opening_cash=0, opening_bank=0)  # January is still open
    form.amount_edit.setText("150000")
    form.save_btn.click()
    assert asked == [] and len(books.rows()) == 1


def test_saving_again_after_a_lost_answer_records_once_and_asks_once(
    form, books, asked, monkeypatch  # noqa: F811
) -> None:
    books.close(DEC, 0, 0, opening_cash=0, opening_bank=0)
    books.close(JAN, 0, 0)
    asked.answer = QMessageBox.StandardButton.Yes
    create = books.transfers.create_transfer

    def lost(**kwargs):
        create(**kwargs)
        raise RuntimeError("no answer")

    monkeypatch.setattr(books.transfers, "create_transfer", lost)
    form.amount_edit.setText("150000")
    form.save_btn.click()
    monkeypatch.setattr(books.transfers, "create_transfer", create)
    form.save_btn.click()
    assert len(books.rows()) == 1
    assert [title for title, _text in asked] == ["Số dư dự kiến bị âm", "Lỗi"]


def test_the_settlement_page_shows_the_transfers_apart(qapp, books) -> None:  # noqa: F811
    books.close(DEC, 0, 0, opening_cash=0, opening_bank=0)
    books.close(JAN, 5 * MILLION, 0)
    books.earn(MILLION, FEB)
    books.move(2 * MILLION, FEB)
    page = FinancialSettlementPage(books.settlements, books.periods, None)
    page.refresh(target_date=TODAY)
    grid = {
        label.text(): row
        for layout in page.findChildren(type(page.opening_cash.parentWidget().layout()))
        for row in range(layout.rowCount())
        if layout.itemAtPosition(row, 0) is not None
        and isinstance(label := layout.itemAtPosition(row, 0).widget(), QLabel)
    }
    layout = page.opening_cash.parentWidget().layout()

    def shown(name: str) -> list[str]:
        row = grid[name]
        return [layout.itemAtPosition(row, column).widget().text() for column in (1, 2)]

    assert [text.split()[0] for text in shown("Chuyển vào")] == ["0", "2,000,000"]
    assert [text.split()[0] for text in shown("Chuyển ra")] == ["2,000,000", "0"]
    texts = [label.text() for label in page.findChildren(QLabel)]
    assert any("4,000,000" in text for text in texts), "5 + 1 - 2 million in cash"
    page.deleteLater()


def test_the_dashboard_shows_them_and_its_cards_do_not_change(qapp, books) -> None:  # noqa: F811
    board = FinanceDashboardPage(books.dashboard, None)
    books.earn(MILLION, FEB)
    board.refresh(target_date=TODAY)
    cards = [card.value_label.text() for card in board.stats_grid._cards]
    books.move(300_000, FEB)
    board.refresh(target_date=TODAY)
    assert [card.value_label.text() for card in board.stats_grid._cards] == cards
    assert "Cash → Bank 300,000 ₫" in board.wallet_label.text()
    assert "Số dư dự kiến: Cash 700,000 ₫ · Bank 300,000 ₫." in board.wallet_label.text()
    with CurrentUserContext(CLERK):  # who may not see settlements
        board.refresh(target_date=TODAY)
    assert "Cash → Bank 300,000 ₫" in board.wallet_label.text()
    assert "Số dư dự kiến" not in board.wallet_label.text()
    books.close(DEC, 0, 0, opening_cash=0, opening_bank=0)  # January is still open
    board.refresh(target_date=TODAY)
    assert "Số dư dự kiến" not in board.wallet_label.text()
    board.deleteLater()
