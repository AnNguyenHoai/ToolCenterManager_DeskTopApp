"""Two rows in every table of any schema revision, so that a migration has something to lose."""
from __future__ import annotations

from datetime import date, datetime, time

import sqlalchemy as sa

# Above the ids that migrations use for the permissions they add.
FIRST, SECOND = 901, 902
MOMENT = datetime(2026, 11, 2, 8, 30)

# Values that a CHECK constraint or a migration asks for: {(table, column): (row 1, row 2)}.
SPECIAL = {
    ("enrollments", "discount_type"): ("PERCENT", "FIXED"),
    ("enrollments", "discount_value"): (10, 500),
    ("financial_settlements", "status"): ("CONFIRMED", "DRAFT"),
    ("incomes", "invoice_status"): ("INVOICED", "NOT_INVOICED"),
    ("tuition_adjustments", "kind"): ("REFUND", "CREDIT_ADJUSTMENT"),
    ("tuition_adjustments", "linked_income_id"): (FIRST, None),
    ("tuition_adjustments", "origin_income_id"): (SECOND, None),
    ("tuition_adjustments", "wallet"): ("CASH", None),
    ("wallet_transfers", "from_wallet"): ("CASH", "BANK"),
    ("wallet_transfers", "to_wallet"): ("BANK", "CASH"),
    ("wallet_transfers", "status"): ("ACTIVE", "VOIDED"),
    ("enrollment_transfers", "target_enrollment_id"): (SECOND, FIRST),
}


def _value(table: sa.Table, column: sa.Column, number: int):
    if (table.name, column.name) in SPECIAL:
        return SPECIAL[table.name, column.name][number - 1]
    if column.foreign_keys:
        parent = next(iter(column.foreign_keys)).column.table
        # The first row of a table cannot refer to itself: that is no history that exists.
        if parent is table:
            return FIRST if number == 2 else None
        return FIRST + number - 1
    kind = column.type
    if column.primary_key or (isinstance(column.type, sa.Integer) and column.name.endswith("_id")):
        # Older revisions keep some references without a constraint.
        return FIRST + number - 1
    if isinstance(kind, sa.Boolean):
        return True
    if isinstance(kind, sa.Integer):
        return number
    if isinstance(kind, (sa.Numeric, sa.Float)):
        return number * 1000 + 0.25
    if isinstance(kind, sa.DateTime):
        return MOMENT
    if isinstance(kind, sa.Date):
        return date(2026, 11, number)
    if isinstance(kind, sa.Time):
        return time(8 + number)
    if isinstance(kind, (sa.String, sa.Text)):
        return f"{column.name}{number}"[: getattr(kind, "length", None) or 40]
    if isinstance(kind, sa.JSON):
        return {}
    raise AssertionError(f"No sample value for {table.name}.{column.name}: {kind!r}")


def add_sample_rows(connection) -> None:
    """Fill every column of every table, with foreign keys enforced as in the app."""
    metadata = sa.MetaData()
    metadata.reflect(connection)
    for table in metadata.sorted_tables:
        if table.name == "alembic_version":
            continue
        for number in (1, 2):
            connection.execute(table.insert().values(
                {column.name: _value(table, column, number) for column in table.columns}
            ))
