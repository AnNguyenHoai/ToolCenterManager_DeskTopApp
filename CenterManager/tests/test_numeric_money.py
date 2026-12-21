"""Exact money persistence and aggregation for Income and Expense."""

from datetime import date
from decimal import Decimal

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from centermanager.database.base import Base
from centermanager.models.expense import Expense
from centermanager.models.income import Income
from centermanager.repositories.expense_repository import ExpenseRepository
from centermanager.repositories.income_repository import IncomeRepository


def test_income_and_expense_persist_numeric_money_without_float_drift(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'numeric-money.db'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            income = Income(
                amount=Decimal("875000.5"),
                income_type="Other",
                payment_method="CASH",
                payment_date=date(2026, 12, 1),
            )
            expense = Expense(
                category="Office Supply",
                description="Test decimal amount",
                amount=Decimal("875000.5"),
                payment_method="CASH",
                status="Completed",
                payment_date=date(2026, 12, 1),
            )
            session.add_all([income, expense])
            session.commit()
            income_id, expense_id = income.id, expense.id

        with Session(engine) as session:
            persisted_income = session.get(Income, income_id)
            persisted_expense = session.get(Expense, expense_id)
            assert isinstance(persisted_income.amount, Decimal)
            assert isinstance(persisted_expense.amount, Decimal)
            assert persisted_income.amount == Decimal("875000.5000")
            assert persisted_expense.amount == Decimal("875000.5000")
    finally:
        engine.dispose()


def test_income_and_expense_aggregates_use_decimal_arithmetic(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'numeric-sums.db'}")
    Base.metadata.create_all(engine)
    try:
        with Session(engine) as session:
            session.add_all(
                [
                    Income(
                        amount=Decimal("0.1"),
                        income_type="Other",
                        payment_method="CASH",
                        payment_date=date(2026, 12, 1),
                    ),
                    Income(
                        amount=Decimal("0.2"),
                        income_type="Other",
                        payment_method="CASH",
                        payment_date=date(2026, 12, 1),
                    ),
                    Expense(
                        category="Office Supply",
                        description="First fractional expense",
                        amount=Decimal("0.1"),
                        payment_method="CASH",
                        status="Completed",
                        payment_date=date(2026, 12, 1),
                    ),
                    Expense(
                        category="Office Supply",
                        description="Second fractional expense",
                        amount=Decimal("0.2"),
                        payment_method="CASH",
                        status="Completed",
                        payment_date=date(2026, 12, 1),
                    ),
                ]
            )
            session.commit()

            income_repo = IncomeRepository(session)
            expense_repo = ExpenseRepository(session)
            income_total = income_repo.sum_records()
            expense_total = expense_repo.sum_filtered_amount()

            assert isinstance(income_total, Decimal)
            assert isinstance(expense_total, Decimal)
            assert income_total == Decimal("0.3000")
            assert expense_total == Decimal("0.3000")
            assert income_repo.aggregate_active_amounts_by_payment_method(
                date_from=date(2026, 12, 1), date_to=date(2026, 12, 1)
            ) == [("CASH", Decimal("0.3000"))]
            assert expense_repo.aggregate_realized_amounts_by_payment_method(
                date_from=date(2026, 12, 1), date_to=date(2026, 12, 1)
            ) == [("CASH", Decimal("0.3000"))]
            assert Decimal("0.1") + Decimal("0.2") == Decimal("0.3")
    finally:
        engine.dispose()
