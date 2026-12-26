"""Add the permission to pause, resume, transfer and restore an Enrollment.

Revision ID: 1e10a049
Revises: 1e10a048

FEAT-010 (D-024). Only the system roles admin and manager receive it; every other
grant stays as it is. ``src/centermanager_server/migrations/versions/
feat010_enrollment_manage.py`` does the same for PostgreSQL.
"""
from alembic import op
import sqlalchemy as sa

revision = "1e10a049"
down_revision = "1e10a048"
branch_labels = None
depends_on = None

# Frozen here so that a later change of the registry cannot alter this upgrade.
_NAME = "enrollment.manage"


def upgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "INSERT OR IGNORE INTO permissions "
            "(name, description, category, created_at, updated_at) "
            "VALUES (:name, :description, 'enrollment', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
        ),
        {"name": _NAME, "description": f"{_NAME} permission"},
    )
    bind.execute(
        sa.text(
            "INSERT OR IGNORE INTO role_permissions "
            "(role_id, permission_id, created_at, updated_at) "
            "SELECT r.id, p.id, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP "
            "FROM roles r CROSS JOIN permissions p "
            "WHERE r.name IN ('admin', 'manager') AND p.name = :name"
        ),
        {"name": _NAME},
    )


def downgrade() -> None:
    bind = op.get_bind()
    # Foreign keys are off inside a migration, so the grants are deleted here.
    bind.execute(
        sa.text(
            "DELETE FROM role_permissions WHERE permission_id IN "
            "(SELECT id FROM permissions WHERE name = :name)"
        ),
        {"name": _NAME},
    )
    bind.execute(sa.text("DELETE FROM permissions WHERE name = :name"), {"name": _NAME})
