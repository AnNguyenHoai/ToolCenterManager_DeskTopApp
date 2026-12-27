"""Remember when the data of the old app was brought to the server.

Revision ID: tech114_data_imports
Revises: feat017_income_invoice

TECH-114. In the database and not beside it, so that a restored backup says of itself
which import it holds.
"""
from alembic import op
import sqlalchemy as sa

revision = "tech114_data_imports"
down_revision = "feat017_income_invoice"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_imports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("file_made_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("data_imports")
