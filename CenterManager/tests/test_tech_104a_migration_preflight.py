"""Linux/non-UI acceptance tests for TECH-104a migration preflight."""
from __future__ import annotations

import hashlib
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from centermanager.database.base import Base
from centermanager.models import Class, Enrollment, FinancialSettlement, Income, Student
from centermanager_migrate.preflight import (
    _expected_revision,
    _money_value_violation,
    inspect_source_database,
    main,
    write_report,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _source_db(path: Path) -> None:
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
    finally:
        engine.dispose()


def test_clean_plain_fixture_returns_zero_and_correct_row_counts(tmp_path):
    source = tmp_path / "clean-source.db"
    report_dir = tmp_path / "reports"
    _source_db(source)

    engine = create_engine(f"sqlite:///{source}")
    try:
        with Session(engine) as session:
            student = Student(student_code="VALID-001", full_name="Valid Fixture Student")
            klass = Class(name="Valid Fixture Class")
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
            session.add_all([
                Income(
                    amount=Decimal("125.50"),
                    income_type="Tuition",
                    payment_method="Cash",
                    payment_date=date(2026, 12, 1),
                    enrollment_id=enrollment.id,
                ),
                FinancialSettlement(
                    finance_period_start=date(2026, 12, 1),
                    finance_period_end=date(2026, 12, 31),
                    opening_cash=Decimal("100.00"),
                    actual_closing_cash=None,
                    actual_closing_bank=None,
                    difference_cash=None,
                    difference_bank=None,
                ),
            ])
            session.commit()
    finally:
        engine.dispose()

    report = inspect_source_database(source, plain=True)
    json_path, markdown_path = write_report(report, report_dir)

    assert report["status"] == "CLEAN"
    assert report["blocking_issue_count"] == 0
    assert report["table_row_counts"]["students"] == 1
    assert report["table_row_counts"]["classes"] == 1
    assert report["table_row_counts"]["enrollments"] == 1
    assert report["table_row_counts"]["incomes"] == 1
    assert report["table_row_counts"]["financial_settlements"] == 1
    assert _money_value_violation(None, Income.__table__.c.amount) == "NULL"
    assert json_path.is_file()
    assert markdown_path.is_file()

    exit_code = main([
        "preflight", "--source", str(source), "--plain", "--report",
        str(tmp_path / "cli-reports"),
    ])
    assert exit_code == 0


def test_blocking_issues_are_reported_without_mutating_source_or_leaking_pii(tmp_path):
    source = tmp_path / "legacy-source.db"
    report_dir = tmp_path / "reports"
    _source_db(source)

    engine = create_engine(f"sqlite:///{source}")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "DROP INDEX uq_enrollments_active_student_class"
            )
        with Session(engine) as session:
            student = Student(
                student_code="PREFLIGHT-001",
                full_name="PREFLIGHT_PRIVATE_STUDENT_NAME",
                notes="PHONE_SENTINEL_0900000000 EMAIL_SENTINEL_private@example.invalid",
            )
            klass = Class(name="PREFLIGHT_PRIVATE_CLASS_NAME")
            session.add_all([student, klass])
            session.flush()
            session.add_all([
                Enrollment(
                    student_id=student.id,
                    class_id=klass.id,
                    status="ACTIVE",
                    agreed_course_fee=Decimal("1000.0000"),
                    unit_fee=Decimal("100.0000"),
                    discount_amount=Decimal("0.0000"),
                    discount_value=Decimal("0.0000"),
                    billing_policy_version="attendance_v2",
                ),
                Enrollment(
                    student_id=student.id,
                    class_id=klass.id,
                    status="ACTIVE",
                    agreed_course_fee=Decimal("1000.0000"),
                    unit_fee=Decimal("100.0000"),
                    discount_amount=Decimal("0.0000"),
                    discount_value=Decimal("0.0000"),
                    billing_policy_version="attendance_v2",
                ),
            ])
            session.commit()
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO incomes "
                "(amount, income_type, payment_method, payment_date, enrollment_id) "
                "VALUES ('123.12345', 'Tuition', 'Cash', '2026-12-01', 999999)"
            )
            connection.exec_driver_sql(
                "INSERT INTO financial_settlements "
                "(finance_period_start, finance_period_end, opening_cash) "
                "VALUES ('2026-12-01', '2026-12-31', '100.129')"
            )
    finally:
        engine.dispose()

    before = _sha256(source)
    report = inspect_source_database(source, plain=True)
    json_path, markdown_path = write_report(report, report_dir)
    after = _sha256(source)

    assert before == after
    assert report["status"] == "BLOCKED"
    assert any(
        item["table"] == "incomes" and item["columns"] == ["enrollment_id"]
        for item in report["foreign_key_violations"]
    )
    assert any(
        item["table"] == "enrollments"
        and item["constraint"] == "uq_enrollments_active_student_class"
        for item in report["unique_violations"]
    )
    assert any(
        item["table"] == "incomes"
        and item["column"] == "amount"
        and item["reason"] == "SCALE_EXCEEDED"
        and item["scale"] == 4
        for item in report["money_violations"]
    )

    assert any(
        item["table"] == "financial_settlements"
        and item["column"] == "opening_cash"
        and item["id"] == 1
        and item["reason"] == "SCALE_EXCEEDED"
        and item["scale"] == 2
        for item in report["money_violations"]
    )

    output = json_path.read_text(encoding="utf-8") + markdown_path.read_text(encoding="utf-8")
    for private_value in (
        "PREFLIGHT_PRIVATE_STUDENT_NAME",
        "PREFLIGHT_PRIVATE_CLASS_NAME",
        "PHONE_SENTINEL_0900000000",
        "EMAIL_SENTINEL_private@example.invalid",
    ):
        assert private_value not in output


def test_report_directory_inside_repository_is_rejected(tmp_path):
    from centermanager.core.paths import get_paths
    from centermanager_migrate.preflight import validate_report_directory

    protected = get_paths().project_root / "reports-from-test"
    try:
        try:
            validate_report_directory(protected)
        except ValueError as exc:
            assert "outside" in str(exc)
        else:
            raise AssertionError("repository report directory must be rejected")
    finally:
        protected.rmdir() if protected.exists() else None
