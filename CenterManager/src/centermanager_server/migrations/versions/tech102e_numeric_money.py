"""Convert Income and Expense amounts to exact numeric money values.

Revision ID: tech102e_numeric_money
Revises: tech102e_pg_base
"""

from alembic import op
import sqlalchemy as sa

revision = "tech102e_numeric_money"
down_revision = "tech102e_pg_base"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "incomes",
        "amount",
        existing_type=sa.Float(),
        type_=sa.Numeric(14, 4),
        existing_nullable=False,
        postgresql_using="amount::numeric(14,4)",
    )
    op.alter_column(
        "expenses",
        "amount",
        existing_type=sa.Float(),
        type_=sa.Numeric(14, 4),
        existing_nullable=False,
        postgresql_using="amount::numeric(14,4)",
    )


def downgrade() -> None:
    op.alter_column(
        "expenses",
        "amount",
        existing_type=sa.Numeric(14, 4),
        type_=sa.Float(),
        existing_nullable=False,
        postgresql_using="amount::double precision",
    )
    op.alter_column(
        "incomes",
        "amount",
        existing_type=sa.Numeric(14, 4),
        type_=sa.Float(),
        existing_nullable=False,
        postgresql_using="amount::double precision",
    )
