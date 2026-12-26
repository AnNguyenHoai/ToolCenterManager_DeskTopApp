"""Issue #98: the SQLite migration adds enrollment.manage and keeps every other grant."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from alembic import command

from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config, upgrade_database_path_to_head

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests_server"))
import enrollment_grants as rows  # noqa: E402

OLD, NEW = "1e10a048", "1e10a049"


@pytest.fixture
def older(migration_db_path):
    command.upgrade(get_alembic_config(migration_db_path), OLD)
    engine = create_engine_for_path(migration_db_path)
    with engine.begin() as connection:
        rows.store(connection)
    yield migration_db_path, engine
    engine.dispose()


def test_admin_and_manager_receive_it_and_other_grants_stay(older) -> None:
    path, engine = older
    upgrade_database_path_to_head(path)
    with engine.connect() as connection:
        assert rows.grants(connection) == rows.NEW
        assert rows.described(connection) == [("enrollment.manage permission", "enrollment")]
        assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []


def test_running_it_again_adds_nothing(older) -> None:
    path, engine = older
    config = get_alembic_config(path)
    command.upgrade(config, NEW)
    with engine.begin() as connection:
        rows.grant(connection, "helper", rows.NAME)
    # The revision is applied to rows that it has already written.
    command.stamp(config, OLD)
    command.upgrade(config, NEW)
    with engine.connect() as connection:
        assert rows.grants(connection) == sorted([*rows.NEW, ("helper", rows.NAME)])
        assert len(rows.described(connection)) == 1

    command.downgrade(config, OLD)
    with engine.connect() as connection:
        assert rows.grants(connection) == rows.OLD
        assert rows.described(connection) == []
