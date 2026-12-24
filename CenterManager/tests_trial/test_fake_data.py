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
from centermanager.models.expense import Expense  # noqa: E402
from centermanager.models.income import Income  # noqa: E402
from centermanager.models.role import Role  # noqa: E402
from centermanager.models.student import Student  # noqa: E402
from centermanager.models.user import User  # noqa: E402

TODAY = date(2026, 12, 2)


@pytest.fixture
def db():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    engine.dispose()


def _count(db, model) -> int:
    return db.scalar(select(func.count()).select_from(model))


def _state(db) -> tuple:
    return tuple(_count(db, model) for model in (User, Student, Income, Expense))


def test_a_new_trial_has_an_accountant_and_books_of_several_periods(db) -> None:
    fake_data.fill(db, "a password", TODAY)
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

    before = _state(db)
    assert "giữ nguyên" in fake_data.fill(db, "a password", TODAY)
    assert _state(db) == before


def test_an_older_trial_keeps_its_data_and_gets_the_books(db) -> None:
    fake_data.fill(db, "a password", TODAY)
    # As the version without Finance left it, plus what the PO entered.
    db.query(User).filter(User.username == "ketoan").delete()
    db.query(Expense).delete()
    db.query(Income).filter(Income.income_type == "Other").delete()
    db.query(Income).update({"finance_period_start": None})
    db.add(Student(student_code="PO1", full_name="Entered by the PO", status="ACTIVE"))
    db.commit()
    users, students, tuition, _none = _state(db)
    paid = db.scalar(select(func.sum(Income.amount)))
    hashes = dict(db.execute(select(User.username, User.password_hash)).all())

    fake_data.fill(db, "a password", TODAY)
    db.commit()
    books = fake_data.MONTHS_OF_BOOKS
    assert _state(db) == (users + 1, students, tuition + 2 * books, 3 * books + 1)
    assert db.scalar(select(func.sum(Income.amount)).where(
        Income.income_type == "Tuition")) == paid > Decimal(0)
    assert db.scalar(select(func.count()).select_from(Income).where(
        Income.finance_period_start.is_(None))) == 0
    after = dict(db.execute(select(User.username, User.password_hash)).all())
    assert {name: after[name] for name in hashes} == hashes, "no password was changed"
