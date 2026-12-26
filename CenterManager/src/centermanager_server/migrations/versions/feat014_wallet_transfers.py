"""Record money moved between the Cash and the Bank wallet.

Revision ID: feat014_wallet_transfers
Revises: feat010_enrollment_manage

FEAT-014. Settlements closed before it held no transfer, so their new columns are 0.
``migrations/versions/1e10a050_wallet_transfers.py`` does the same for SQLite.
"""
from alembic import op
import sqlalchemy as sa

revision = "feat014_wallet_transfers"
down_revision = "feat010_enrollment_manage"
branch_labels = None
depends_on = None

_SETTLEMENT_COLUMNS = (
    "transfer_in_cash", "transfer_out_cash", "transfer_in_bank", "transfer_out_bank",
)


def upgrade() -> None:
    op.create_table(
        "wallet_transfers",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=120), nullable=True),
        sa.Column("transfer_date", sa.Date(), nullable=False),
        sa.Column("finance_period_id", sa.Integer(), nullable=False),
        sa.Column("from_wallet", sa.String(length=10), nullable=False),
        sa.Column("to_wallet", sa.String(length=10), nullable=False),
        sa.Column("amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="ACTIVE", nullable=False),
        sa.Column("created_by", sa.String(length=100), nullable=True),
        sa.Column("voided_at", sa.DateTime(), nullable=True),
        sa.Column("voided_by", sa.String(length=100), nullable=True),
        sa.Column("void_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.CheckConstraint("amount > 0", name="ck_wallet_transfer_amount"),
        sa.CheckConstraint(
            "from_wallet IN ('CASH', 'BANK') AND to_wallet IN ('CASH', 'BANK') "
            "AND from_wallet <> to_wallet",
            name="ck_wallet_transfer_wallets",
        ),
        sa.CheckConstraint("status IN ('ACTIVE', 'VOIDED')", name="ck_wallet_transfer_status"),
        sa.ForeignKeyConstraint(["finance_period_id"], ["finance_periods.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("idempotency_key"),
    )
    op.create_index("ix_wallet_transfers_transfer_date", "wallet_transfers", ["transfer_date"])
    op.create_index("ix_wallet_transfers_finance_period_id", "wallet_transfers", ["finance_period_id"])
    for name in _SETTLEMENT_COLUMNS:
        op.add_column(
            "financial_settlements",
            sa.Column(name, sa.Numeric(14, 2), server_default="0", nullable=False),
        )


def downgrade() -> None:
    if op.get_bind().execute(sa.text("SELECT COUNT(*) FROM wallet_transfers")).scalar_one():
        raise RuntimeError("Wallet transfers are recorded; the older schema cannot hold them.")
    for name in reversed(_SETTLEMENT_COLUMNS):
        op.drop_column("financial_settlements", name)
    op.drop_table("wallet_transfers")
