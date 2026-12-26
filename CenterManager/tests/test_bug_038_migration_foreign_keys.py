"""Issue #117: upgrading a SQLite database that is in use keeps every row, or changes nothing."""
from __future__ import annotations

import logging
import os
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import event

from centermanager.database import migration
from centermanager.database.encryption import DatabaseKeyStore
from centermanager.database.engine import (
    begin_runtime_db_maintenance,
    create_engine_for_path,
    end_runtime_db_maintenance,
    runtime_db_maintenance_active,
    runtime_dbapi_connection_count,
)
from centermanager.database.migration_transaction import (
    MigrationForeignKeyError,
    sqlite_migration_transaction,
)
from centermanager_migrate.preflight import main as preflight_main

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "tests_server")]
import older_transfers  # noqa: E402
import sample_rows  # noqa: E402

BEFORE_NUMERIC = "1e10a046"  # The revision whose upgrade stopped at a refund.
KEY = b"K" * 32
REVISIONS = [
    script.revision
    for script in ScriptDirectory(str(ROOT / "migrations")).walk_revisions()
][::-1]
# 1e10a023 turns monthly work registrations into weekly ones, with new ids.
WEEKLY = "1e10a023"
REGISTRATIONS = {
    "employee_work_registrations", "employee_work_registration_periods",
    "employee_work_registration_blocks",
}


@pytest.fixture(scope="module")
def empty_schemas(tmp_path_factory):
    """{revision: a database without rows at that revision}"""
    folder = tmp_path_factory.mktemp("schemas")
    current = folder / "current.db"
    sqlite3.connect(current).close()
    paths = {}
    for revision in REVISIONS:
        command.upgrade(migration.get_alembic_config(current), revision)
        paths[revision] = shutil.copy(current, folder / f"{revision}.db")
    return paths


@pytest.fixture
def in_use(empty_schemas, tmp_path):
    """A database at 1e10a046 with refunds, credits, transfers, vouchers and expense history."""
    path = Path(shutil.copy(empty_schemas[BEFORE_NUMERIC], tmp_path / "center.db"))
    engine = create_engine_for_path(path)
    with engine.begin() as connection:
        fill(connection)
    engine.dispose()
    return path


def fill(connection) -> dict:
    assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
    expected = older_transfers.store(connection)
    sample_rows.add_sample_rows(connection)
    return expected


def contents(connection) -> dict[str, list[dict]]:
    tables = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        " AND name NOT LIKE 'sqlite_%' AND name <> 'alembic_version'"
    ).scalars().all()
    return {
        table: [dict(row) for row in connection.exec_driver_sql(f'SELECT * FROM "{table}"').mappings()]
        for table in tables
    }


def read(path: Path) -> dict[str, list[dict]]:
    engine = create_engine_for_path(path)
    try:
        with engine.connect() as connection:
            return contents(connection)
    finally:
        engine.dispose()


def assert_kept(before: dict, after: dict, *, apart_from=frozenset()) -> None:
    """Every row is still there, with the same value in every column that still exists."""
    for table in before.keys() - apart_from:
        columns = [name for name in before[table][0] if name in after[table][0]] if before[table] else []
        remaining = [{name: row[name] for name in columns} for row in after[table]]
        for row in before[table]:
            assert {name: row[name] for name in columns} in remaining, (table, row)


def violations(path: Path) -> list:
    connection = sqlite3.connect(path)
    try:
        return connection.execute("PRAGMA foreign_key_check").fetchall()
    finally:
        connection.close()


def dump(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


def upgrade_like_the_app(path: Path) -> None:
    migration.upgrade_database_path_to_head(path)


def upgrade_like_the_cli(path: Path) -> None:
    command.upgrade(migration.get_alembic_config(path), "head")


both_ways = pytest.mark.parametrize("upgrade", [upgrade_like_the_app, upgrade_like_the_cli])


@both_ways
def test_a_database_with_refunds_keeps_every_row_and_amount(in_use, upgrade):
    before = read(in_use)
    assert any(row["linked_income_id"] for row in before["tuition_adjustments"])
    for table in ("enrollment_transfers", "finance_attachments", "expense_timeline_events"):
        assert before[table]

    upgrade(in_use)

    after = read(in_use)
    assert_kept(before, after)
    # Only 1e10a049 adds a row: the permission of Issue #98.
    assert {name: len(after[name]) - len(rows) for name, rows in before.items() if len(after[name]) != len(rows)} == {
        "permissions": 1
    }
    assert violations(in_use) == []
    assert migration.validate_database_at_head(in_use)


@pytest.mark.parametrize("revision", REVISIONS)
def test_every_older_revision_with_rows_upgrades(empty_schemas, tmp_path, revision):
    path = Path(shutil.copy(empty_schemas[revision], tmp_path / "older.db"))
    engine = create_engine_for_path(path)
    with engine.begin() as connection:
        sample_rows.add_sample_rows(connection)
        if revision == "1e10a018":
            # 1e10a019 cannot read the dates of payments inside a finance period
            # from SQLite. That is another flaw, of a revision that is final.
            connection.exec_driver_sql("DELETE FROM finance_periods")
    engine.dispose()
    before = read(path)

    migration.upgrade_database_path_to_head(path)

    after = read(path)
    monthly = revision < WEEKLY and revision.startswith("1e10a")
    assert_kept(before, after, apart_from=REGISTRATIONS if monthly else frozenset())
    if monthly:
        hours = before.get("employee_work_registration_blocks", before.get("employee_work_registrations", []))
        assert_kept(
            {"blocks": [{name: row[name] for name in ("work_date", "start_time", "end_time")} for row in hours]},
            {"blocks": after["employee_work_registration_blocks"]},
        )
    assert violations(path) == []


@pytest.fixture
def encrypted_runtime(temp_runtime, monkeypatch):
    if runtime_db_maintenance_active():  # Left by another test of the process.
        assert runtime_dbapi_connection_count() == 0
        end_runtime_db_maintenance()
    monkeypatch.setenv("ANTECHKIDS_FORCE_DATABASE_ENCRYPTION", "1")
    monkeypatch.setattr(DatabaseKeyStore, "load", lambda self: KEY)
    monkeypatch.setattr(migration, "_alembic_ini_path", lambda _: ROOT / "alembic.ini")
    monkeypatch.setattr(migration, "_migration_root", lambda _: ROOT / "migrations")
    temp_runtime.ensure_directories()
    # Built elsewhere: the runtime path itself refuses writes without a permit.
    built = temp_runtime.temp_dir / "built.db"
    engine = create_engine_for_path(built, encrypted=True, encryption_key=KEY)
    config = migration.get_alembic_config(built)
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, BEFORE_NUMERIC)
    with engine.begin() as connection:
        expected = fill(connection)
        before = contents(connection)
    engine.dispose()
    runtime = migration.get_database_path()
    shutil.copy(built, runtime)
    assert not runtime.read_bytes().startswith(b"SQLite format 3")
    yield runtime, before, expected
    end_runtime_db_maintenance()


@pytest.mark.parametrize("while_installing", [False, True])
def test_the_app_upgrades_its_encrypted_database(encrypted_runtime, while_installing):
    from centermanager.app import ensure_schema

    runtime, before, expected = encrypted_runtime
    if while_installing:
        begin_runtime_db_maintenance()
        migration.upgrade_installed_runtime_database_under_maintenance_to_head()
        end_runtime_db_maintenance()
    else:
        ensure_schema()

    engine = migration.create_production_engine()
    try:
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            assert connection.exec_driver_sql("PRAGMA foreign_key_check").all() == []
            assert_kept(before, contents(connection))
            money = older_transfers.money_moved(connection)
            assert {row: money[row] for row in expected} == {
                row: value for row, (_, value) in expected.items()
            }
    finally:
        engine.dispose()
    ensure_schema()  # The next start of the app finds nothing to do.


@pytest.fixture
def next_migration(monkeypatch, tmp_path):
    """Add a revision after the newest one, with the given body."""
    original = migration.get_alembic_config

    def add(body: str) -> None:
        folder = tmp_path / "next"
        folder.mkdir()
        (folder / "next_revision.py").write_text(
            "from alembic import op\n"
            f'revision, down_revision = "next_revision", "{REVISIONS[-1]}"\n'
            "branch_labels = depends_on = None\n"
            f"def upgrade():\n    {body}\n",
            encoding="utf-8",
        )

        def with_next(database_path=None):
            config = original(database_path)
            config.set_main_option(
                "version_locations", f"{ROOT / 'migrations' / 'versions'}{os.pathsep}{folder}"
            )
            return config

        monkeypatch.setattr(migration, "get_alembic_config", with_next)

    return add


@both_ways
def test_an_error_half_way_leaves_the_database_as_it_was(in_use, next_migration, upgrade):
    next_migration(
        'op.execute("CREATE TABLE half_done (id INTEGER)"); '
        'op.execute("UPDATE students SET full_name = \'changed\'"); '
        'raise RuntimeError("stopped half-way")'
    )
    before = dump(in_use)
    with pytest.raises(RuntimeError, match="stopped half-way"):
        upgrade(in_use)
    assert dump(in_use) == before


@both_ways
def test_a_new_violation_is_refused_with_its_table_and_number_of_rows(in_use, next_migration, upgrade):
    next_migration('op.execute("DELETE FROM expenses WHERE id = 901")')
    before = dump(in_use)
    with pytest.raises(MigrationForeignKeyError) as refused:
        upgrade(in_use)
    assert "expense_timeline_events(expense_id) -> expenses: 1 row(s), id 901" in str(refused.value)
    assert dump(in_use) == before


@pytest.mark.parametrize("body, error", [
    ("pass", None),
    ('raise RuntimeError("stopped half-way")', RuntimeError),
    ('op.execute("DELETE FROM expenses")', MigrationForeignKeyError),
])
def test_foreign_keys_are_enforced_again_on_the_connection(in_use, next_migration, body, error):
    next_migration(body)
    engine = create_engine_for_path(in_use, allow_create=False)
    enforced = []

    @event.listens_for(engine, "checkin")
    def note(raw, _record):
        enforced.append(raw.execute("PRAGMA foreign_keys").fetchone()[0])

    try:
        if error is None:
            migration._upgrade_database_with_engine(in_use, engine)
        else:
            with pytest.raises(error):
                migration._upgrade_database_with_engine(in_use, engine)
    finally:
        engine.dispose()
    assert enforced and set(enforced) == {1}


def damage(path: Path) -> None:
    """Rows that already refer to nothing, in tables that the upgrade rebuilds or leaves."""
    connection = sqlite3.connect(path)
    connection.execute("UPDATE incomes SET student_id = 77777 WHERE id = 902")
    connection.execute("UPDATE expense_timeline_events SET expense_id = 77777 WHERE id = 902")
    connection.commit()
    connection.close()


def test_older_violations_are_reported_and_left_alone(in_use, caplog):
    damage(in_use)
    before = read(in_use)
    with caplog.at_level(logging.WARNING, logger="centermanager"):
        migration.upgrade_database_path_to_head(in_use)
    assert "existed before the migration" in caplog.text
    assert "incomes(student_id) -> students: 1 row(s), id 902" in caplog.text
    assert "expense_timeline_events(expense_id) -> expenses: 1 row(s), id 902" in caplog.text
    assert_kept(before, read(in_use))
    assert len(violations(in_use)) == 2


def test_an_older_violation_does_not_hide_a_new_one(in_use, next_migration):
    damage(in_use)
    next_migration(
        'op.execute("UPDATE incomes SET student_id = 901 WHERE id = 902"); '
        'op.execute("UPDATE incomes SET student_id = 77777 WHERE id = 901")'
    )
    before = dump(in_use)
    with pytest.raises(MigrationForeignKeyError) as refused:
        migration.upgrade_database_path_to_head(in_use)
    assert str(refused.value).endswith("incomes(student_id) -> students: 1 row(s), id 901")
    assert dump(in_use) == before


def test_an_open_transaction_is_refused(in_use):
    engine = create_engine_for_path(in_use)
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("BEGIN")
            with pytest.raises(RuntimeError, match="open transaction"):
                with sqlite_migration_transaction(connection):
                    pytest.fail("The migrations must not start.")
    finally:
        engine.dispose()


def test_the_data_migration_accepts_the_upgraded_database(in_use, tmp_path):
    migration.upgrade_database_path_to_head(in_use)
    report = tmp_path / "report"
    assert preflight_main(["preflight", "--plain", "--source", str(in_use), "--report", str(report)]) == 0
