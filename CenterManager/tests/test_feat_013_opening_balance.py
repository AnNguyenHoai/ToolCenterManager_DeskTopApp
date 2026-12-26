"""FEAT-013 (Issue #103, D-025): periods open with the money counted in the one before."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import Clock, reset_clock, set_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.engine import create_engine_for_path
from centermanager.models.audit_log import AuditLog
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.services.expense_service import ExpenseService
from centermanager.services.finance_dashboard_service import FinanceDashboardService
from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.financial_settlement_service import FinancialSettlementService
from centermanager.services.income_service import IncomeService
from centermanager.services.wallet_service import WalletService

ADMIN = SimpleNamespace(
    id=None, username="admin", full_name="Admin", is_admin=True, is_active=True,
    role=SimpleNamespace(name="admin"),
    has_permission=lambda _name: True,
    permissions={
        "finance.view", "finance.period.view", "finance.period.manage",
        "finance.settlement.view", "finance.settlement.create", "finance.settlement.update",
    },
)
ONLY_FINANCE_VIEW = SimpleNamespace(
    id=None, username="viewer", is_admin=False, is_active=True,
    role=SimpleNamespace(name="viewer"), permissions={"finance.view"},
)
JAN, FEB, MAR, APR = (date(2026, month, 1) for month in (1, 2, 3, 4))
MILLION = Decimal("1000000")


class Books:
    """The real services on one database, with a clock the test sets."""

    def __init__(self, factory) -> None:
        self.factory = factory
        self.settlements = FinancialSettlementService(factory)
        self.periods = FinancePeriodService(factory)
        self.wallet = WalletService(factory)
        self.diagnostics = FinanceDiagnosticsService(factory)
        self.dashboard = FinanceDashboardService(
            IncomeService(factory, None, None, None, None), ExpenseService(factory, None, None),
            None, self.periods, wallet_service=self.wallet,
        )
        self.on(date(2026, 6, 15))

    def on(self, day: date) -> None:
        set_clock(Clock(now_fn=lambda: datetime(day.year, day.month, day.day, 9),
                        today_fn=lambda: day))

    def earn(self, amount, day: date, method: str = "CASH") -> None:
        with self.factory.begin() as db:
            db.add(Income(
                amount=amount, income_type="Other", payment_method=method, payment_date=day,
                finance_period_start=self.periods.resolve_period(day).period_start,
                status="ACTIVE",
            ))

    def close(self, day: date, cash, bank=0, **opening) -> FinancialSettlement:
        return self.settlements.confirm(
            target_date=day, actual_closing_cash=cash, actual_closing_bank=bank,
            comment="Counted", **opening,
        )

    def reopen(self, day: date) -> FinancialSettlement:
        return self.settlements.reopen(target_date=day, reason="Late invoice")

    def preview(self, day: date) -> dict:
        return self.settlements.get_preview(day)

    def opening(self, day: date) -> tuple:
        shown = self.preview(day)
        return shown["carry_state"], shown["opening_cash"], shown["opening_bank"]

    def rows(self) -> list[tuple]:
        with self.factory() as db:
            return [
                (row.finance_period_start, row.finance_period_end, row.status, row.opening_cash,
                 row.opening_bank, row.actual_closing_cash, row.actual_closing_bank)
                for row in db.query(FinancialSettlement).order_by(
                    FinancialSettlement.finance_period_start)
            ]

    def store(self, start: date, end: date, status: str = "CONFIRMED", **amounts) -> int:
        """A row as an older version of the app left it."""
        with self.factory.begin() as db:
            row = FinancialSettlement(
                finance_period_start=start, finance_period_end=end, status=status, **amounts)
            db.add(row)
            db.flush()
            return row.id

    def findings(self, rule: str | None = None):
        return self.diagnostics.get_findings(as_of_date=date(2026, 6, 15), rule_id=rule)


@pytest.fixture
def books(test_db_path):
    engine = create_engine_for_path(test_db_path)
    factory = sessionmaker(bind=engine)
    with CurrentUserContext(ADMIN):
        books = Books(factory)
        books.periods.configure(1, JAN)
        yield books
    reset_clock()
    engine.dispose()


# --- Rule 1: the actual closing balance of the period before -------------------------


def test_a_period_opens_with_the_counted_and_not_with_the_expected_balance(books) -> None:
    books.earn(10 * MILLION, JAN)
    january = books.close(JAN, 9 * MILLION, 250, opening_cash=0, opening_bank=0)
    assert january.expected_closing_cash == 10 * MILLION
    assert january.difference_cash == -MILLION

    books.earn(2 * MILLION, FEB)
    shown = books.preview(FEB)
    assert (shown["opening_cash"], shown["opening_bank"]) == (9 * MILLION, 250)
    assert shown["expected_closing_cash"] == 11 * MILLION
    assert shown["carry_state"] == "CARRIED"
    assert "01/01/2026 - 31/01/2026" in shown["carry_note"]

    # Not stated: the carried balance is saved.
    february = books.close(FEB, 11 * MILLION, 250)
    assert (february.opening_cash, february.opening_bank) == (9 * MILLION, 250)
    assert february.difference_cash == february.difference_bank == 0


@pytest.mark.parametrize("wallet", ["opening_cash", "opening_bank"])
@pytest.mark.parametrize("method", ["save_draft", "confirm"])
def test_another_opening_balance_is_refused_and_nothing_is_saved(books, method, wallet) -> None:
    books.close(JAN, 9 * MILLION, 250)
    before = books.rows()
    stated = {"opening_cash": 9 * MILLION, "opening_bank": Decimal("250"), wallet: 0}
    counted = {"actual_closing_cash": 1, "actual_closing_bank": 1, "comment": "Counted"}
    with pytest.raises(ValueError, match="số thực tế cuối kỳ trước: Cash 9,000,000 ₫, Bank 250 ₫"):
        getattr(books.settlements, method)(target_date=FEB, **stated, **counted)
    assert books.rows() == before

    stated = {"opening_cash": 9 * MILLION, "opening_bank": 250}
    assert getattr(books.settlements, method)(target_date=FEB, **stated, **counted).id


# --- Rule 2: the period that ends the day before, whatever its length -----------------


def test_the_length_of_the_periods_changes_in_between(books) -> None:
    books.periods.configure(3, FEB)
    books.close(JAN, 5 * MILLION)
    assert books.preview(MAR)["period_end"] == date(2026, 4, 30)
    assert books.opening(MAR) == ("CARRIED", 5 * MILLION, 0)
    books.close(MAR, 6 * MILLION)
    assert books.opening(date(2026, 5, 2)) == ("CARRIED", 6 * MILLION, 0)


def test_a_period_cut_short_by_a_new_configuration_is_the_one_before(books) -> None:
    books.periods.configure(1, date(2026, 2, 10))
    books.close(JAN, 5 * MILLION)
    short = books.close(FEB, 6 * MILLION)
    assert short.finance_period_end == date(2026, 2, 9)
    assert books.opening(date(2026, 2, 10)) == ("CARRIED", 6 * MILLION, 0)


def test_a_period_without_any_entry_passes_the_balance_on(books) -> None:
    books.close(JAN, 5 * MILLION, 7)
    february = books.close(FEB, 5 * MILLION, 7)
    assert (february.income_cash, february.expense_cash, february.difference_cash) == (0, 0, 0)
    assert books.opening(MAR) == ("CARRIED", 5 * MILLION, 7)


# --- Rule 3: the first closed period ----------------------------------------------------


def test_the_first_period_is_entered_by_hand(books) -> None:
    assert books.opening(MAR) == ("MANUAL", 0, 0)
    books.settlements.save_draft(target_date=MAR, opening_cash=MILLION, opening_bank=5)
    assert books.opening(MAR) == ("MANUAL", MILLION, 5)
    march = books.close(MAR, 3 * MILLION, 5, opening_cash=3 * MILLION, opening_bank=5)
    assert march.opening_cash == 3 * MILLION
    assert books.opening(APR) == ("CARRIED", 3 * MILLION, 5)


# --- Rule 4: the period before is still open ---------------------------------------------


def test_without_the_period_before_a_draft_is_kept_and_nothing_is_closed(books) -> None:
    books.close(JAN, 5 * MILLION)
    books.earn(MILLION, MAR)
    shown = books.preview(MAR)
    assert shown["carry_state"] == "WAITING"
    for name in ("opening_cash", "opening_bank", "expected_closing_cash", "difference_cash"):
        assert shown[name] is None, name
    assert shown["income_cash"] == MILLION
    assert shown["carry_note"] == "Chưa có, cần chốt kỳ 01/02/2026 - 28/02/2026."

    books.settlements.save_draft(target_date=MAR, actual_closing_cash=6 * MILLION, comment="Mine")
    shown = books.preview(MAR)
    assert (shown["actual_closing_cash"], shown["comment"]) == (6 * MILLION, "Mine")
    assert shown["opening_cash"] is None and shown["difference_cash"] is None

    before = books.rows()
    with pytest.raises(ValueError, match="cần chốt kỳ 01/02/2026 - 28/02/2026"):
        books.close(MAR, 6 * MILLION)
    for stated in (0, 5 * MILLION):
        with pytest.raises(ValueError, match="Chưa nhập được số dư đầu kỳ"):
            books.settlements.save_draft(target_date=MAR, opening_cash=stated)
    assert books.rows() == before

    books.close(FEB, 5 * MILLION)
    shown = books.preview(MAR)
    assert (shown["opening_cash"], shown["difference_cash"]) == (5 * MILLION, 0)
    assert "Đã thay" not in shown["carry_note"], "nobody had entered a balance"


def test_a_period_is_not_closed_while_the_one_before_is_open(books) -> None:
    books.close(JAN, 5 * MILLION)
    with pytest.raises(ValueError, match="cần chốt kỳ 01/02/2026 - 28/02/2026"):
        books.close(MAR, 6 * MILLION)
    assert len(books.rows()) == 1


# --- Rule 5: only a period that has ended ---------------------------------------------------


def test_a_period_is_closed_only_after_its_last_day(books) -> None:
    for today in (date(2026, 1, 26), date(2026, 1, 31)):
        books.on(today)
        with pytest.raises(ValueError, match="Chỉ chốt được sau ngày cuối kỳ 31/01/2026"):
            books.close(JAN, 1)
        assert "31/01/2026" in books.preview(JAN)["confirm_obstacle"]
        assert books.settlements.save_draft(target_date=JAN, opening_cash=1).status == "DRAFT"
    books.on(FEB)
    assert books.preview(JAN)["confirm_obstacle"] == ""
    assert books.close(JAN, 1).is_confirmed


# --- Rule 6: closed in order, reopened in the reverse order ------------------------------------


def test_only_the_last_closed_period_is_reopened(books) -> None:
    for month, cash in ((JAN, 1), (FEB, 2), (MAR, 3)):
        books.close(month, cash)
    before = books.rows()
    for month in (JAN, FEB):
        with pytest.raises(ValueError, match="kỳ đã chốt gần nhất. Mở lại kỳ 01/03/2026"):
            books.reopen(month)
        assert "01/03/2026 - 31/03/2026" in books.preview(month)["reopen_obstacle"]
    assert books.rows() == before

    for month in (MAR, FEB, JAN):
        assert books.preview(month)["reopen_obstacle"] == ""
        books.reopen(month)
    assert {row[2] for row in books.rows()} == {"DRAFT"}


def test_a_period_is_not_closed_behind_a_closed_one(books) -> None:
    books.close(FEB, 2)
    with pytest.raises(ValueError, match="kỳ sau đã chốt"):
        books.close(JAN, 1)
    assert "01/02/2026 - 28/02/2026" in books.preview(JAN)["confirm_obstacle"]
    books.reopen(FEB)
    books.close(JAN, 1)
    assert books.opening(FEB) == ("CARRIED", 1, 0)


# --- Rule 7: what is closed stays, what does not fit is listed ------------------------------------


def test_a_corrected_period_changes_the_draft_and_says_what_it_replaced(books) -> None:
    books.settlements.save_draft(target_date=FEB, opening_cash=5 * MILLION)
    books.close(JAN, 9 * MILLION, 3)
    shown = books.preview(FEB)
    assert (shown["opening_cash"], shown["opening_bank"]) == (9 * MILLION, 3)
    assert "Đã thay số trong bản nháp: Cash 5,000,000 ₫ → 9,000,000 ₫." in shown["carry_note"]
    assert "Bank" not in shown["carry_note"], "zero was the default, nobody entered it"

    books.settlements.save_draft(target_date=FEB, opening_cash=9 * MILLION, opening_bank=3)
    assert "Đã thay" not in books.preview(FEB)["carry_note"]

    books.reopen(JAN)
    books.close(JAN, 8 * MILLION, 3)
    assert "9,000,000 ₫ → 8,000,000 ₫" in books.preview(FEB)["carry_note"]


def test_closed_periods_that_do_not_fit_are_shown_as_they_are_and_listed(books) -> None:
    def stored(month: date, opening, actual) -> int:
        end = books.periods.resolve_period(month).period_end
        return books.store(month, end, opening_cash=opening, actual_closing_cash=actual,
                           actual_closing_bank=0)

    stored(JAN, 0, 9 * MILLION)
    february = stored(FEB, 5 * MILLION, 5 * MILLION)
    april = stored(APR, 5 * MILLION, 5 * MILLION)
    stored(date(2026, 5, 1), 5 * MILLION, MILLION)
    books.store(date(2026, 6, 1), date(2026, 6, 30), "DRAFT", opening_cash=77)

    assert books.opening(FEB) == ("CONFIRMED", 5 * MILLION, 0)
    before = books.rows()
    (differs,), (gap,) = books.findings("D15").findings, books.findings("D16").findings
    assert (differs.entity_type, differs.entity_id) == ("FinancialSettlement", february)
    assert "01/02/2026 - 28/02/2026" in differs.evidence and "(Cash)" in differs.evidence
    assert gap.entity_id == april and "01/02/2026 - 28/02/2026" in gap.evidence
    everything = books.findings()
    assert everything.counts_by_rule["D15"] == everything.counts_by_rule["D16"] == 1
    assert [item.entity_id for item in everything.findings] == [february, april]
    # Reading needs only finance.view, so no balance is told.
    assert all("000" not in item.evidence and item.observed_amount is None
               for item in everything.findings)
    export = books.diagnostics.export_findings_csv(as_of_date=date(2026, 6, 15))
    assert [row["rule_id"] for row in csv.DictReader(io.StringIO(export.csv_text))] == [
        "D15", "D16"]
    assert books.rows() == before


def test_periods_closed_in_order_have_no_finding(books) -> None:
    for month, cash in ((FEB, 1), (MAR, 22), (APR, 333)):
        books.close(month, cash)
    assert books.findings().total_count == 0


def test_the_configuration_does_not_move_a_closed_period(books) -> None:
    books.close(JAN, 1)
    books.close(FEB, 2)
    before = books.rows()
    for change in (
        lambda: books.periods.configure(1, date(2026, 1, 15)),
        lambda: books.periods.configure(2, date(2026, 2, 10)),
        lambda: books.periods.deactivate(1, date(2026, 2, 20)),
    ):
        with pytest.raises(ValueError, match="đã chốt"):
            change()
    assert len(books.periods.list_period_configurations()) == 1
    assert books.periods.list_period_configurations()[0].effective_to is None
    books.periods.configure(2, MAR)
    assert books.preview(MAR)["period_end"] == date(2026, 4, 30)
    assert books.opening(MAR) == ("CARRIED", 2, 0)
    assert books.rows() == before


def test_days_without_a_period_are_named(books) -> None:
    books.close(JAN, 4)
    books.periods.deactivate(1, date(2026, 1, 31))
    books.periods.configure(1, MAR)
    note = books.preview(MAR)["carry_note"]
    assert "28/02/2026 không thuộc đúng một kỳ nào" in note and "cấu hình kỳ" in note
    books.periods.configure(1, FEB)
    books.close(FEB, 4)
    assert books.opening(MAR) == ("CARRIED", 4, 0)


def test_a_period_closed_with_another_last_day_is_closed_again(books) -> None:
    """Older versions let the configuration change below a closed period."""
    books.store(JAN, date(2026, 1, 20), actual_closing_cash=4, actual_closing_bank=0)
    assert "cần mở lại rồi chốt lại kỳ 01/01/2026 - 31/01/2026" in books.preview(FEB)["carry_note"]
    books.reopen(JAN)
    books.close(JAN, 4)
    assert books.opening(FEB) == ("CARRIED", 4, 0)


def test_the_audit_log_names_the_opening_balance(books) -> None:
    books.close(JAN, 4)
    books.close(FEB, 4)
    with books.factory() as db:
        details = [str(row.details) for row in db.query(AuditLog).filter_by(action="CONFIRM")]
    assert len(details) == 2 and "MANUAL" in details[0] and "CARRIED" in details[1]
    assert "4.00" in details[1]


# --- One opening balance on every page ----------------------------------------------------------


@pytest.mark.parametrize("state", ["MANUAL", "CARRIED", "WAITING", "CONFIRMED"])
def test_dashboard_and_wallet_open_as_the_settlement_does(books, state) -> None:
    books.earn(10, MAR)
    if state == "MANUAL":
        books.settlements.save_draft(target_date=MAR, opening_cash=8, opening_bank=9)
    else:
        books.close(JAN, 8, 9)
        if state != "WAITING":
            books.close(FEB, 6, 7)
        if state == "CONFIRMED":
            books.close(MAR, 16, 7)
    shown = books.preview(MAR)
    assert shown["carry_state"] == state

    wallet = books.wallet.get_period_summary(period_start=MAR, period_end=date(2026, 3, 31))
    board = books.dashboard.get_dashboard_data(
        target_date=MAR, period_start=MAR, period_end=date(2026, 3, 31), period_configured=True,
    )["opening_balance"]
    expected = shown["opening_cash"], shown["opening_bank"]
    assert (wallet.cash.opening_balance, wallet.bank.opening_balance) == expected
    assert (board["Cash"], board["Bank"]) == expected
    assert wallet.cash.expected_closing == shown["expected_closing_cash"]
    assert board["note"] in shown["carry_note"] or state == "CONFIRMED"


def test_the_dashboard_hides_the_balance_from_those_who_may_not_see_settlements(books) -> None:
    books.close(JAN, 8)
    with CurrentUserContext(ONLY_FINANCE_VIEW):
        assert books.dashboard.get_dashboard_data(target_date=FEB)["opening_balance"] is None


# --- The page ------------------------------------------------------------------------------------


@pytest.fixture
def page(books, monkeypatch, qapp):
    from centermanager.ui.finance_workspace import financial_settlement_page as module

    asked = []
    monkeypatch.setattr(module.QMessageBox, "question", lambda *args: (
        asked.append(args[2]), module.QMessageBox.StandardButton.Yes)[1])
    messages = []
    page = module.FinancialSettlementPage(
        books.settlements, SimpleNamespace(notify=lambda text, _level: messages.append(text)))
    page.messages = messages
    page.set_write_enabled(True)
    page.settlement_changed.connect(page.refresh)
    yield page
    page.deleteLater()


def test_the_page_offers_only_what_can_be_done(books, page) -> None:
    page.refresh(target_date=JAN)
    assert page.opening_cash.isEnabled() and page.confirm_btn.isEnabled()
    assert page.opening_note.isHidden() and page.obstacle_note.isHidden()

    page.opening_cash.setText("1000")
    page.actual_cash.setText("9000000")
    page.actual_bank.setText("0")
    page.comment_edit.setPlainText("Counted")
    page.confirm_btn.click()
    assert page.messages == [] and page.status_label.text() == "CONFIRMED"

    page.refresh(target_date=MAR)
    assert page.opening_cash.placeholderText() == "Chưa có"
    assert page.opening_cash.text() == "" and page.expected_cash.text() == "-"
    assert "cần chốt kỳ 01/02/2026 - 28/02/2026" in page.opening_note.text()
    assert not page.opening_cash.isEnabled() and not page.confirm_btn.isEnabled()
    page.actual_cash.setText("5")
    assert page.has_unsaved_input() and page.difference_cash.text() == "-"
    page.save_btn.click()
    assert page.messages == [] and page.actual_cash.text() == "5 ₫"

    page.refresh(target_date=FEB)
    assert page.opening_cash.text() == "9,000,000 ₫" and not page.opening_cash.isEnabled()
    assert not page.has_unsaved_input()
    page.actual_cash.setText("9000001")
    assert page.difference_cash.text() == "1 ₫"
    page.actual_bank.setText("0")
    page.comment_edit.setPlainText("Counted")
    page.confirm_btn.click()
    assert page.messages == [] and page.status_label.text() == "CONFIRMED"

    page.refresh(target_date=JAN)
    assert not page.reopen_btn.isEnabled() and "01/02/2026" in page.obstacle_note.text()
    books.on(date(2026, 6, 15))
    page.refresh(target_date=date(2026, 6, 1))
    assert not page.confirm_btn.isEnabled() and "30/06/2026" in page.obstacle_note.text()


def test_the_page_does_not_save_a_balance_that_has_changed_meanwhile(books, page) -> None:
    books.close(JAN, 9)
    page.refresh(target_date=FEB)
    books.reopen(JAN)
    books.close(JAN, 8)
    before = books.rows()
    page.actual_cash.setText("5")
    page.save_btn.click()
    assert "Cash 8 ₫" in page.messages[0] and page.actual_cash.text() == "5"
    assert books.rows() == before
