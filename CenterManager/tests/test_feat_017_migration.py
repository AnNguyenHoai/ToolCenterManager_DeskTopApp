"""FEAT-017 (Issue #105): the SQLite migration. PostgreSQL: tests_server/test_income_invoice.py."""
from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import exc, text

from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config

OLD, NEW = "1e10a050", "1e10a051"


def test_older_income_and_closed_periods_are_kept_and_not_guessed(migration_db_path) -> None:
    config = get_alembic_config(migration_db_path)
    command.upgrade(config, OLD)
    engine = create_engine_for_path(migration_db_path)

    def read() -> list[dict]:
        with engine.connect() as db:
            return [dict(db.execute(text(f"SELECT * FROM {table}")).mappings().one())
                    for table in ("incomes", "financial_settlements")]

    try:
        with engine.begin() as db:
            db.execute(text(
                "INSERT INTO incomes (id, amount, income_type, payment_method, payment_date, status)"
                " VALUES (1, 7, 'Other', 'CASH', '2026-01-05', 'ACTIVE')"))
            db.execute(text(
                "INSERT INTO financial_settlements (finance_period_start, finance_period_end,"
                " opening_cash, income_cash, expected_closing_cash, actual_closing_cash, status)"
                " VALUES ('2026-01-01', '2026-01-31', 5, 7, 12, 11, 'CONFIRMED')"))
        old = read()
        command.upgrade(config, NEW)
        for before, after in zip(old, read()):
            assert {name: after.pop(name) for name in before} == before
            assert after and set(after.values()) == {None}  # not 0 and no answer

        command.downgrade(config, OLD)
        assert read() == old
        command.upgrade(config, NEW)
        with engine.connect() as db, pytest.raises(exc.IntegrityError):
            db.execute(text("UPDATE incomes SET invoice_status = 'YES'"))
        with engine.begin() as db:
            db.execute(text("UPDATE incomes SET invoice_status = 'INVOICED'"))
        with pytest.raises(RuntimeError, match="cannot hold it"):
            command.downgrade(config, OLD)
    finally:
        engine.dispose()
