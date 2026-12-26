"""TECH-104b: atomic PostgreSQL load acceptance tests."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg import sql
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.engine import make_url

# Keep the source fixture genuinely SQLite even in the PG redirect job; the
# loader's source connection must read the frozen SQLite bytes, not a mirrored
# PostgreSQL test schema.

from centermanager.database.base import Base
from centermanager.models import (
    Class,
    Enrollment,
    EnrollmentTransfer,
    FinancialSettlement,
    Income,
    Student,
    TuitionAdjustment,
)
from centermanager_migrate.preflight import _expected_revision, inspect_source_database
from centermanager_migrate.load import (
    MigrationLoadError,
    _convert_row,
    _self_reference_order,
    load_source_database,
    load_main,
)


def _source_database(path: Path) -> None:
    engine = create_engine(f"sqlite:///{path}")
    try:
        Base.metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE alembic_version (version_num VARCHAR(32) NOT NULL PRIMARY KEY)"
            )
            connection.execute(
                text("INSERT INTO alembic_version(version_num) VALUES (:revision)"),
                {"revision": _expected_revision(path)},
            )
        with Session(engine) as session:
            student = Student(student_code="LOAD-001", full_name="Load Fixture Student")
            klass = Class(name="Load Fixture Class")
            session.add_all([student, klass])
            session.flush()
            enrollment = Enrollment(
                student_id=student.id,
                class_id=klass.id,
                status="ACTIVE",
                agreed_course_fee=None,
                unit_fee=None,
                discount_value=None,
            )
            session.add(enrollment)
            session.flush()
            # Insert the parent first in SQLite, but give the child the lower
            # ID so a loader that sorts by ID will violate the self-FK.
            session.add(TuitionAdjustment(
                id=20,
                enrollment_id=enrollment.id,
                kind="CREDIT_ADJUSTMENT",
                amount=Decimal("12.3456"),
                adjustment_date=date(2026, 12, 1),
                reason="Parent fixture",
                idempotency_key="load-parent",
            ))
            session.flush()
            session.add(TuitionAdjustment(
                id=10,
                enrollment_id=enrollment.id,
                origin_adjustment_id=20,
                kind="CREDIT_ADJUSTMENT",
                amount=Decimal("1.0000"),
                adjustment_date=date(2026, 12, 2),
                reason="Child fixture",
                idempotency_key="load-child",
            ))
            session.add(FinancialSettlement(
                finance_period_start=date(2026, 12, 1),
                finance_period_end=date(2026, 12, 31),
                opening_cash=Decimal("123.45"),
                opening_bank=Decimal("20.00"),
                actual_closing_cash=None,
                actual_closing_bank=None,
                difference_cash=None,
                difference_bank=None,
            ))
            session.commit()
    finally:
        engine.dispose()


def _load_from_real_sqlite(monkeypatch, source: Path):
    from centermanager.database import engine as database_engine

    monkeypatch.setattr(database_engine, "create_engine", create_engine)
    return load_source_database(
        source,
        target_url_env="CM_MIGRATE_TARGET_URL",
        plain=True,
    )


def _postgres_target(monkeypatch, database_name: str):
    admin_raw = os.environ.get("CM_TEST_PG_ADMIN_URL")
    if not admin_raw:
        if os.environ.get("CM_REQUIRE_PG_MIGRATION_TESTS") == "1":
            pytest.fail("CM_TEST_PG_ADMIN_URL is required for TECH-104b PostgreSQL integration tests.")
        pytest.skip("PostgreSQL service is not configured for this test job.")
    admin_url = make_url(admin_raw).set(database="postgres")
    admin_dsn = admin_url.set(drivername="postgresql").render_as_string(hide_password=False)
    target_url = admin_url.set(
        drivername="postgresql+psycopg",
        database=database_name,
    ).render_as_string(hide_password=False)
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
        )
    monkeypatch.setenv("CM_SERVER_DATABASE_URL", target_url)
    config_path = Path(__file__).resolve().parents[1] / "alembic_server.ini"
    completed = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(config_path), "upgrade", "head"],
        cwd=config_path.parent,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        diagnostic = re.sub(
            r"postgresql(?:\+\w+)?://[^\s'\"]+",
            "<redacted-database-url>",
            completed.stderr or "",
        )
        raise RuntimeError(
            "Isolated PostgreSQL Alembic upgrade failed: " + diagnostic[-2000:]
        )
    return target_url, admin_dsn


def _drop_database(admin_dsn: str, database_name: str) -> None:
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(
            sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                sql.Identifier(database_name)
            )
        )


def test_load_preserves_money_self_reference_and_resets_sequences(tmp_path, monkeypatch):
    source = tmp_path / "frozen-source.db"
    _source_database(source)
    database_name = "cm_tech104b_" + uuid.uuid4().hex[:12]
    target_url, admin_dsn = _postgres_target(monkeypatch, database_name)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", target_url)
    try:
        report = _load_from_real_sqlite(monkeypatch, source)
        assert report["status"] == "LOADED"
        assert report["source_sha256"]
        assert report["table_row_counts"]["students"] == 1
        assert report["table_row_counts"]["financial_settlements"] == 1
        assert report["table_row_counts"]["tuition_adjustments"] == 2

        engine = create_engine(target_url, hide_parameters=True)
        try:
            with engine.begin() as connection:
                assert connection.execute(
                    text("SELECT opening_cash FROM financial_settlements")
                ).scalar_one() == Decimal("123.45")
                rows = connection.execute(
                    text("SELECT id, origin_adjustment_id FROM tuition_adjustments ORDER BY id")
                ).all()
                assert rows == [(10, 20), (20, None)]
                new_id = connection.execute(
                    text("INSERT INTO students (student_code, full_name, status) "
                         "VALUES ('LOAD-002', 'Second Fixture', 'ACTIVE') RETURNING id")
                ).scalar_one()
                assert new_id > 1
        finally:
            engine.dispose()
    finally:
        _drop_database(admin_dsn, database_name)


def _add_refund_with_reversal(path: Path) -> None:
    """A refund that took credit back, and transfers with a known and an unknown share of money."""
    engine = create_engine(f"sqlite:///{path}")
    try:
        with Session(engine) as session:
            source = session.query(Enrollment).one()
            targets = [Enrollment(student_id=source.student_id, class_name=name, status="WITHDRAWN")
                       for name in ("known", "unknown")]
            income = Income(
                student_id=source.student_id, class_id=source.class_id, enrollment_id=source.id,
                amount=Decimal("-300.0000"), income_type="Tuition", payment_method="CASH",
                payment_date=date(2026, 12, 3), status="ACTIVE",
            )
            session.add_all([income, *targets])
            session.flush()
            common = {"adjustment_date": date(2026, 12, 3), "reason": "Stops",
                      "enrollment_id": source.id}
            session.add(TuitionAdjustment(
                id=40, kind="REFUND", linked_income_id=income.id, wallet="CASH",
                amount=Decimal("300"), idempotency_key="load-refund", **common))
            session.flush()
            session.add(TuitionAdjustment(
                id=30, kind="CREDIT_REVERSAL", origin_adjustment_id=40,
                amount=Decimal("66.6666"), idempotency_key="load-reversal", **common))
            for number, (before, after, cash) in enumerate((
                (source, targets[0], Decimal("33.3333")), (targets[0], targets[1], None),
            )):
                session.add(EnrollmentTransfer(
                    source_enrollment_id=before.id, target_enrollment_id=after.id,
                    idempotency_key=f"load-move-{number}", transferred_credit=Decimal("40"),
                    transferred_cash=cash, source_balance_before=Decimal("-40"), reason="Level",
                    transferred_at=datetime(2026, 12, 4),
                ))
            session.commit()
    finally:
        engine.dispose()


def test_load_carries_reversed_credit_and_the_money_of_transfers(tmp_path, monkeypatch):
    source = tmp_path / "frozen-source.db"
    _source_database(source)
    _add_refund_with_reversal(source)
    database_name = "cm_tech104b_" + uuid.uuid4().hex[:12]
    target_url, admin_dsn = _postgres_target(monkeypatch, database_name)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", target_url)
    try:
        assert _load_from_real_sqlite(monkeypatch, source)["status"] == "LOADED"
        engine = create_engine(target_url, hide_parameters=True)
        try:
            with engine.connect() as connection:
                assert connection.execute(text(
                    "SELECT id, kind, origin_adjustment_id, amount FROM tuition_adjustments"
                    " WHERE id >= 30 ORDER BY id"
                )).all() == [(30, "CREDIT_REVERSAL", 40, Decimal("66.6666")),
                             (40, "REFUND", None, Decimal("300.0000"))]
                assert connection.execute(text(
                    "SELECT transferred_cash FROM enrollment_transfers ORDER BY id"
                )).scalars().all() == [Decimal("33.3333"), None]
        finally:
            engine.dispose()
    finally:
        _drop_database(admin_dsn, database_name)


def test_mid_load_failure_rolls_back_every_target_table(tmp_path, monkeypatch):
    source = tmp_path / "frozen-source-rollback.db"
    _source_database(source)
    database_name = "cm_tech104b_" + uuid.uuid4().hex[:12]
    target_url, admin_dsn = _postgres_target(monkeypatch, database_name)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", target_url)

    import centermanager_migrate.load as load_module

    original_sha256 = load_module._sha256
    hash_calls = 0

    def change_hash_after_sequence_reset(path):
        nonlocal hash_calls
        hash_calls += 1
        digest = original_sha256(path)
        # Calls 1 and 2 bracket preflight. Call 3 happens after rows and
        # transactional sequence restarts, but before the target commit.
        return "0" * 64 if hash_calls == 3 else digest

    monkeypatch.setattr(load_module, "_sha256", change_hash_after_sequence_reset)
    try:
        with pytest.raises(MigrationLoadError, match="transaction rolled back") as error:
            _load_from_real_sqlite(monkeypatch, source)
        assert "PRIVATE_STUDENT_NAME" not in str(error.value)
        assert "target-password-sentinel" not in str(error.value)
        engine = create_engine(target_url, hide_parameters=True)
        try:
            with engine.begin() as connection:
                for table in Base.metadata.sorted_tables:
                    assert connection.execute(
                        text(f'SELECT COUNT(*) FROM "{table.name}"')
                    ).scalar_one() == 0
                assert connection.execute(text("SELECT COUNT(*) FROM auth_sessions")).scalar_one() == 0
                next_id = connection.execute(
                    text("INSERT INTO students (student_code, full_name, status) "
                         "VALUES ('ROLLBACK-001', 'Rollback Fixture', 'ACTIVE') RETURNING id")
                ).scalar_one()
                assert next_id == 1
        finally:
            engine.dispose()
    finally:
        _drop_database(admin_dsn, database_name)



def test_nonempty_target_is_refused_without_modification(tmp_path, monkeypatch):
    source = tmp_path / "frozen-source-nonempty.db"
    _source_database(source)
    database_name = "cm_tech104b_" + uuid.uuid4().hex[:12]
    target_url, admin_dsn = _postgres_target(monkeypatch, database_name)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", target_url)
    engine = create_engine(target_url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO students (student_code, full_name, status) "
                     "VALUES ('EXISTING-001', 'Existing Target Student', 'ACTIVE')")
            )
        with pytest.raises(MigrationLoadError, match="not empty"):
            _load_from_real_sqlite(monkeypatch, source)
        with engine.connect() as connection:
            assert connection.execute(text("SELECT COUNT(*) FROM students")).scalar_one() == 1
            assert connection.execute(
                text("SELECT student_code FROM students")
            ).scalar_one() == "EXISTING-001"
    finally:
        engine.dispose()
        _drop_database(admin_dsn, database_name)


def test_adjustment_order_uses_origin_not_numeric_id():
    child = {"id": 2, "origin_adjustment_id": 99}
    parent = {"id": 99, "origin_adjustment_id": None}
    assert _self_reference_order([child, parent]) == [parent, child]


def test_money_conversion_uses_each_column_scale_and_preserves_nullable_null():
    from sqlalchemy import Column, Numeric, Table, MetaData

    metadata = MetaData()
    table = Table(
        "money_test",
        metadata,
        Column("amount_four", Numeric(14, 4), nullable=False),
        Column("amount_two", Numeric(14, 2), nullable=True),
    )
    converted = _convert_row(
        table,
        {"amount_four": "123.4567", "amount_two": None},
    )
    assert converted == {
        "amount_four": Decimal("123.4567"),
        "amount_two": None,
    }
    with pytest.raises(MigrationLoadError):
        _convert_row(table, {"amount_four": "123.45678", "amount_two": None})



@pytest.mark.parametrize(
    ("table", "column", "value", "reason"),
    [
        ("students", "student_code", "X" * 400, "STRING_TOO_LONG"),
        ("students", "full_name", "bad\x00name", "NUL_CHARACTER"),
    ],
)
def test_preflight_reports_postgres_incompatible_values_without_values(
    tmp_path, table, column, value, reason
):
    source = tmp_path / f"value-{reason.lower()}.db"
    _source_database(source)
    engine = create_engine(f"sqlite:///{source}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                f'UPDATE "{table}" SET "{column}" = ?',
                (value,),
            )
    finally:
        engine.dispose()

    report = inspect_source_database(source, plain=True)
    matches = [
        item for item in report["value_violations"]
        if item["table"] == table and item["column"] == column
    ]
    assert report["status"] == "BLOCKED"
    assert matches and matches[0]["reason"] == reason
    assert "value" not in matches[0]


def test_report_directory_is_prepared_before_loader_is_called(tmp_path, monkeypatch):
    import centermanager_migrate.load as load_module

    report_dir = tmp_path / "reports"
    called = False

    def should_not_load(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("loader must not run")

    monkeypatch.setattr(load_module, "load_source_database", should_not_load)
    monkeypatch.setattr(
        load_module,
        "prepare_load_report_directory",
        lambda path: (_ for _ in ()).throw(OSError("not writable")),
    )
    exit_code = load_main([
        "--source", str(tmp_path / "unused.db"),
        "--plain",
        "--report", str(report_dir),
    ])
    assert exit_code == 1
    assert not called


def test_report_failure_after_load_returns_distinct_exit_code(tmp_path, monkeypatch, capsys):
    import centermanager_migrate.load as load_module

    monkeypatch.setattr(load_module, "load_source_database", lambda *args, **kwargs: {
        "status": "LOADED",
        "table_row_counts": {"students": 1},
        "generated_at": "2026-12-22T00:00:00+00:00",
        "source_sha256": "fixture",
        "source_revision": "source-head",
        "target_revision": "target-head",
        "skipped_tables": {},
        "attachment_metadata_rows_loaded": 0,
    })
    monkeypatch.setattr(
        load_module,
        "write_load_report",
        lambda *args, **kwargs: (_ for _ in ()).throw(OSError("disk full")),
    )
    exit_code = load_main([
        "--source", str(tmp_path / "unused.db"),
        "--plain",
        "--report", str(tmp_path / "reports"),
    ])
    output = capsys.readouterr()
    assert exit_code == 3
    assert "WAS LOADED" in output.err
    assert "Migration load failed" not in output.err



def test_load_error_names_table_and_exception_class_without_row_values(tmp_path, monkeypatch):
    source = tmp_path / "frozen-source-error.db"
    _source_database(source)
    database_name = "cm_tech104b_" + uuid.uuid4().hex[:12]
    target_url, admin_dsn = _postgres_target(monkeypatch, database_name)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", target_url)
    import centermanager_migrate.load as load_module

    original_convert = load_module._convert_row

    def fail_student_conversion(table, row):
        if table.name == "students":
            raise ValueError("SENSITIVE_ROW_VALUE")
        return original_convert(table, row)

    monkeypatch.setattr(load_module, "_convert_row", fail_student_conversion)
    try:
        with pytest.raises(MigrationLoadError) as error:
            _load_from_real_sqlite(monkeypatch, source)
        message = str(error.value)
        assert "students" in message
        assert "ValueError" in message
        assert "SENSITIVE_ROW_VALUE" not in message
        assert target_url not in message
    finally:
        _drop_database(admin_dsn, database_name)



def test_preflight_detects_null_nonnullable_and_unreadable_datetime(tmp_path):
    from sqlalchemy import Column, Date, DateTime, Integer, String, Table

    source = tmp_path / "value-null-datetime.db"
    _source_database(source)
    required_table = Table(
        "preflight_required_fixture",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("required_text", String(12), nullable=False),
    )
    date_table = Table(
        "preflight_date_fixture",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("occurred_on", Date(), nullable=True),
    )
    datetime_table = Table(
        "preflight_datetime_fixture",
        Base.metadata,
        Column("id", Integer, primary_key=True),
        Column("occurred_at", DateTime(), nullable=True),
    )
    engine = create_engine(f"sqlite:///{source}")
    try:
        with engine.begin() as connection:
            # Deliberately model legacy SQLite schemas that omitted NOT NULL,
            # despite the current ORM contract declaring the column required.
            connection.exec_driver_sql(
                "CREATE TABLE preflight_required_fixture "
                "(id INTEGER PRIMARY KEY, required_text VARCHAR(12))"
            )
            connection.exec_driver_sql(
                "INSERT INTO preflight_required_fixture (id, required_text) VALUES (1, NULL)"
            )
            connection.exec_driver_sql(
                "CREATE TABLE preflight_date_fixture "
                "(id INTEGER PRIMARY KEY, occurred_on DATE)"
            )
            connection.exec_driver_sql(
                "INSERT INTO preflight_date_fixture (id, occurred_on) VALUES (1, 'not-a-date')"
            )
            connection.exec_driver_sql(
                "CREATE TABLE preflight_datetime_fixture "
                "(id INTEGER PRIMARY KEY, occurred_at DATETIME)"
            )
            connection.exec_driver_sql(
                "INSERT INTO preflight_datetime_fixture (id, occurred_at) VALUES (1, 'not-a-datetime')"
            )
        report = inspect_source_database(source, plain=True)
        issues = {
            (item["table"], item["column"], item["reason"])
            for item in report["value_violations"]
        }
        assert ("preflight_required_fixture", "required_text", "NULL_NOT_ALLOWED") in issues
        assert ("preflight_date_fixture", "occurred_on", "UNREADABLE_DATE") in issues
        assert ("preflight_datetime_fixture", "occurred_at", "UNREADABLE_DATETIME") in issues
    finally:
        engine.dispose()
        Base.metadata.remove(required_table)
        Base.metadata.remove(date_table)
        Base.metadata.remove(datetime_table)


def test_numeric_text_is_reported_once_as_not_decimal(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from sqlalchemy import Column, Integer, MetaData, Numeric, Table
    import centermanager_migrate.preflight as preflight_module

    metadata = MetaData()
    table = Table(
        "incomes",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("amount", Numeric(14, 2), nullable=False),
    )
    engine = create_engine(f"sqlite:///{tmp_path / 'numeric-invalid.db'}")
    try:
        metadata.create_all(engine)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO incomes (id, amount) VALUES (1, 'abc')"
            )
            monkeypatch.setattr(
                preflight_module,
                "Base",
                SimpleNamespace(metadata=SimpleNamespace(sorted_tables=[table])),
            )
            value_violations = preflight_module._value_violations(connection)
            money_violations = preflight_module._money_violations(connection)
        assert value_violations == []
        assert money_violations == [{
            "table": "incomes",
            "column": "amount",
            "id": 1,
            "reason": "NOT_DECIMAL",
            "scale": 2,
        }]
        report = {
            "generated_at": "2026-12-23T00:00:00+00:00",
            "source_revision": "fixture",
            "expected_revision": "fixture",
            "table_row_counts": {"incomes": 1},
            "foreign_key_violations": [],
            "unique_violations": [],
            "money_violations": money_violations,
            "value_violations": value_violations,
            "blocking_issue_count": 1,
            "status": "BLOCKED",
        }
        monkeypatch.setattr(preflight_module, "inspect_source_database", lambda *a, **k: report)
        exit_code = preflight_module.main([
            "preflight",
            "--source", str(tmp_path / "unused.db"),
            "--plain",
            "--report", str(tmp_path / "preflight-report"),
        ])
        assert exit_code == 2
    finally:
        engine.dispose()
