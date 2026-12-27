"""Record whether an income was issued an invoice.

Revision ID: 1e10a051
Revises: 1e10a050

FEAT-017. Income from before is unclassified (NULL), and a settlement closed before
has no split (NULL, not 0). Neither is guessed.
``src/centermanager_server/migrations/versions/feat017_income_invoice.py`` does the
same for PostgreSQL.
"""
from alembic import op
import sqlalchemy as sa

revision = "1e10a051"
down_revision = "1e10a050"
branch_labels = None
depends_on = None

_SETTLEMENT_COLUMNS = (
    "income_invoiced_cash", "income_invoiced_bank",
    "income_not_invoiced_cash", "income_not_invoiced_bank",
    "income_unclassified_cash", "income_unclassified_bank",
)


def upgrade() -> None:
    # Written out, because SQLite adds a constraint only together with its column.
    op.execute(
        "ALTER TABLE incomes ADD COLUMN invoice_status VARCHAR(20) "
        "CONSTRAINT ck_income_invoice_status "
        "CHECK (invoice_status IN ('INVOICED', 'NOT_INVOICED'))"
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
    op.drop_column("incomes", "invoice_status")
