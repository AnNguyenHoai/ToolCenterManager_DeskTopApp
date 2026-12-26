"""Issue #109: the SQLite migration keeps every row and records the money of older transfers."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command

from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config, upgrade_database_path_to_head

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests_server"))
import older_transfers  # noqa: E402

OLD, NEW = "1e10a047", "1e10a048"


@pytest.fixture
def older(migration_db_path):
    """The database as the previous version left it, opened as the app opens it."""
    command.upgrade(get_alembic_config(migration_db_path), OLD)
    engine = create_engine_for_path(migration_db_path)
    with engine.begin() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        expected = older_transfers.store(connection)
    yield migration_db_path, engine, expected
    engine.dispose()


def test_the_upgrade_keeps_the_ledger_and_records_the_money(older):
    path, engine, expected = older
    inspector = sa.inspect(engine)
    keys = inspector.get_foreign_keys("tuition_adjustments")
    indexes = inspector.get_indexes("tuition_adjustments")
    with engine.connect() as connection:
        before = older_transfers.snapshot(connection)

    upgrade_database_path_to_head(path)

    with engine.connect() as connection:
        assert older_transfers.snapshot(connection) == before
        money = older_transfers.money_moved(connection)
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
    assert {name: money[row] for row, (name, _) in expected.items()} == dict(expected.values())
    inspector = sa.inspect(engine)

    def by_column(items):
        return sorted(items, key=lambda item: item.get("constrained_columns") or item["column_names"])

    assert by_column(inspector.get_foreign_keys("tuition_adjustments")) == by_column(keys)
    assert by_column(inspector.get_indexes("tuition_adjustments")) == by_column(indexes)
    assert len(inspector.get_unique_constraints("tuition_adjustments")) == 2
    assert sorted(item["name"] for item in inspector.get_check_constraints("tuition_adjustments")) == [
        "ck_tuition_adjustment_amount_positive", "ck_tuition_adjustment_kind", "ck_tuition_adjustment_shape",
    ]


def test_a_reversal_needs_its_refund_and_stops_the_downgrade(older):
    path, engine, _ = older
    upgrade_database_path_to_head(path)
    insert = sa.text(
        "INSERT INTO tuition_adjustments (enrollment_id, kind, amount, adjustment_date, reason,"
        " idempotency_key, origin_adjustment_id) VALUES (1, :kind, 1, '2026-12-20', 'x', :kind, :origin)"
    )
    for kind, origin in (("CREDIT_REVERSAL", None), ("OTHER", None)):
        with engine.connect() as connection, pytest.raises(sa.exc.IntegrityError):
            connection.execute(insert, {"kind": kind, "origin": origin})
    with engine.connect() as connection:  # Rolled back when it closes.
        connection.execute(insert, {"kind": "CREDIT_REVERSAL", "origin": 1})
    config = get_alembic_config(path)
    command.downgrade(config, OLD)
    assert "REVERSAL" not in str(
        sa.inspect(engine).get_check_constraints("tuition_adjustments")
    )
    command.upgrade(config, NEW)
    with engine.begin() as connection:
        connection.execute(insert, {"kind": "CREDIT_REVERSAL", "origin": 1})
    with pytest.raises(RuntimeError, match="taken credit back"):
        command.downgrade(config, OLD)
