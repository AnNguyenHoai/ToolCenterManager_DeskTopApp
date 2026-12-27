"""FEAT-014 (Issue #104): the SQLite migration. PostgreSQL: tests_server/test_wallet_transfers.py."""
from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import inspect, text
from sqlalchemy.orm import sessionmaker

from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config
from centermanager.models.financial_settlement import FinancialSettlement

OLD, NEW = "1e10a049", "1e10a050"


def test_settlements_closed_before_hold_zero_transfers(migration_db_path) -> None:
    config = get_alembic_config(migration_db_path)
    command.upgrade(config, OLD)
    engine = create_engine_for_path(migration_db_path)
    try:
        with engine.begin() as db:
            db.execute(text(
                "INSERT INTO financial_settlements (finance_period_start, finance_period_end,"
                " opening_cash, income_cash, expected_closing_cash, actual_closing_cash, status)"
                " VALUES ('2026-01-01', '2026-01-31', 5, 7, 12, 11, 'CONFIRMED')"))
            old = db.execute(text("SELECT * FROM financial_settlements")).mappings().one()
        command.upgrade(config, NEW)
        with sessionmaker(bind=engine)() as db:
            row = db.query(FinancialSettlement).one()
            assert (row.transfer_in_cash, row.transfer_out_cash,
                    row.transfer_in_bank, row.transfer_out_bank) == (0, 0, 0, 0)
            new = db.execute(text("SELECT * FROM financial_settlements")).mappings().one()
            assert {name: new[name] for name in old} == dict(old)
        command.downgrade(config, OLD)
        assert not inspect(engine).has_table("wallet_transfers")
        command.upgrade(config, NEW)
        with engine.begin() as db:
            db.execute(text(
                "INSERT INTO finance_periods (id, duration_months, status, effective_from)"
                " VALUES (1, 1, 'ACTIVE', '2026-01-01')"))
            db.execute(text(
                "INSERT INTO wallet_transfers"
                " (transfer_date, finance_period_id, from_wallet, to_wallet, amount)"
                " VALUES ('2026-01-05', 1, 'CASH', 'BANK', 1)"))
        with pytest.raises(RuntimeError, match="cannot hold them"):
            command.downgrade(config, OLD)
    finally:
        engine.dispose()
