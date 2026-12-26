"""Take the discount back with a refund, and record the money in a class transfer.

Revision ID: bug036_credit_reversal
Revises: tech107b_center_settings

BUG-036 (D-028). ``migrations/versions/1e10a048_refund_credit_reversal.py`` does the same
for SQLite.
"""
from decimal import ROUND_DOWN, Decimal

from alembic import op
import sqlalchemy as sa

revision = "bug036_credit_reversal"
down_revision = "tech107b_center_settings"
branch_labels = None
depends_on = None

_REFUND = (
    "(kind = 'REFUND' AND linked_income_id IS NOT NULL AND wallet IS NOT NULL AND origin_adjustment_id IS NULL)"
)
_CREDIT = (
    "(kind = 'CREDIT_ADJUSTMENT' AND linked_income_id IS NULL AND wallet IS NULL AND origin_income_id IS NULL)"
)
_REVERSAL = (
    "(kind = 'CREDIT_REVERSAL' AND linked_income_id IS NULL AND wallet IS NULL AND origin_income_id IS NULL "
    "AND origin_adjustment_id IS NOT NULL)"
)

_adjustments = sa.table(
    "tuition_adjustments",
    sa.column("id", sa.Integer), sa.column("enrollment_id", sa.Integer),
    sa.column("kind", sa.String),
    sa.column("amount", sa.Numeric(14, 4)), sa.column("created_at", sa.DateTime),
)
_transfers = sa.table(
    "enrollment_transfers",
    sa.column("id", sa.Integer), sa.column("source_enrollment_id", sa.Integer),
    sa.column("target_enrollment_id", sa.Integer),
    sa.column("transferred_credit", sa.Numeric(14, 4)),
    sa.column("transferred_cash", sa.Numeric(14, 4)),
    sa.column("source_balance_before", sa.Numeric(14, 4)), sa.column("created_at", sa.DateTime),
)
_incomes = sa.table(
    "incomes",
    sa.column("enrollment_id", sa.Integer), sa.column("income_type", sa.String),
    sa.column("amount", sa.Numeric(14, 4)), sa.column("status", sa.String),
    sa.column("deleted_at", sa.DateTime), sa.column("created_at", sa.DateTime),
    sa.column("updated_at", sa.DateTime),
)


def _replace_checks(kinds: str, *shapes: str) -> None:
    for name, condition in (
        ("ck_tuition_adjustment_kind", f"kind IN ({kinds})"),
        ("ck_tuition_adjustment_shape", " OR ".join(shapes)),
    ):
        op.drop_constraint(name, "tuition_adjustments", type_="check")
        op.create_check_constraint(name, "tuition_adjustments", condition)


def _money_moved(bind, transfer, incoming) -> Decimal | None:
    """The real money in one older transfer, from the rows that existed before it.

    None when they do not prove it: such a refund is refused rather than guessed.
    """
    amount = transfer.transferred_credit
    if amount == 0:
        return Decimal("0")
    cash = credit = Decimal("0")
    if incoming is not None:
        moved_in, money_in = incoming
        if money_in is None:
            return None
        cash, credit = money_in, moved_in - money_in
    moment = transfer.created_at
    for row in bind.execute(sa.select(_adjustments.c.amount, _adjustments.c.created_at).where(
        _adjustments.c.enrollment_id == transfer.source_enrollment_id,
        _adjustments.c.kind == "CREDIT_ADJUSTMENT",
    )):
        if row.created_at == moment:
            return None  # The order within one moment is not recorded.
        if row.created_at < moment:
            credit += row.amount
    if credit == 0:
        return amount  # No discount: all of it is money, whatever happened to the payments.
    for row in bind.execute(sa.select(_incomes).where(
        _incomes.c.enrollment_id == transfer.source_enrollment_id,
        _incomes.c.income_type == "Tuition",
    )):
        if row.created_at > moment:
            continue
        if row.created_at == moment or row.updated_at >= moment:
            return None  # Edited or voided since; its amount at that time is not known.
        if row.status == "ACTIVE" and row.deleted_at is None:
            cash += row.amount
    if cash <= 0:
        return Decimal("0")
    total = cash + credit
    if total < max(amount, -transfer.source_balance_before):
        return None  # The rows do not explain the balance that was recorded.
    return (amount * cash / total).quantize(Decimal("0.0001"), rounding=ROUND_DOWN)


def _record_money_of_older_transfers() -> None:
    bind = op.get_bind()
    received = {}  # A target exists only since its transfer, so the source comes first by id.
    for transfer in bind.execute(sa.select(_transfers).order_by(_transfers.c.id)).all():
        money = _money_moved(bind, transfer, received.get(transfer.source_enrollment_id))
        received[transfer.target_enrollment_id] = (transfer.transferred_credit, money)
        bind.execute(
            sa.update(_transfers).where(_transfers.c.id == transfer.id)
            .values(transferred_cash=money)
        )


def upgrade() -> None:
    _replace_checks("'REFUND', 'CREDIT_ADJUSTMENT', 'CREDIT_REVERSAL'", _REFUND, _CREDIT, _REVERSAL)
    op.add_column("enrollment_transfers", sa.Column("transferred_cash", sa.Numeric(14, 4), nullable=True))
    _record_money_of_older_transfers()


def downgrade() -> None:
    if op.get_bind().execute(
        sa.select(sa.func.count()).select_from(_adjustments)
        .where(_adjustments.c.kind == "CREDIT_REVERSAL")
    ).scalar_one():
        raise RuntimeError("Refunds have taken credit back; the older schema cannot hold those rows.")
    op.drop_column("enrollment_transfers", "transferred_cash")
    _replace_checks("'REFUND', 'CREDIT_ADJUSTMENT'", _REFUND, _CREDIT)
