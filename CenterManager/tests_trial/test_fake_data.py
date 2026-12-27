"""What the trial data contain, and what an older trial gets on top of its own."""

from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "trial"))

import fake_data  # noqa: E402
from centermanager.database.base import Base  # noqa: E402
from centermanager.core.stored_files import resolve_stored_path  # noqa: E402
from centermanager.models.document import Document  # noqa: E402
from centermanager.models.employee import Employee  # noqa: E402
from centermanager.models.employee_document import EmployeeDocument  # noqa: E402
from centermanager.models.employee_schedule import (  # noqa: E402
    EmployeeScheduleAssignment,
    EmployeeScheduleRule,
    EmployeeScheduleWeek,
)
from centermanager.models.employee_work_registration import (  # noqa: E402
    EmployeeWorkRegistration,
    EmployeeWorkRegistrationBlock,
)
from centermanager.models.employee_work_registration_period import (  # noqa: E402
    EmployeeWorkRegistrationPeriod,
)
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry  # noqa: E402
from centermanager.models.expense import Expense  # noqa: E402
from centermanager.models.finance_attachment import FinanceAttachment  # noqa: E402
from centermanager.models.financial_settlement import FinancialSettlement  # noqa: E402
from centermanager.models.income import Income  # noqa: E402
from centermanager.models.role import Role  # noqa: E402
from centermanager.models.student import Student  # noqa: E402
from centermanager.models.teacher import Teacher  # noqa: E402
from centermanager.models.teacher_document import TeacherDocument  # noqa: E402
from centermanager.models.user import User  # noqa: E402
from centermanager.models.wallet_transfer import WalletTransfer  # noqa: E402

TODAY = date(2026, 12, 2)
STAFF = (
    EmployeeWorkRegistrationBlock, EmployeeWorkRegistration, EmployeeWorkRegistrationPeriod,
    EmployeeWorkingTimeEntry, EmployeeScheduleAssignment, EmployeeScheduleWeek,
    EmployeeScheduleRule, Employee,
)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


@pytest.fixture
def files(tmp_path) -> Path:
    return tmp_path / "Attachment"


def _count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def _state(db) -> tuple:
    return tuple(_count(db, model) for model in (User, Student, Income, Expense, *STAFF))


def test_a_new_trial_has_an_accountant_and_books_of_several_periods(db, files) -> None:
    fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    role = db.scalar(select(Role.name).join(User, User.role_id == Role.id).where(
        User.username == "ketoan"))
    assert role == "finance"
    incomes, expenses = db.scalars(select(Income)).all(), db.scalars(select(Expense)).all()
    assert all(item.finance_period_start == item.payment_date.replace(day=1) for item in incomes)
    assert all(item.payment_date <= TODAY for item in [*incomes, *expenses])
    for items in (incomes, expenses):
        assert {item.payment_date.replace(day=1) for item in items} >= {
            date(2026, month, 1) for month in (9, 10, 11, 12)}
    # Income with an invoice, without one, and from before the question was asked.
    assert {item.invoice_status for item in incomes} == {"INVOICED", "NOT_INVOICED", None}

    before = _state(db)
    assert "giữ nguyên" in fake_data.fill(db, "a password", TODAY, files)
    assert _state(db) == before


def test_an_older_trial_keeps_its_data_and_gets_the_books(db, files) -> None:
    fake_data.fill(db, "a password", TODAY, files)
    # As the version without Finance left it, plus what the PO entered.
    db.query(User).filter(User.username == "ketoan").delete()
    db.query(Expense).delete()
    db.query(Income).filter(Income.income_type == "Other").delete()
    db.query(Income).update({"finance_period_start": None})
    db.add(Student(student_code="PO1", full_name="Entered by the PO", status="ACTIVE"))
    db.commit()
    users, students, tuition, _none, *staff = _state(db)
    paid = db.scalar(select(func.sum(Income.amount)))
    hashes = dict(db.execute(select(User.username, User.password_hash)).all())

    fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    books = fake_data.MONTHS_OF_BOOKS
    assert _state(db) == (users + 1, students, tuition + 2 * books, 3 * books + 1, *staff)
    assert db.scalar(select(func.sum(Income.amount)).where(
        Income.income_type == "Tuition")) == paid > Decimal(0)
    assert db.scalar(select(func.count()).select_from(Income).where(
        Income.finance_period_start.is_(None))) == 0
    after = dict(db.execute(select(User.username, User.password_hash)).all())
    assert {name: after[name] for name in hashes} == hashes, "no password was changed"


def test_a_new_trial_has_staff_with_a_week_to_plan(db, files) -> None:
    fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    accounts = db.scalars(select(User.username).join(Employee, Employee.user_id == User.id)).all()
    assert sorted(accounts) == ["giaovien", "letan", "quanly"], "an administrator is no employee"
    monday = date(2026, 11, 30)
    assert set(db.scalars(select(EmployeeScheduleWeek.week_start))) == {date(2026, 11, 23), monday}
    period = db.scalars(select(EmployeeWorkRegistrationPeriod)).one()
    assert (period.week_start, period.status) == (date(2026, 12, 7), "OPEN")
    registration = db.scalars(select(EmployeeWorkRegistration)).unique().one()
    assert registration.status == "SUBMITTED"
    assert db.get(Employee, registration.employee_id).user_id is None
    hours = db.scalars(select(EmployeeWorkingTimeEntry)).all()
    assert {item.status for item in hours} == {"BOOKED", "APPROVED"}
    assert all(item.work_date < TODAY for item in hours)


def test_a_trial_without_staff_gets_them_once(db, files) -> None:
    fake_data.fill(db, "a password", TODAY, files)
    complete = _state(db)
    for model in (EmployeeDocument, *STAFF):
        db.query(model).delete()
    db.query(Teacher).filter(Teacher.teacher_code == "GV002").delete()
    # The server made this profile when the teacher first used the trial.
    teacher = db.scalar(select(User).where(User.username == "giaovien"))
    db.add(Employee(employee_code="EMP-00001", full_name="Changed by the PO", user_id=teacher.id))
    db.commit()

    message = fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    assert "nhân viên" in message and "ketoan" not in message
    assert _state(db) == complete
    kept = db.scalars(select(Employee).where(Employee.user_id == teacher.id)).one()
    assert kept.full_name == "Changed by the PO"
    assert _count(db, Teacher) == 2
    assert "giữ nguyên" in fake_data.fill(db, "a password", TODAY, files)
    assert _state(db) == complete


def test_an_older_trial_gets_wallet_transfers_once_and_not_in_a_closed_month(db, files) -> None:
    fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    transfers = db.scalars(select(WalletTransfer)).all()
    assert len(transfers) == 2 * fake_data.MONTHS_OF_BOOKS
    assert all(item.transfer_date <= TODAY for item in transfers)
    assert {item.from_wallet for item in transfers} == {"CASH", "BANK"}

    db.query(WalletTransfer).delete()
    db.add(FinancialSettlement(
        finance_period_start=date(2026, 10, 1), finance_period_end=date(2026, 10, 31),
        status="CONFIRMED",
    ))
    db.commit()
    before = _state(db)
    message = fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    assert "hai ví" in message and "nhân viên" not in message and _state(db) == before
    months = {item.transfer_date.month for item in db.scalars(select(WalletTransfer))}
    assert months == {9, 11, 12}
    assert "giữ nguyên" in fake_data.fill(db, "a password", TODAY, files)


STORED = {
    Document: "file_path", Student: "profile_image_path", TeacherDocument: "file_path",
    EmployeeDocument: "relative_path", FinanceAttachment: "stored_path",
}


def _stored_files(db, files: Path) -> list[Path]:
    paths = [
        resolve_stored_path(files, getattr(row, column))
        for model, column in STORED.items() for row in db.scalars(select(model)).unique()
        if getattr(row, column) is not None
    ]
    assert all(path.read_bytes().startswith((b"%PDF-", b"\x89PNG\r\n")) for path in paths)
    return sorted(paths)


def test_an_older_trial_gets_documents_and_vouchers_once(db, files) -> None:
    fake_data.fill(db, "a password", TODAY, files)
    assert all(_count(db, model) for model in STORED)
    for model in set(STORED) - {Student}:
        db.query(model).delete()
    db.query(Student).update({"profile_image_path": None})
    db.commit()
    before = _state(db)

    message = fake_data.fill(db, "a password", TODAY, files)
    db.commit()
    assert "chứng từ" in message and "nhân viên," not in message
    assert _state(db) == before
    added = _stored_files(db, files)
    assert len(added) == len(set(added)) == 3 + 3 + 1 + 2 + 7
    # A voucher that the PO removed is hidden, so the files do not come back.
    db.query(FinanceAttachment).update({"deleted_at": func.now()})
    db.query(Document).delete()
    assert "giữ nguyên" in fake_data.fill(db, "a password", TODAY, files)
    assert _count(db, Document) == 0
