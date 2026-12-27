"""Class transfers made before BUG-036, for the migration tests of both databases.

``tests/test_bug_036_migration.py`` (SQLite) and ``test_refund_credit.py`` (PostgreSQL)
store the same rows and expect the same shares of real money.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

import sqlalchemy as sa

MOMENT = datetime(2026, 12, 10, 9, 0, 0)
BEFORE, AFTER = MOMENT - timedelta(days=2), MOMENT + timedelta(days=2)
M = Decimal("1000000")

# name: (payments, credits, amount moved, recorded prepaid credit, expected money)
# A payment is (amount, created, last updated, status); a credit is (amount, created).
CASES = {
    "in proportion": ([(2 * M, BEFORE, BEFORE, "ACTIVE")], [("400000", BEFORE)],
                      "900000", "1800000", "750000"),
    "odd amounts": ([(M, BEFORE, BEFORE, "ACTIVE")], [("500000.25", BEFORE)],
                    "100000", "1500000.25", "66666.6555"),
    "no discount, payment voided since": ([(M, BEFORE, AFTER, "VOIDED")], [], "300000", "300000", "300000"),
    "discount given later": ([(M, BEFORE, BEFORE, "ACTIVE")], [("400000", AFTER)], "300000", "300000", "300000"),
    "only a discount": ([], [("400000", BEFORE)], "400000", "400000", "0"),
    "nothing moved": ([(M, BEFORE, AFTER, "ACTIVE")], [("400000", BEFORE)], "0", "0", "0"),
    "refunded before": ([(2 * M, BEFORE, BEFORE, "ACTIVE"), (-M, BEFORE, BEFORE, "ACTIVE"),
                         (9 * M, BEFORE, BEFORE, "VOIDED"), (M, AFTER, AFTER, "ACTIVE")],
                        [("400000", BEFORE)], "1400000", "1400000", "1000000"),
    "refunded too much before": ([(2 * M, BEFORE, BEFORE, "ACTIVE"), ("-2200000", BEFORE, BEFORE, "ACTIVE")],
                                 [("400000", BEFORE)], "200000", "200000", "0"),
    "payment edited since": ([(M, BEFORE, AFTER, "ACTIVE")], [("400000", BEFORE)], "300000", "300000", None),
    "discount in the same second": ([(M, BEFORE, BEFORE, "ACTIVE")], [("400000", MOMENT)],
                                    "300000", "300000", None),
    "balance not explained": ([(M, BEFORE, BEFORE, "ACTIVE")], [("400000", BEFORE)],
                              "300000", "1500000", None),
}
# A second transfer of the student, with the whole amount that the first one moved.
MOVED_AGAIN = {"in proportion": "750000", "payment edited since": None}


def store(connection) -> dict[int, tuple[str, Decimal | None]]:
    """Insert the rows; return {transfer id: (case, expected money)}."""
    metadata = sa.MetaData()
    metadata.reflect(connection)
    ids = {"enrollments": 0, "incomes": 0, "tuition_adjustments": 0, "enrollment_transfers": 0}

    def add(table: str, **values) -> int:
        if table in ids:
            ids[table] += 1
            values["id"] = ids[table]
        connection.execute(metadata.tables[table].insert().values(**values))
        return values["id"]

    def credit(enrollment_id: int, amount, created: datetime, origin: int | None = None) -> int:
        return add("tuition_adjustments", enrollment_id=enrollment_id, kind="CREDIT_ADJUSTMENT",
                   amount=Decimal(amount), adjustment_date=created.date(), reason="Discount",
                   idempotency_key=f"credit-{ids['tuition_adjustments']}", origin_adjustment_id=origin,
                   created_at=created, updated_at=created)

    def enrollment(student: int) -> int:
        return add("enrollments", student_id=student, class_name="Class", status="WITHDRAWN",
                   start_date=date(2026, 12, 1), billing_policy_version="attendance_v2")

    def transfer(source: int, student: int, amount, prepaid, moment: datetime) -> tuple[int, int]:
        target = enrollment(student)
        return target, add(
            "enrollment_transfers", source_enrollment_id=source, target_enrollment_id=target,
            idempotency_key=f"move-{source}", transferred_credit=Decimal(amount),
            source_balance_before=-Decimal(prepaid), reason="Level", transferred_at=moment,
            created_at=moment, updated_at=moment,
        )

    expected = {}
    for student, (name, (payments, credits, amount, prepaid, money)) in enumerate(CASES.items(), 1):
        add("students", id=student, student_code=f"HS-{student}", full_name=name, status="ACTIVE")
        source = enrollment(student)
        for value, created, updated, status in payments:
            income = add("incomes", student_id=student, enrollment_id=source, amount=Decimal(value),
                         income_type="Tuition", payment_method="CASH", payment_date=created.date(),
                         status=status, created_at=created, updated_at=updated)
            if Decimal(value) < 0:
                add("tuition_adjustments", enrollment_id=source, linked_income_id=income,
                    kind="REFUND", amount=-Decimal(value), adjustment_date=created.date(),
                    wallet="CASH", reason="Stops", idempotency_key=f"refund-{income}",
                    created_at=created, updated_at=created)
        for value, created in credits:
            credit(source, value, created)
        target, row = transfer(source, student, amount, prepaid, MOMENT)
        expected[row] = name, None if money is None else Decimal(money)
        if name in MOVED_AGAIN:
            again = MOVED_AGAIN[name]
            _, row = transfer(target, student, amount, amount, MOMENT + timedelta(days=1))
            expected[row] = f"{name}, moved again", None if again is None else Decimal(again)
    # One credit refers to another, which the rebuilt SQLite table must keep.
    origin = credit(target, "10", AFTER)
    credit(target, "20", AFTER, origin)
    return expected


def snapshot(connection) -> dict[str, list]:
    """Every ledger row, without the columns that later revisions add."""
    metadata = sa.MetaData()
    metadata.reflect(connection)
    return {
        name: connection.execute(
            sa.select(*[
                column for column in metadata.tables[name].columns
                if column.name not in ("transferred_cash", "invoice_status")
            ]).order_by(metadata.tables[name].c.id)
        ).all()
        for name in ("incomes", "tuition_adjustments", "enrollment_transfers")
    }


def money_moved(connection) -> dict[int, Decimal | None]:
    table = sa.table("enrollment_transfers", sa.column("id", sa.Integer),
                     sa.column("transferred_cash", sa.Numeric(14, 4)))
    return {row.id: row.transferred_cash for row in connection.execute(sa.select(table))}
