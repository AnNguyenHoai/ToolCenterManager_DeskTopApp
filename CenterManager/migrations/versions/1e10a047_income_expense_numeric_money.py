"""Store Income and Expense amounts as Numeric(14, 4).

Revision ID: 1e10a047
Revises: 1e10a046
"""

from alembic import op
import sqlalchemy as sa

revision = "1e10a047"
down_revision = "1e10a046"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite requires a batch table rebuild for type changes. Alembic copies
    # every existing row into the replacement table, preserving ledger data.
    with op.batch_alter_table("incomes") as batch_op:
        batch_op.alter_column(
            "amount",
            existing_type=sa.Float(),
            type_=sa.Numeric(14, 4),
            existing_nullable=False,
        )
    with op.batch_alter_table("expenses") as batch_op:
        batch_op.alter_column(
            "amount",
            existing_type=sa.Float(),
            type_=sa.Numeric(14, 4),
            existing_nullable=False,
        )


def downgrade() -> None:
    with op.batch_alter_table("expenses") as batch_op:
        batch_op.alter_column(
            "amount",
            existing_type=sa.Numeric(14, 4),
            type_=sa.Float(),
            existing_nullable=False,
        )
    with op.batch_alter_table("incomes") as batch_op:
        batch_op.alter_column(
            "amount",
            existing_type=sa.Numeric(14, 4),
            type_=sa.Float(),
            existing_nullable=False,
        )
