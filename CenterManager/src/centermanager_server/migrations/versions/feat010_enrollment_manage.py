"""Add the permission to pause, resume, transfer and restore an Enrollment.

Revision ID: feat010_enrollment_manage
Revises: bug036_credit_reversal

FEAT-010 (D-024). Only the system roles admin and manager receive it; every other
grant stays as it is. ``migrations/versions/1e10a049_enrollment_manage_permission.py``
does the same for SQLite.
"""
from alembic import op
import sqlalchemy as sa

revision = "feat010_enrollment_manage"
down_revision = "bug036_credit_reversal"
branch_labels = None
depends_on = None

# Frozen here so that a later change of the registry cannot alter this upgrade.
_NAME = "enrollment.manage"


def upgrade() -> None:
    bind = op.get_bind()
    # A new database stays empty: centermanager_migrate loads the center's rows,
    # this permission included, only into an empty one.
    bind.execute(
        sa.text(
            "INSERT INTO permissions (name, description, category) "
            "SELECT :name, :description, 'enrollment' WHERE EXISTS (SELECT 1 FROM roles) "
            "ON CONFLICT DO NOTHING"
        ),
        {"name": _NAME, "description": f"{_NAME} permission"},
    )
    bind.execute(
        sa.text(
            "INSERT INTO role_permissions (role_id, permission_id) "
            "SELECT r.id, p.id FROM roles r CROSS JOIN permissions p "
            "WHERE r.name IN ('admin', 'manager') AND p.name = :name "
            "ON CONFLICT DO NOTHING"
        ),
        {"name": _NAME},
    )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM role_permissions WHERE permission_id IN "
            "(SELECT id FROM permissions WHERE name = :name)"
        ),
        {"name": _NAME},
    )
    bind.execute(sa.text("DELETE FROM permissions WHERE name = :name"), {"name": _NAME})
