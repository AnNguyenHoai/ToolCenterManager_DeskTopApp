"""Issue #105 (FEAT-017) over real RPC: the invoice label of income, and its migration.

Who may record income is ALLOWED_ROLES in test_rpc_writes.py.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import exc, text

from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import decode_exception
from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_postgres_migrations import ROOT, _empty_database
from test_rpc_reads import TODAY

CREATE = "IncomeService.create_income"
PREVIEW = "FinancialSettlementService.get_preview"
AMOUNT = Decimal("300000.50")
SPLIT = [f"income_{part}_{wallet}" for part in ("invoiced", "not_invoiced", "unclassified")
         for wallet in ("cash", "bank")]


def _older_calls(ids) -> dict:
    """What a version from before the label sends."""
    contract = {"student_id": ids.student, "class_id": ids.class_, "enrollment_id": ids.enrollment}
    return {
        CREATE: ((AMOUNT, "Other", "CASH", TODAY), {}),
        "IncomeService.create_tuition_payment_with_credit": ((), {
            **contract, "amount": AMOUNT, "payment_method": "BANK", "payment_date": TODAY,
            "credit_amount": Decimal("1"), "credit_reason": "Sibling"}),
        "TuitionAdjustmentService.refund": (
            (ids.enrollment, Decimal("1"), "CASH", TODAY),
            {"reason": "Moved", "idempotency_key": "older"}),
    }


def test_an_older_client_is_told_to_update_and_nothing_is_saved(env) -> None:  # noqa: F811
    env.rpc("finance", "IncomeService.list_incomes")  # signs in
    before = env.database.fingerprint()
    for name, (args, kwargs) in _older_calls(env.ids).items():
        response = env.rpc("finance", name, *args, **kwargs)
        assert response.status_code == 422, (name, response.text)
        message = str(decode_exception(response.json()["error"]))
        assert "Hóa đơn" in message and "cập nhật ứng dụng" in message, name
    assert env.database.fingerprint() == before


@pytest.mark.parametrize("role", ("reception", "teacher"))
def test_reception_and_teachers_do_not_see_the_split(env, role) -> None:  # noqa: F811
    day = env.ids.lesson_day
    for name, args, kwargs in (
        (PREVIEW, (), {"target_date": day}),
        ("IncomeService.list_incomes", (), {"invoice_status": "INVOICED"}),
        ("IncomeService.sum_incomes", (), {"invoice_status": "INVOICED"}),
        ("IncomeService.export_incomes_csv", (), {"invoice_status": "INVOICED"}),
        ("IncomeService.get_income", (env.ids.income,), {}),
        ("IncomeService.update_income", (env.ids.income,), {"invoice_status": "INVOICED"}),
    ):
        response = env.rpc(role, name, *args, **kwargs)
        assert response.status_code == 403, (name, response.text)
        assert isinstance(decode_exception(response.json()["error"]), PermissionDeniedError)


def test_the_split_follows_the_label_and_the_total_does_not(env) -> None:  # noqa: F811
    day = env.ids.lesson_day
    before = env.result("finance", PREVIEW, target_date=day)
    income = env.result("finance", CREATE, AMOUNT, "Other", "CASH", day,
                        invoice_status="INVOICED").id
    recorded = env.result("finance", PREVIEW, target_date=day)
    assert recorded["income_invoiced_cash"] == before["income_invoiced_cash"] + AMOUNT
    env.result("finance", "IncomeService.update_income", income, invoice_status="NOT_INVOICED")
    corrected = env.result("finance", PREVIEW, target_date=day)
    assert corrected["income_invoiced_cash"] == before["income_invoiced_cash"]
    assert corrected["income_not_invoiced_cash"] == before["income_not_invoiced_cash"] + AMOUNT
    changed = {name for name in recorded if recorded[name] != corrected[name]}
    assert changed == {"income_invoiced_cash", "income_not_invoiced_cash"}
    for wallet in ("cash", "bank"):
        parts = [corrected[name] for name in SPLIT if name.endswith(wallet)]
        assert sum(parts) == corrected[f"income_{wallet}"]


# --- The migration --------------------------------------------------------------------------

OLD, NEW = "feat014_wallet_transfers", "feat017_income_invoice"


def test_the_migration_keeps_older_rows_and_guesses_nothing(monkeypatch) -> None:
    config = Config(str(ROOT / "alembic_server.ini"))
    with _empty_database(monkeypatch) as engine:
        def read() -> list[dict]:
            with engine.connect() as connection:
                return [
                    dict(connection.execute(text(f"SELECT * FROM {table}")).mappings().one())
                    for table in ("incomes", "financial_settlements")
                ]

        command.upgrade(config, OLD)
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO incomes (amount, income_type, payment_method, payment_date, status,"
                " created_at, updated_at)"
                " VALUES (7, 'Other', 'CASH', '2026-01-05', 'ACTIVE', now(), now())"
            ))
            connection.execute(text(
                "INSERT INTO financial_settlements (finance_period_start, finance_period_end,"
                " opening_cash, opening_bank, income_cash, income_bank, expense_cash,"
                " expense_bank, transfer_in_cash, transfer_out_cash, transfer_in_bank,"
                " transfer_out_bank, expected_closing_cash, expected_closing_bank, status,"
                " created_at, updated_at) VALUES ('2026-01-01', '2026-01-31', 5, 0, 7, 0, 0, 0,"
                " 0, 0, 0, 0, 12, 0, 'CONFIRMED', now(), now())"
            ))
        old = read()
        command.upgrade(config, NEW)
        for before, after in zip(old, read()):
            assert {name: after.pop(name) for name in before} == before
            assert after and set(after.values()) == {None}  # not 0 and no answer

        command.downgrade(config, OLD)
        assert read() == old
        command.upgrade(config, NEW)
        with engine.connect() as connection, pytest.raises(exc.IntegrityError):
            connection.execute(text("UPDATE incomes SET invoice_status = 'YES'"))
        with engine.begin() as connection:
            connection.execute(text("UPDATE incomes SET invoice_status = 'INVOICED'"))
        with pytest.raises(RuntimeError, match="cannot hold it"):
            command.downgrade(config, OLD)
