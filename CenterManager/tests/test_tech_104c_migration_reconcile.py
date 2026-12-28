"""TECH-104c: source/target reconciliation acceptance tests."""
from __future__ import annotations

import hashlib
import json
import runpy
import sqlite3
import sys
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import psycopg
from alembic import command
from psycopg import sql
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from centermanager.database import encryption
from centermanager.database.base import Base
from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import get_alembic_config, upgrade_database_path_to_head
from centermanager.models import (
    Class,
    Document,
    Enrollment,
    Expense,
    FinancePeriod,
    FinancialSettlement,
    Income,
    Session as TeachingSession,
    Student,
    TuitionAdjustment,
    WalletTransfer,
)
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.services.outstanding_service import OutstandingService
import centermanager_migrate.load as load_module
import centermanager_migrate.reconcile as reconcile_module
from centermanager_migrate.load import MigrationLoadError, load_main
from centermanager_migrate.preflight import _expected_revision, main as preflight_main
from centermanager_migrate.reconcile import (
    _outstanding_figures,
    _target_engine,
    _target_snapshot,
    collect_figures,
    reconcile_main,
)
from tests.test_bug_038_migration_foreign_keys import BEFORE_NUMERIC, fill, older_transfers
from tests.test_tech_104b_migration_load import _drop_database, _postgres_target


STUDENT_NAME = "Nguyễn Thị Ánh Tuyết"
CHANGED_NAME = "Trần Đình Quý"
ENROLLED = 130  # above OutstandingService's default page of 100
AS_OF = "2026-12-15"
CONFIRMED_AT = datetime(2026, 11, 2, 8, 30, 15, 123457)

PAID_INCOME_ID = 1
SPENT_EXPENSE_ID = 1
MOVED_TRANSFER_ID = 1
DRAFT_SETTLEMENT_ID = 2
NOVEMBER = "2026-11-01..2026-11-30"


def _populate(engine, path: Path) -> None:
    """Several finance periods, enrollments, a tuition adjustment, settlements."""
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
        session.add(FinancePeriod(id=1, duration_months=1, effective_from=date(2026, 9, 1)))
        session.add(Class(id=1, name="Lớp Rô-bốt", course="Robotics"))
        session.flush()
        for number in range(1, ENROLLED + 3):
            session.add(Student(
                id=number,
                student_code=f"HS{number:04d}",
                full_name=f"{STUDENT_NAME} {number}",
                created_at=datetime(2026, 9, 1, 7, 0, 0, number),
            ))
        session.flush()
        for number in range(1, ENROLLED + 1):
            session.add(Enrollment(
                id=number, student_id=number, class_id=1, status="ACTIVE",
                start_date=date(2026, 9, 1),
                agreed_course_fee=Decimal("2400.0000"), planned_sessions=24,
                unit_fee=Decimal("100.0000"),
                enrolled_from_session=1, enrolled_until_session=24,
            ))
        # Two enrollments that no outstanding view returns.
        session.add(Enrollment(id=ENROLLED + 1, student_id=ENROLLED + 1, status="ACTIVE"))
        session.add(Enrollment(
            id=ENROLLED + 2, student_id=ENROLLED + 2, class_id=1, status="WITHDRAWN",
            reconciled_into_enrollment_id=1,
        ))
        for number, held_on in enumerate(
            (date(2026, 9, 7), date(2026, 10, 5), date(2026, 11, 2), date(2026, 12, 7)), 1
        ):
            session.add(TeachingSession(
                class_id=1, session_number=number, title=f"Buổi {number}",
                scheduled_date=held_on, status="Completed",
            ))
        session.flush()

        def income(id, amount, method, paid_on, enrollment=None, **extra):
            session.add(Income(
                id=id, amount=Decimal(amount), payment_method=method, payment_date=paid_on,
                income_type="Tuition" if enrollment else "Other",
                enrollment_id=enrollment, finance_period_id=1,
                finance_period_start=paid_on.replace(day=1), **extra,
            ))

        income(PAID_INCOME_ID, "150.2500", "Cash", date(2026, 11, 3), enrollment=1)
        income(2, "400.0000", "Bank Transfer", date(2026, 10, 9), enrollment=2)
        income(3, "75.1234", "BANK", date(2026, 12, 1))
        income(4, "999.0000", "CASH", date(2026, 11, 4), status="VOIDED")
        # Dated after --as-of, in a period the app does not list yet.
        income(5, "10.0000", "CASH", date(2027, 2, 1))

        def expense(id, amount, method, paid_on, status="Completed"):
            session.add(Expense(
                id=id, category="Supplies", amount=Decimal(amount),
                payment_method=method, payment_date=paid_on, status=status,
            ))

        expense(SPENT_EXPENSE_ID, "20.5000", "CASH", date(2026, 11, 5))
        expense(2, "30.0000", "BANK", date(2026, 10, 6))
        expense(3, "40.0000", "BANK", date(2026, 12, 6), status="Pending")

        def transfer(id, source, target, amount, day, status="ACTIVE"):
            session.add(WalletTransfer(
                id=id, transfer_date=day, finance_period_id=1, from_wallet=source,
                to_wallet=target, amount=Decimal(amount), status=status,
            ))

        transfer(MOVED_TRANSFER_ID, "CASH", "BANK", "100.2500", date(2026, 11, 6))
        transfer(2, "BANK", "CASH", "7.0000", date(2026, 11, 7))
        transfer(3, "CASH", "BANK", "555.0000", date(2026, 11, 8), status="VOIDED")

        session.add(TuitionAdjustment(
            id=1, enrollment_id=3, kind="CREDIT_ADJUSTMENT", amount=Decimal("12.3456"),
            adjustment_date=date(2026, 11, 20), reason="Bù buổi nghỉ",
            idempotency_key="reconcile-credit",
        ))
        session.add(FinancialSettlement(
            id=1, finance_period_start=date(2026, 10, 1), finance_period_end=date(2026, 10, 31),
            opening_cash=Decimal("5.00"), opening_bank=Decimal("6.00"),
            status="CONFIRMED", confirmed_at=CONFIRMED_AT,
        ))
        session.add(FinancialSettlement(
            id=DRAFT_SETTLEMENT_ID,
            finance_period_start=date(2026, 11, 1), finance_period_end=date(2026, 11, 30),
            opening_cash=Decimal("1000.00"), opening_bank=Decimal("2000.00"),
        ))
        session.commit()


def _plain_source(path: Path) -> Path:
    engine = create_engine(f"sqlite:///{path}")
    try:
        _populate(engine, path)
    finally:
        engine.dispose()
    return path


@pytest.fixture(scope="module")
def loaded(tmp_path_factory):
    """One source and one loaded database, cloned for each test that edits it."""
    root = tmp_path_factory.mktemp("tech104c")
    source = _plain_source(root / "frozen.db")
    name = "cm_tech104c_" + uuid.uuid4().hex[:12]
    with pytest.MonkeyPatch.context() as patch:
        url, admin_dsn = _postgres_target(patch, name)
        try:
            patch.setenv("CM_MIGRATE_TARGET_URL", url)
            exit_code = load_main([
                "--source", str(source), "--plain", "--as-of", AS_OF,
                "--report", str(root / "load-report"),
            ])
            yield SimpleNamespace(
                source=source, url=url, admin_dsn=admin_dsn, name=name,
                exit_code=exit_code, report_dir=root / "load-report",
            )
        finally:
            _drop_database(admin_dsn, name)


@pytest.fixture
def target(loaded, monkeypatch):
    """A private copy of the loaded database."""
    name = "cm_tech104c_" + uuid.uuid4().hex[:12]
    with psycopg.connect(loaded.admin_dsn, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {} TEMPLATE {}").format(
            sql.Identifier(name), sql.Identifier(loaded.name)
        ))
    url = make_url(loaded.url).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", url)
    try:
        yield url
    finally:
        _drop_database(loaded.admin_dsn, name)


@pytest.fixture
def empty_target(monkeypatch):
    name = "cm_tech104c_" + uuid.uuid4().hex[:12]
    url, admin_dsn = _postgres_target(monkeypatch, name)
    monkeypatch.setenv("CM_MIGRATE_TARGET_URL", url)
    try:
        yield url
    finally:
        _drop_database(admin_dsn, name)


def _execute(url: str, statement: str) -> None:
    engine = create_engine(url, hide_parameters=True)
    try:
        with engine.begin() as connection:
            assert connection.execute(text(statement)).rowcount == 1
    finally:
        engine.dispose()


def _reconcile(source: Path, report_dir: Path, *extra: str) -> tuple[int, dict]:
    exit_code = reconcile_main([
        "--source", str(source), "--plain", "--as-of", AS_OF,
        "--report", str(report_dir), *extra,
    ])
    return exit_code, _report(report_dir)


def _report(report_dir: Path) -> dict:
    return json.loads((report_dir / "reconcile-report.json").read_text(encoding="utf-8"))


def _locations(report: dict) -> set[tuple]:
    return {
        (item["check"], item.get("table"), item["id"],
         item.get("field") or tuple(item.get("columns", ())) or item["reason"])
        for item in report["mismatches"]
    }


# --- Matching data ----------------------------------------------------------


def test_load_reconciles_to_zero_and_covers_every_enrollment(loaded):
    assert loaded.exit_code == 0
    report = _report(loaded.report_dir)
    assert report["status"] == "MATCHED"
    assert report["mismatches"] == []
    assert report["as_of"] == AS_OF
    checked = report["items_checked"]
    assert checked["outstanding_course_balances"] == ENROLLED
    # Enrollment 2 has paid exactly what it owes, so it is not receivable.
    assert checked["outstanding_open_receivables"] == ENROLLED - 1
    # Sep-Dec 2026, plus Feb 2027 where a later payment exists.
    assert checked["wallet_period"] == 5
    assert checked["settlement_count"] == 2
    coverage = report["enrollment_coverage"]
    assert coverage["source"] == coverage["target"] == {
        "enrollments": ENROLLED + 2,
        "course_balances": ENROLLED,
        "open_receivables": ENROLLED - 1,
        "not_covered": 2,
        "not_covered_reconciled": 1,
        "not_covered_no_class": 1,
        "not_covered_other": 0,
    }


def test_figures_are_the_real_application_results(loaded):
    engine = create_engine(f"sqlite:///{loaded.source}")
    try:
        with engine.connect() as connection:
            figures = collect_figures(connection, date.fromisoformat(AS_OF))
            earlier = collect_figures(connection, date(2026, 10, 31))
    finally:
        engine.dispose()
    november = figures["wallet_period"][NOVEMBER]
    assert november["CASH.opening_balance"] == Decimal("1000.00")
    assert november["CASH.realized_income"] == Decimal("150.25")
    assert november["CASH.realized_expense"] == Decimal("20.50")
    assert november["CASH.transfer_out"] == november["BANK.transfer_in"] == Decimal("100.25")
    assert november["CASH.transfer_in"] == november["BANK.transfer_out"] == Decimal("7")
    assert november["CASH.expected_closing"] == Decimal("1036.50")
    assert november["BANK.expected_closing"] == Decimal("2093.25")
    assert figures["outstanding_course_balances"][1]["outstanding"] == Decimal("249.75")
    assert figures["outstanding_course_balances"][3]["outstanding"] == Decimal("387.6544")
    # The cut-off reaches the services instead of the wall clock.
    assert earlier["outstanding_course_balances"][1]["outstanding"] == Decimal("200")


def test_encrypted_vietnamese_source_through_all_three_commands(
    tmp_path, monkeypatch, empty_target
):
    monkeypatch.setattr(encryption, "protect_secret", lambda value: "FAKE:" + value)
    monkeypatch.setattr(encryption, "unprotect_secret", lambda value: value[len("FAKE:"):])
    monkeypatch.setattr(
        encryption, "get_paths", lambda: SimpleNamespace(config_dir=tmp_path / "config")
    )
    key = encryption.DatabaseKeyStore().provision(bytes(range(32)))
    source = tmp_path / "frozen-encrypted.db"
    engine = create_engine_for_path(source, encrypted=True, encryption_key=key)
    try:
        _populate(engine, source)
    finally:
        engine.dispose()
    original = source.read_bytes()
    assert not encryption.is_plaintext_sqlite_file(source)
    assert STUDENT_NAME.encode() not in original

    common = ["--source", str(source), "--report", str(tmp_path / "reports")]
    assert preflight_main(["preflight", *common]) == 0
    assert load_main([*common, "--as-of", AS_OF]) == 0
    assert reconcile_main([*common, "--as-of", AS_OF]) == 0

    assert _report(tmp_path / "reports")["mismatch_count"] == 0
    assert hashlib.sha256(source.read_bytes()).digest() == hashlib.sha256(original).digest()
    engine = create_engine(empty_target)
    try:
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT full_name, created_at FROM students WHERE id = 7"
            )).one() == (f"{STUDENT_NAME} 7", datetime(2026, 9, 1, 7, 0, 0, 7))
            assert connection.execute(text(
                "SELECT confirmed_at FROM financial_settlements WHERE id = 1"
            )).scalar_one() == CONFIRMED_AT
    finally:
        engine.dispose()


def test_a_database_upgraded_with_its_refunds_loads_and_reconciles(tmp_path, empty_target):
    """BUG-038: the way of the real data, from an older app version to PostgreSQL."""
    source = tmp_path / "older.db"
    sqlite3.connect(source).close()
    command.upgrade(get_alembic_config(source), BEFORE_NUMERIC)
    engine = create_engine_for_path(source)
    with engine.begin() as connection:
        expected = fill(connection)
    engine.dispose()
    upgrade_database_path_to_head(source)

    common = ["--source", str(source), "--plain", "--report", str(tmp_path / "reports")]
    assert preflight_main(["preflight", *common]) == 0
    assert load_main([*common, "--as-of", AS_OF]) == 0
    assert reconcile_main([*common, "--as-of", AS_OF]) == 0

    engine = create_engine(empty_target)
    try:
        with engine.connect() as connection:
            assert connection.execute(text(
                "SELECT count(*) FROM tuition_adjustments WHERE linked_income_id IS NOT NULL"
            )).scalar_one() == 3
            money = older_transfers.money_moved(connection)
            assert {row: money[row] for row in expected} == {
                row: value for row, (_, value) in expected.items()
            }
    finally:
        engine.dispose()


# --- Tampered target --------------------------------------------------------


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        pytest.param(
            f"UPDATE incomes SET amount = amount + 1 WHERE id = {PAID_INCOME_ID}",
            {
                ("row_content", "incomes", PAID_INCOME_ID, ("amount",)),
                ("ledger_total", None, NOVEMBER, "income.CASH"),
                ("ledger_total", None, "ALL_DATES", "income.CASH"),
                ("ledger_total", None, NOVEMBER, "income.CASH.UNCLASSIFIED"),
                ("ledger_total", None, "ALL_DATES", "income.CASH.UNCLASSIFIED"),
                ("ledger_total", None, "ALL_STATUSES", "income"),
                ("wallet_period", None, NOVEMBER, "CASH.realized_income"),
                ("wallet_period", None, NOVEMBER, "CASH.expected_closing"),
                ("outstanding_course_balances", None, 1, "paid"),
                ("outstanding_course_balances", None, 1, "outstanding"),
                ("outstanding_open_receivables", None, 1, "paid"),
                ("outstanding_open_receivables", None, 1, "outstanding"),
                ("outstanding_total", None, "ALL", "debt"),
            },
            id="money",
        ),
        pytest.param(
            f"UPDATE incomes SET invoice_status = 'INVOICED' WHERE id = {PAID_INCOME_ID}",
            {
                ("row_content", "incomes", PAID_INCOME_ID, ("invoice_status",)),
                ("ledger_total", None, NOVEMBER, "income.CASH.INVOICED"),
                ("ledger_total", None, "ALL_DATES", "income.CASH.INVOICED"),
                ("ledger_total", None, NOVEMBER, "income.CASH.UNCLASSIFIED"),
                ("ledger_total", None, "ALL_DATES", "income.CASH.UNCLASSIFIED"),
            },
            id="invoice-label",
        ),
        pytest.param(
            f"UPDATE financial_settlements SET status = 'CONFIRMED' WHERE id = {DRAFT_SETTLEMENT_ID}",
            {
                ("row_content", "financial_settlements", DRAFT_SETTLEMENT_ID, ("status",)),
                ("settlement_count", None, "DRAFT period=2026-11-01 confirmed=-", "MISSING_IN_TARGET"),
                ("settlement_count", None, "CONFIRMED period=2026-11-01 confirmed=-", "EXTRA_IN_TARGET"),
                # Closed, it opens with its own balances; as a draft it waits for October.
                ("wallet_shown", None, NOVEMBER, "CASH"),
                ("wallet_shown", None, NOVEMBER, "BANK"),
            },
            id="settlement-status",
        ),
        pytest.param(
            f"UPDATE students SET full_name = '{CHANGED_NAME}' WHERE id = 9",
            {("row_content", "students", 9, ("full_name",))},
            id="student-name",
        ),
        pytest.param(
            f"DELETE FROM expenses WHERE id = {SPENT_EXPENSE_ID}",
            {
                ("row_content", "expenses", SPENT_EXPENSE_ID, "MISSING_IN_TARGET"),
                ("row_count", None, "expenses", "rows"),
                ("ledger_total", None, NOVEMBER, "expense.CASH"),
                ("ledger_total", None, "ALL_DATES", "expense.CASH"),
                ("ledger_total", None, "ALL_STATUSES", "expense"),
                ("wallet_period", None, NOVEMBER, "CASH.realized_expense"),
                ("wallet_period", None, NOVEMBER, "CASH.expected_closing"),
            },
            id="deleted-row",
        ),
        pytest.param(
            f"UPDATE wallet_transfers SET amount = amount + 1 WHERE id = {MOVED_TRANSFER_ID}",
            {
                ("row_content", "wallet_transfers", MOVED_TRANSFER_ID, ("amount",)),
                ("ledger_total", None, NOVEMBER, "transfer_in.BANK"),
                ("ledger_total", None, "ALL_DATES", "transfer_in.BANK"),
                ("wallet_period", None, NOVEMBER, "CASH.transfer_out"),
                ("wallet_period", None, NOVEMBER, "CASH.expected_closing"),
                ("wallet_period", None, NOVEMBER, "BANK.transfer_in"),
                ("wallet_period", None, NOVEMBER, "BANK.expected_closing"),
            },
            id="wallet-transfer",
        ),
        pytest.param(
            "UPDATE students SET created_at = created_at + interval '1 microsecond' WHERE id = 5",
            {("row_content", "students", 5, ("created_at",))},
            id="one-microsecond",
        ),
        pytest.param(
            "INSERT INTO students (id, student_code, full_name, status) "
            f"VALUES (9000, 'HS9000', '{CHANGED_NAME}', 'ACTIVE')",
            {
                ("row_content", "students", 9000, "EXTRA_IN_TARGET"),
                ("row_count", None, "students", "rows"),
            },
            id="extra-row",
        ),
    ],
)
def test_tampered_target_exits_2_and_names_only_the_affected_items(
    loaded, target, tmp_path, capsys, statement, expected
):
    _execute(target, statement)
    exit_code, report = _reconcile(loaded.source, tmp_path / "reports")
    assert exit_code == 2
    assert report["status"] == "MISMATCHED"
    assert _locations(report) == expected

    output = capsys.readouterr()
    published = output.out + output.err + "".join(
        path.read_text(encoding="utf-8") for path in (tmp_path / "reports").iterdir()
    )
    for private in (STUDENT_NAME, CHANGED_NAME, "HS0009", "HS9000", target):
        assert private not in published
        assert json.dumps(private) not in published


def test_report_shows_source_and_target_values_for_money_and_status_only(
    loaded, target, tmp_path
):
    _execute(target, "UPDATE incomes SET amount = 151, note = 'riêng tư', status = 'VOIDED' WHERE id = 1")
    _, report = _reconcile(loaded.source, tmp_path / "reports")
    [row] = [item for item in report["mismatches"] if item["check"] == "row_content"]
    assert set(row["columns"]) == {"amount", "note", "status"}
    assert set(row["values"]) == {"amount", "status"}
    assert row["values"]["status"] == {"source": "ACTIVE", "target": "VOIDED"}
    assert {key: Decimal(value) for key, value in row["values"]["amount"].items()} == {
        "source": Decimal("150.25"), "target": Decimal("151"),
    }


def test_figure_the_app_refuses_to_compute_is_a_mismatch_without_the_value(
    loaded, target, tmp_path
):
    _execute(target, "UPDATE incomes SET payment_method = 'Ví lạ' WHERE id = 1")
    exit_code, report = _reconcile(loaded.source, tmp_path / "reports")
    assert exit_code == 2
    refused = [item for item in report["mismatches"] if item["reason"] == "NOT_COMPUTABLE"]
    assert {(item["check"], item["id"]) for item in refused} == {
        ("ledger_total", NOVEMBER), ("ledger_total", "ALL_DATES"), ("wallet_period", NOVEMBER),
    }
    assert all((item["source"], item["target"]) == (None, "ValueError") for item in refused)
    assert "Ví lạ" not in json.dumps(report, ensure_ascii=False)


# --- Safety -----------------------------------------------------------------


def test_target_snapshot_refuses_writes_and_ignores_concurrent_commits(target):
    engine = _target_engine(target)
    try:
        with _target_snapshot(engine) as connection:
            count = text("SELECT COUNT(*) FROM expenses")
            before = connection.execute(count).scalar_one()
            _execute(target, "DELETE FROM expenses WHERE id = 1")
            assert connection.execute(count).scalar_one() == before
            with pytest.raises(DBAPIError, match="read-only transaction"):
                connection.execute(text("DELETE FROM expenses"))
    finally:
        engine.dispose()


def test_truncated_outstanding_list_is_an_error(monkeypatch):
    monkeypatch.setattr(
        OutstandingService, "get_all_outstanding", lambda self, **kwargs: ([], 5)
    )
    with pytest.raises(MigrationLoadError, match="incomplete"):
        _outstanding_figures(None, OutstandingService.VIEW_COURSE_BALANCES, date(2026, 12, 1))


# --- Exit codes -------------------------------------------------------------


def _load_args(loaded, report_dir: Path) -> list[str]:
    return ["--source", str(loaded.source), "--plain", "--as-of", AS_OF, "--report", str(report_dir)]


def test_load_exits_2_when_the_committed_data_does_not_reconcile(
    loaded, empty_target, tmp_path, monkeypatch, capsys
):
    real_load = load_module.load_source_database

    def load_then_corrupt(*args, **kwargs):
        report = real_load(*args, **kwargs)
        _execute(empty_target, "UPDATE incomes SET amount = 1 WHERE id = 1")
        return report

    monkeypatch.setattr(load_module, "load_source_database", load_then_corrupt)
    assert load_main(_load_args(loaded, tmp_path / "reports")) == 2
    error = capsys.readouterr().err
    assert "WAS LOADED" in error
    assert "Do not use this target database" in error
    assert (tmp_path / "reports" / "load-report.json").is_file()


def test_reconcile_also_checks_the_files_of_the_server(empty_target, tmp_path, capsys):
    """TECH-110d: every row the app shows has a file the server can read."""
    source, files_dir = _plain_source(tmp_path / "frozen.db"), tmp_path / "server"
    content = b"%PDF-1.4 voucher"
    digest = hashlib.sha256(content).hexdigest()
    engine = create_engine(f"sqlite:///{source}")
    with Session(engine) as session:
        for number, deleted_at in ((1, None), (2, datetime(2026, 12, 1))):
            session.add(FinanceAttachment(
                id=number, entity_type="INCOME", entity_id=1, original_filename="a.pdf",
                stored_path=f"Finance/2026/11/{number}.pdf", mime_type="application/pdf",
                size_bytes=len(content), sha256=digest, deleted_at=deleted_at,
                uploaded_at=datetime(2026, 11, 1),
            ))
        session.add(Document(
            id=7, student_id=1, file_name="b.pdf", file_path=r"Attachment\HS0001\b.pdf"
        ))
        session.commit()
    engine.dispose()
    assert load_main([
        "--source", str(source), "--plain", "--as-of", AS_OF, "--report", str(tmp_path / "load"),
    ]) == 0
    capsys.readouterr()

    code, report = _reconcile(source, tmp_path / "without")
    assert (code, report["items_checked"]["attached_file"]) == (0, "NOT_CHECKED")
    assert "Attached files were NOT checked" in capsys.readouterr().out

    voucher = files_dir / "Attachment" / "Finance" / "2026" / "11" / "1.pdf"
    voucher.parent.mkdir(parents=True)
    voucher.write_bytes(b"damaged")
    code, report = _reconcile(source, tmp_path / "with", "--files-dir", str(files_dir))
    assert (code, report["items_checked"]["attached_file"]) == (2, 2)
    assert report["mismatches"] == [
        {"check": "attached_file", "kind": "income_voucher", "id": 1, "reason": "WRONG_SHA"},
        {"check": "attached_file", "kind": "student_document", "id": 7, "reason": "MISSING"},
    ]

    voucher.write_bytes(content)
    (files_dir / "Attachment" / "HS0001").mkdir()
    (files_dir / "Attachment" / "HS0001" / "b.pdf").write_bytes(b"anything")
    code, report = _reconcile(source, tmp_path / "again", "--files-dir", str(files_dir))
    assert (code, report["mismatches"]) == (0, [])


def _already_loaded(monkeypatch, loaded) -> None:
    report = json.loads((loaded.report_dir / "load-report.json").read_text(encoding="utf-8"))
    monkeypatch.setattr(load_module, "load_source_database", lambda *a, **k: report)


def test_load_exits_4_when_reconciliation_cannot_complete(
    loaded, target, tmp_path, monkeypatch, capsys
):
    _already_loaded(monkeypatch, loaded)

    def lost_connection(*args, **kwargs):
        raise RuntimeError(f"connection to {target} lost")

    monkeypatch.setattr(reconcile_module, "collect_figures", lost_connection)
    assert load_main(_load_args(loaded, tmp_path / "reports")) == 4
    error = capsys.readouterr().err
    assert "WAS LOADED" in error
    assert "did not complete" in error
    assert target not in error


@pytest.mark.parametrize(("tampered", "expected"), [(False, 3), (True, 2)])
def test_unwritable_reconcile_report_never_hides_a_mismatch(
    loaded, target, tmp_path, monkeypatch, tampered, expected
):
    if tampered:
        _execute(target, "UPDATE incomes SET amount = 1 WHERE id = 1")

    def disk_full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(reconcile_module, "write_reconcile_report", disk_full)
    arguments = _load_args(loaded, tmp_path / "reports")
    assert reconcile_main(arguments) == expected
    _already_loaded(monkeypatch, loaded)
    assert load_main(arguments) == expected


@pytest.mark.parametrize("command", ["preflight", "load", "reconcile", "files"])
def test_bad_arguments_exit_1_so_they_cannot_be_read_as_findings(monkeypatch, command):
    monkeypatch.setattr(sys, "argv", ["centermanager_migrate", command, "--unknown"])
    with pytest.raises(SystemExit) as error:
        runpy.run_module("centermanager_migrate", run_name="__main__")
    assert error.value.code == 1


def test_reconcile_exits_1_for_a_changed_source_or_unset_target(loaded, tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CM_MIGRATE_TARGET_URL", raising=False)
    assert reconcile_main(_load_args(loaded, tmp_path / "reports")) == 1
    assert "not set" in capsys.readouterr().err
    with pytest.raises(MigrationLoadError, match="not the file that was loaded"):
        reconcile_module.reconcile_databases(
            loaded.source, plain=True, expected_source_sha256="0" * 64
        )
