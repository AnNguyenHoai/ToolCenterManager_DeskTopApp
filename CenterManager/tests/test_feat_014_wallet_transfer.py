"""FEAT-014 (Issue #104): money moved between the Cash and the Bank wallet."""
from __future__ import annotations

import csv
import io
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import Clock, reset_clock, set_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.wallet import Wallet
from centermanager.database.engine import create_engine_for_path
from centermanager.events.event_bus import EventBus
from centermanager.events.finance_events import FinanceDataChanged
from centermanager.models.audit_log import AuditLog
from centermanager.models.expense import Expense
from centermanager.models.income import Income
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.services.expense_service import ExpenseService
from centermanager.services.finance_dashboard_service import FinanceDashboardService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.financial_settlement_service import FinancialSettlementService
from centermanager.services.income_service import IncomeService
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.wallet_service import WalletService
from centermanager.services.wallet_transfer_service import (
    WalletTransferNotFoundError, WalletTransferService, WalletTransferValidationError,
)

DEC, JAN, FEB = date(2025, 12, 1), date(2026, 1, 1), date(2026, 2, 1)
TODAY = date(2026, 2, 20)
MILLION = Decimal("1000000")


def _user(name: str, *permissions: str, admin: bool = False):
    return SimpleNamespace(
        id=None, username=name, full_name=name.title(), is_admin=admin, is_active=True,
        role=SimpleNamespace(name="admin" if admin else name),
        has_permission=lambda wanted: admin or wanted in permissions, permissions=set(permissions),
    )


ADMIN = _user(
    "admin", "finance.view", "finance.period.manage", "finance.settlement.view",
    "finance.settlement.create", "finance.settlement.update", "finance.expense.create",
    "finance.expense.delete", admin=True,
)
CLERK = _user("clerk", "finance.view", "finance.expense.create", "finance.expense.delete")


class Books:
    """The real services on one database; today is 20/02/2026."""

    def __init__(self, factory) -> None:
        self.factory = factory
        self.events = []
        bus = EventBus()
        bus.register(FinanceDataChanged, self.events.append)
        self.wallet = WalletService(factory)
        self.transfers = WalletTransferService(factory, event_bus=bus, wallet_service=self.wallet)
        self.settlements = FinancialSettlementService(factory)
        self.periods = FinancePeriodService(factory)
        self.dashboard = FinanceDashboardService(
            IncomeService(factory, None, None, None, None), ExpenseService(factory, None, None),
            None, self.periods, wallet_service=self.wallet,
        )

    def earn(self, amount, day: date, method: str = "CASH") -> None:
        with self.factory.begin() as db:
            db.add(Income(
                amount=amount, income_type="Other", payment_method=method, payment_date=day,
                finance_period_start=self.periods.resolve_period(day).period_start,
                status="ACTIVE",
            ))

    def spend(self, amount, day: date, method: str = "BANK") -> None:
        with self.factory.begin() as db:
            db.add(Expense(amount=amount, category="Water", description="Water",
                           payment_method=method, payment_date=day, status="Completed"))

    def move(self, amount, day: date = TODAY, source="CASH", target="BANK", **more):
        return self.transfers.create_transfer(day, source, target, amount, **more)

    def close(self, day: date, cash, bank, **opening):
        return self.settlements.confirm(
            target_date=day, actual_closing_cash=cash, actual_closing_bank=bank,
            comment="Counted", **opening)

    def month(self, day: date = FEB):
        period = self.periods.resolve_period(day)
        return self.wallet.get_period_summary(
            period_start=period.period_start, period_end=period.period_end,
            opening_cash=0, opening_bank=0)

    def board(self, day: date = TODAY) -> dict:
        return self.dashboard.get_dashboard_data(target_date=day)

    def rows(self) -> list[tuple]:
        with self.factory() as db:
            return [(row.transfer_date, row.from_wallet, row.to_wallet, row.amount, row.status)
                    for row in db.query(WalletTransfer).order_by(WalletTransfer.id)]

    def audit(self) -> list[AuditLog]:
        with self.factory() as db:
            return db.query(AuditLog).filter(
                AuditLog.entity_type == "WalletTransfer").order_by(AuditLog.id).all()


@pytest.fixture
def books(test_db_path):
    engine = create_engine_for_path(test_db_path)
    set_clock(Clock(now_fn=lambda: datetime(2026, 2, 20, 9, 30), today_fn=lambda: TODAY))
    with CurrentUserContext(ADMIN):
        books = Books(sessionmaker(bind=engine))
        books.periods.configure(1, DEC)
        yield books
    reset_clock()
    engine.dispose()


# --- Balances change, income, expense and profit do not ----------------------------------


@pytest.mark.parametrize("source, target", [("CASH", "BANK"), ("BANK", "CASH")])
def test_a_transfer_moves_money_and_keeps_every_total(books, source, target) -> None:
    books.earn(10 * MILLION, FEB)
    books.spend(MILLION, FEB)
    before, board = books.month(), books.board()

    books.move(Decimal("2500000.50"), source=source, target=target)

    after = books.month()
    moved = Decimal("2500000.50")
    assert after.for_wallet(Wallet(source)).expected_closing == (
        before.for_wallet(Wallet(source)).expected_closing - moved)
    assert after.for_wallet(Wallet(target)).expected_closing == (
        before.for_wallet(Wallet(target)).expected_closing + moved)
    assert after.for_wallet(Wallet(target)).movement == (
        before.for_wallet(Wallet(target)).movement + moved)
    assert after.cash.expected_closing + after.bank.expected_closing == (
        before.cash.expected_closing + before.bank.expected_closing)
    for total in ("realized_income_total", "realized_expense_total", "net_realized_cashflow"):
        assert getattr(after, total) == getattr(before, total)

    now = books.board()
    changed = {name for name in now if now[name] != board[name]}
    # Rows are other objects after each read; only the wallets have really changed.
    assert changed - {"recent_income", "recent_expense"} == {"wallet_position"}
    assert now["net_cash_flow"] == 9 * MILLION


def test_the_dashboard_and_the_settlement_show_the_same_balances(books) -> None:
    books.earn(10 * MILLION, JAN)
    books.move(3 * MILLION, JAN)
    january = books.settlements.get_preview(JAN)
    assert (january["transfer_in_cash"], january["transfer_out_cash"]) == (0, 3 * MILLION)
    assert (january["transfer_in_bank"], january["transfer_out_bank"]) == (3 * MILLION, 0)
    assert (january["income_cash"], january["income_bank"]) == (10 * MILLION, 0)
    assert (january["expected_closing_cash"], january["expected_closing_bank"]) == (
        7 * MILLION, 3 * MILLION)

    # The next period opens with the money counted, not with the expected balance.
    books.close(JAN, 6 * MILLION, 3 * MILLION)
    books.move(MILLION, FEB, "BANK", "CASH")
    february = books.settlements.get_preview(FEB)
    assert (february["opening_cash"], february["opening_bank"]) == (6 * MILLION, 3 * MILLION)
    position = books.board()["wallet_position"]
    assert position == {
        "Cash": {"transfer_in": MILLION, "transfer_out": 0,
                 "expected": february["expected_closing_cash"]},
        "Bank": {"transfer_in": 0, "transfer_out": MILLION,
                 "expected": february["expected_closing_bank"]},
    }
    assert february["expected_closing_cash"] == 7 * MILLION


def test_a_period_whose_opening_is_unknown_takes_transfers_and_stays_unknown(books) -> None:
    books.close(DEC, 0, 0)  # and January is still open
    books.move(MILLION, FEB)
    shown = books.settlements.get_preview(FEB)
    assert shown["carry_state"] == "WAITING" and shown["transfer_out_cash"] == MILLION
    assert shown["expected_closing_cash"] is None and shown["expected_closing_bank"] is None
    assert books.transfers.get_expected_balance("CASH", FEB) is None
    assert books.board()["wallet_position"]["Cash"] == {
        "transfer_in": 0, "transfer_out": MILLION, "expected": None}


def test_the_expected_balance_is_only_for_those_who_see_settlements(books) -> None:
    books.earn(5 * MILLION, FEB)
    books.move(MILLION)
    assert books.transfers.get_expected_balance("CASH", TODAY) == 4 * MILLION
    assert books.transfers.get_expected_balance("BANK", TODAY) == MILLION
    with CurrentUserContext(CLERK):
        assert books.transfers.get_expected_balance("CASH", TODAY) is None
        position = books.board()["wallet_position"]
        assert position["Cash"]["expected"] is None
        assert position["Cash"]["transfer_out"] == MILLION


# --- Recording ---------------------------------------------------------------------------


def test_a_negative_balance_is_no_obstacle(books) -> None:
    books.move(MILLION)
    assert books.transfers.get_expected_balance("CASH", TODAY) == -MILLION


@pytest.mark.parametrize("change, message", [
    ({"target": "CASH"}, "phải khác nhau"),
    ({"target": "PERSONAL"}, "CASH hoặc BANK"),
    ({"source": "Bank Transfer"}, "CASH hoặc BANK"),
    ({"source": None}, "CASH hoặc BANK"),
    ({"amount": Decimal("0")}, "lớn hơn 0"),
    ({"amount": Decimal("-1")}, "lớn hơn 0"),
    ({"amount": Decimal("NaN")}, "lớn hơn 0"),
    ({"amount": Decimal("0.001")}, "2 chữ số"),
    ({"amount": Decimal("1E+20")}, "quá lớn"),
    ({"amount": 0.1}, "chính xác"),
    ({"amount": "much"}, "không hợp lệ"),
    ({"day": date(2026, 2, 21)}, "tương lai"),
    ({"day": None}, "ngày chuyển"),
    ({"day": date(2025, 11, 30)}, "Chưa cấu hình kỳ"),
    ({"idempotency_key": " "}, "Mã lần gửi"),
    ({"idempotency_key": "k" * 121}, "Mã lần gửi"),
])
def test_what_is_not_a_transfer_is_refused(books, change, message) -> None:
    with pytest.raises(WalletTransferValidationError, match=message):
        books.move(**{"amount": MILLION, **change})
    assert books.rows() == [] and books.audit() == [] and books.events == []


def test_a_transfer_is_recorded_with_who_and_audited(books) -> None:
    row = books.move(MILLION, note="  Slip 12 ")
    assert (row.note, row.created_by, row.status) == ("Slip 12", "Admin", "ACTIVE")
    (entry,) = books.audit()
    assert (entry.action, entry.entity_id) == ("CREATE", str(row.id))
    assert "1000000" in str(entry.details) and "Slip 12" in str(entry.details)
    assert [(e.entity, e.action, e.entity_id) for e in books.events] == [
        ("wallet_transfer", "created", row.id)]


def test_the_same_command_sent_again_is_recorded_once(books) -> None:
    first = books.move(MILLION, note="Slip 12", idempotency_key="form-1")
    assert books.move(Decimal("1000000.00"), note="Slip 12 ",
                      idempotency_key="form-1").id == first.id
    assert len(books.rows()) == len(books.audit()) == len(books.events) == 1

    for other in ({"amount": 2 * MILLION}, {"note": None}, {"day": FEB},
                  {"source": "BANK", "target": "CASH"}):
        with pytest.raises(WalletTransferValidationError, match="nội dung khác"):
            books.move(**{"amount": MILLION, "note": "Slip 12", "idempotency_key": "form-1",
                          **other})
    books.transfers.void_transfer(first.id, "Wrong day")
    with pytest.raises(WalletTransferValidationError, match="đã bị hủy"):
        books.move(MILLION, note="Slip 12", idempotency_key="form-1")
    assert len(books.rows()) == 1


def test_the_same_command_is_answered_also_after_its_period_was_closed(books) -> None:
    first = books.move(MILLION, JAN, idempotency_key="form-1")
    books.close(JAN, 0, MILLION)
    assert books.move(MILLION, JAN, idempotency_key="form-1").id == first.id


def test_the_table_itself_refuses_impossible_rows(books) -> None:
    good = books.move(MILLION)
    for column, value in (("amount", 0), ("to_wallet", "CASH"), ("from_wallet", "PERSONAL"),
                          ("status", "DELETED")):
        with pytest.raises(IntegrityError), books.factory.begin() as db:
            db.execute(text(f"UPDATE wallet_transfers SET {column} = :value WHERE id = :id"),
                       {"value": value, "id": good.id})


# --- Cancelling ----------------------------------------------------------------------------


def test_cancelling_needs_a_reason_and_keeps_the_row(books) -> None:
    books.earn(5 * MILLION, FEB)
    row = books.move(MILLION)
    for reason in ("", "   ", None):
        with pytest.raises(WalletTransferValidationError, match="lý do"):
            books.transfers.void_transfer(row.id, reason)

    voided = books.transfers.void_transfer(row.id, " Wrong amount ")
    assert (voided.status, voided.void_reason, voided.voided_by, voided.voided_at) == (
        "VOIDED", "Wrong amount", "Admin", datetime(2026, 2, 20, 9, 30))
    assert books.month().cash.expected_closing == 5 * MILLION
    assert books.month().bank.transfer_in == 0
    assert [entry.action for entry in books.audit()] == ["CREATE", "VOID"]
    assert "Wrong amount" in str(books.audit()[1].details)
    assert books.events[-1].action == "voided"

    with pytest.raises(WalletTransferValidationError, match="đã bị hủy"):
        books.transfers.void_transfer(row.id, "Again")
    with pytest.raises(WalletTransferNotFoundError):
        books.transfers.void_transfer(row.id + 1, "Missing")
    assert len(books.audit()) == 2


def test_there_is_no_edit_and_no_delete() -> None:
    public = {name for name in vars(WalletTransferService) if not name.startswith("_")}
    assert public == {
        "create_transfer", "void_transfer", "list_transfers", "sum_by_direction",
        "get_expected_balance", "export_transfers_csv_text", "export_transfers_csv",
    }


# --- Closed periods ------------------------------------------------------------------------


def test_a_closed_period_takes_no_transfer_and_no_cancelling(books) -> None:
    books.earn(5 * MILLION, JAN)
    row = books.move(MILLION, JAN)
    closed = books.close(JAN, 4 * MILLION, MILLION)
    assert (closed.transfer_out_cash, closed.transfer_in_bank) == (MILLION, MILLION)
    assert (closed.transfer_in_cash, closed.transfer_out_bank) == (0, 0)
    assert closed.difference_cash == closed.difference_bank == 0

    with pytest.raises(WalletTransferValidationError, match="closed"):
        books.move(MILLION, date(2026, 1, 31))
    with pytest.raises(WalletTransferValidationError, match="closed"):
        books.transfers.void_transfer(row.id, "Too late")
    assert [status for *_, status in books.rows()] == ["ACTIVE"]
    shown = books.settlements.get_preview(JAN)
    assert shown["status"] == "CONFIRMED" and shown["transfer_out_cash"] == MILLION

    books.settlements.reopen(target_date=JAN, reason="Late slip")
    books.transfers.void_transfer(row.id, "Never happened")
    assert books.settlements.get_preview(JAN)["expected_closing_cash"] == 5 * MILLION


def test_the_closing_is_audited_with_the_transfers(books) -> None:
    books.move(MILLION, JAN)
    books.close(JAN, -MILLION, MILLION)
    with books.factory() as db:
        (entry,) = db.query(AuditLog).filter(AuditLog.action == "CONFIRM").all()
    assert "transfer_out_cash" in str(entry.details)


def test_a_draft_follows_the_transfers(books) -> None:
    books.settlements.save_draft(target_date=JAN)
    books.move(MILLION, JAN)
    assert books.settlements.get_preview(JAN)["transfer_out_cash"] == MILLION


# --- Reading -------------------------------------------------------------------------------


def test_the_list_the_totals_and_the_csv(books, tmp_path) -> None:
    first = books.move(MILLION, FEB, note="=1+1")
    second = books.move(Decimal("0.50"), TODAY, "BANK", "CASH")
    voided = books.move(9 * MILLION, TODAY)
    books.transfers.void_transfer(voided.id, "+wrong")
    january = books.move(3 * MILLION, JAN)
    month = {"date_from": FEB, "date_to": date(2026, 2, 28)}

    def ids(**filters) -> list[int]:
        return [row.id for row in books.transfers.list_transfers(**filters)[0]]

    assert ids(**month) == [second.id, first.id]
    assert ids(**month, status=None) == [voided.id, second.id, first.id]
    assert ids(**month, status="VOIDED") == [voided.id]
    assert ids(status=None, sort_by="amount", ascending=True) == [
        second.id, first.id, january.id, voided.id]
    assert books.transfers.list_transfers(status=None, page=2, per_page=3)[1] == 4
    assert ids(status=None, page=2, per_page=3) == [january.id]
    assert books.transfers.sum_by_direction(FEB, date(2026, 2, 28)) == {
        "BANK": MILLION, "CASH": Decimal("0.50")}
    with pytest.raises(WalletTransferValidationError):
        books.transfers.list_transfers(status="GONE")

    path = tmp_path / "transfers.csv"
    assert books.transfers.export_transfers_csv(str(path), **month, status=None) == 3
    rows = list(csv.DictReader(io.StringIO(path.read_bytes().decode("utf-8-sig"))))
    assert [row["Amount"] for row in rows] == ["9000000.00", "0.50", "1000000.00"]
    assert (rows[0]["Status"], rows[0]["Void Reason"]) == ("VOIDED", "'+wrong")
    assert (rows[2]["Note"], rows[2]["From Wallet"], rows[2]["To Wallet"]) == (
        "'=1+1", "CASH", "BANK")


@pytest.mark.parametrize("missing, call", [
    ("finance.expense.create", lambda s: s.create_transfer(TODAY, "CASH", "BANK", MILLION)),
    ("finance.expense.delete", lambda s: s.void_transfer(1, "Wrong")),
    ("finance.view", lambda s: s.list_transfers()),
    ("finance.view", lambda s: s.sum_by_direction(FEB, TODAY)),
    ("finance.view", lambda s: s.get_expected_balance("CASH", TODAY)),
    ("finance.view", lambda s: s.export_transfers_csv_text()),
])
def test_each_call_needs_its_permission(books, missing, call) -> None:
    books.move(MILLION)
    others = CLERK.permissions - {missing}
    with CurrentUserContext(_user("helper", *others)), pytest.raises(PermissionDeniedError):
        call(books.transfers)
    assert [status for *_, status in books.rows()] == ["ACTIVE"]
