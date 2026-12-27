"""Record whether an income was issued an invoice.

Revision ID: feat017_income_invoice
Revises: feat014_wallet_transfers

FEAT-017. Income from before is unclassified (NULL), and a settlement closed before
has no split (NULL, not 0). Neither is guessed.
``migrations/versions/1e10a051_income_invoice_status.py`` does the same for SQLite.
"""
from alembic import op
import sqlalchemy as sa

revision = "feat017_income_invoice"
down_revision = "feat014_wallet_transfers"
branch_labels = None
depends_on = None

_SETTLEMENT_COLUMNS = (
    "income_invoiced_cash", "income_invoiced_bank",
    "income_not_invoiced_cash", "income_not_invoiced_bank",
    "income_unclassified_cash", "income_unclassified_bank",
)


def upgrade() -> None:
    op.add_column("incomes", sa.Column("invoice_status", sa.String(length=20), nullable=True))
    op.create_check_constraint(
        "ck_income_invoice_status", "incomes", "invoice_status IN ('INVOICED', 'NOT_INVOICED')"
    )
    for name in _SETTLEMENT_COLUMNS:
        op.add_column("financial_settlements", sa.Column(name, sa.Numeric(14, 2), nullable=True))


def downgrade() -> None:
    if op.get_bind().execute(
        sa.text("SELECT COUNT(*) FROM incomes WHERE invoice_status IS NOT NULL")
    ).scalar_one():
        raise RuntimeError("Income is labelled by invoice; the older schema cannot hold it.")
    for name in reversed(_SETTLEMENT_COLUMNS):
        op.drop_column("financial_settlements", name)
    op.drop_constraint("ck_income_invoice_status", "incomes", type_="check")
    op.drop_column("incomes", "invoice_status")
