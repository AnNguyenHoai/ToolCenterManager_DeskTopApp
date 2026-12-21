"""SQLite forward migration for exact Income and Expense money columns."""

from decimal import Decimal
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

from centermanager.models.expense import Expense
from centermanager.models.income import Income

ROOT = Path(__file__).resolve().parents[1]


def test_sqlite_numeric_migration_preserves_existing_money_values(migration_db_path):
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option(
        "sqlalchemy.url",
        f"sqlite:///{Path(migration_db_path).as_posix()}",
    )

    command.upgrade(config, "1e10a046")
    engine = create_engine(f"sqlite:///{Path(migration_db_path).as_posix()}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO incomes "
                    "(amount, income_type, payment_method, payment_date) "
                    "VALUES (:amount, 'Other', 'CASH', '2026-12-01')"
                ),
                {"amount": 875000.5},
            )
            connection.execute(
                text(
                    "INSERT INTO expenses "
                    "(category, description, amount, payment_method, status, payment_date) "
                    "VALUES ('Office Supply', 'Legacy fractional value', :amount, "
                    "'CASH', 'Completed', '2026-12-01')"
                ),
                {"amount": 875000.5},
            )

        command.upgrade(config, "head")

        columns = {
            table: {column["name"]: column["type"] for column in inspect(engine).get_columns(table)}
            for table in ("incomes", "expenses")
        }
        assert "NUMERIC(14, 4)" in str(columns["incomes"]["amount"]).upper()
        assert "NUMERIC(14, 4)" in str(columns["expenses"]["amount"]).upper()

        with Session(engine) as session:
            income = session.query(Income).one()
            expense = session.query(Expense).one()
            assert income.amount == Decimal("875000.5000")
            assert expense.amount == Decimal("875000.5000")
    finally:
        engine.dispose()
