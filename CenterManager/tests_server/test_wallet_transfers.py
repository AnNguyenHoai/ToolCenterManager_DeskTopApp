"""Issue #104 (FEAT-014) over real RPC: transfers between the wallets, and their migration.

Who may record and cancel them is ALLOWED_ROLES in test_rpc_writes.py; closing at the same
time is in test_concurrent_finance.py.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select, text

from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import decode_exception
from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_postgres_migrations import ROOT, _empty_database
from test_rpc_reads import LESSON_MONTH, TODAY

CREATE = "WalletTransferService.create_transfer"
VOID = "WalletTransferService.void_transfer"
READS = {
    "WalletTransferService.list_transfers": (),
    "WalletTransferService.sum_by_direction": (LESSON_MONTH, TODAY),
    "WalletTransferService.get_expected_balance": ("CASH", TODAY),
    "WalletTransferService.export_transfers_csv_text": (),
}
PREVIEW = "FinancialSettlementService.get_preview"
AMOUNT = Decimal("300000.50")


@pytest.mark.parametrize("role", ("reception", "teacher"))
def test_reception_and_teachers_are_refused(env, role) -> None:  # noqa: F811
    env.rpc(role, "WalletTransferService.list_transfers")  # signs in
    before = env.database.fingerprint()
    calls = {
        **READS, CREATE: (TODAY, "CASH", "BANK", AMOUNT),
        VOID: (env.ids.wallet_transfer, "Entered twice"),
    }
    for name, args in calls.items():
        response = env.rpc(role, name, *args)
        assert response.status_code == 403, (name, response.text)
        assert isinstance(decode_exception(response.json()["error"]), PermissionDeniedError)
    assert env.database.fingerprint() == before


def test_a_command_sent_again_after_a_lost_answer_is_recorded_once(env) -> None:  # noqa: F811
    first, again = (
        env.result("finance", CREATE, TODAY, "CASH", "BANK", AMOUNT, note="Slip 14",
                   idempotency_key="lost-answer")
        for _ in range(2)
    )
    assert again.id == first.id
    with env.factory() as db:
        assert db.scalar(select(func.count(WalletTransfer.id)).where(
            WalletTransfer.idempotency_key == "lost-answer")) == 1


def test_cancelling_again_after_a_lost_answer_changes_nothing(env) -> None:  # noqa: F811
    env.result("finance", VOID, env.ids.wallet_transfer, "Entered twice")
    before = env.database.fingerprint()
    response = env.rpc("finance", VOID, env.ids.wallet_transfer, "Entered twice")
    assert response.status_code == 422 and "đã bị hủy" in str(
        decode_exception(response.json()["error"]))
    assert env.database.fingerprint() == before


def test_the_expected_balances_follow_and_the_totals_do_not(env) -> None:  # noqa: F811
    day = env.ids.lesson_day
    before = env.result("finance", PREVIEW, target_date=day)
    env.result("finance", CREATE, day, "CASH", "BANK", AMOUNT)
    after = env.result("finance", PREVIEW, target_date=day)
    assert after["expected_closing_cash"] == before["expected_closing_cash"] - AMOUNT
    assert after["expected_closing_bank"] == before["expected_closing_bank"] + AMOUNT
    for name in ("income_cash", "income_bank", "expense_cash", "expense_bank"):
        assert after[name] == before[name]
    assert env.result("finance", "WalletTransferService.get_expected_balance", "CASH", day) == (
        after["expected_closing_cash"])
    # The lesson month is not closed, so nobody knows the balance of the next one.
    assert env.result(
        "finance", "WalletTransferService.get_expected_balance", "CASH", TODAY) is None
    # A date to come is refused although the caller never saw a form.
    response = env.rpc("finance", CREATE, TODAY + timedelta(days=1), "CASH", "BANK", AMOUNT)
    assert response.status_code == 422


# --- The migration --------------------------------------------------------------------------

OLD, NEW = "feat010_enrollment_manage", "feat014_wallet_transfers"


def test_the_migration_keeps_closed_periods_and_reads_them_as_zero(monkeypatch) -> None:
    config = Config(str(ROOT / "alembic_server.ini"))
    with _empty_database(monkeypatch) as engine:
        command.upgrade(config, OLD)
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO financial_settlements (finance_period_start, finance_period_end,"
                " opening_cash, opening_bank, income_cash, income_bank, expense_cash,"
                " expense_bank, expected_closing_cash, expected_closing_bank, status,"
                " created_at, updated_at) VALUES ('2026-01-01', '2026-01-31', 5, 0, 10, 0, 0, 0,"
                " 15, 0, 'CONFIRMED', now(), now())"
            ))
            connection.execute(text(
                "INSERT INTO finance_periods (id, duration_months, status, effective_from,"
                " created_at, updated_at) VALUES (1, 1, 'ACTIVE', '2026-01-01', now(), now())"
            ))
        command.upgrade(config, NEW)
        with engine.begin() as connection:
            assert tuple(connection.execute(text(
                "SELECT expected_closing_cash, transfer_in_cash, transfer_out_cash,"
                " transfer_in_bank, transfer_out_bank FROM financial_settlements"
            )).one()) == (15, 0, 0, 0, 0)
            connection.execute(text(
                "INSERT INTO wallet_transfers (transfer_date, finance_period_id, from_wallet,"
                " to_wallet, amount, status, created_at, updated_at)"
                " VALUES ('2026-02-01', 1, 'CASH', 'BANK', 1, 'ACTIVE', now(), now())"
            ))
        with pytest.raises(RuntimeError, match="cannot hold them"):
            command.downgrade(config, OLD)
        with engine.begin() as connection:
            connection.execute(text("DELETE FROM wallet_transfers"))
        command.downgrade(config, OLD)
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT to_regclass('wallet_transfers')")).scalar_one() is None
