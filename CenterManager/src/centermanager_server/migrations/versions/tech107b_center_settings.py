"""Add the center's settings; end the sessions of a deleted account with it.

Revision ID: tech107b_center_settings
Revises: tech103b_auth_sessions
"""

from alembic import op
import sqlalchemy as sa

revision = "tech107b_center_settings"
down_revision = "tech103b_auth_sessions"
branch_labels = None
depends_on = None

_SESSION_USER = "auth_sessions_user_id_fkey"


def upgrade() -> None:
    op.create_table(
        "center_settings",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("center_name", sa.String(length=200), nullable=False),
        sa.Column("address", sa.String(length=500), nullable=False),
        sa.Column("phone", sa.String(length=50), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("academic_year", sa.String(length=9), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("id = 1", name="ck_center_settings_single_row"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.drop_constraint(_SESSION_USER, "auth_sessions", type_="foreignkey")
    op.create_foreign_key(
        _SESSION_USER, "auth_sessions", "users", ["user_id"], ["id"], ondelete="CASCADE"
    )


def downgrade() -> None:
    op.drop_constraint(_SESSION_USER, "auth_sessions", type_="foreignkey")
    op.create_foreign_key(_SESSION_USER, "auth_sessions", "users", ["user_id"], ["id"])
    op.drop_table("center_settings")
