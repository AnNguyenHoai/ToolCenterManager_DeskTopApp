"""Export an explicit Alembic DDL snapshot from the current ORM metadata.

This utility is intended for one-time baseline generation against an empty
PostgreSQL database. The generated file is an artifact for review; it does not
modify the migration history automatically.
"""
from __future__ import annotations

import os
from pathlib import Path

from alembic.autogenerate.api import produce_migrations, render_python_code
from alembic.migration import MigrationContext
from sqlalchemy import create_engine

from centermanager.database.base import Base
import centermanager.models  # noqa: F401 — register all mapped tables


def main() -> None:
    url = os.environ.get("CM_SERVER_DATABASE_URL")
    if not url:
        raise SystemExit("CM_SERVER_DATABASE_URL is required")
    output = Path(os.environ.get("PG_BASELINE_OUTPUT", "/tmp/pg_baseline_snapshot.py"))
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            migration_context = MigrationContext.configure(
                connection,
                opts={"compare_type": True, "compare_server_default": True},
            )
            migration = produce_migrations(migration_context, Base.metadata)
            upgrade = render_python_code(
                migration.upgrade_ops,
                migration_context=migration_context,
                user_module_prefix="sa.",
            )
            downgrade = render_python_code(
                migration.downgrade_ops,
                migration_context=migration_context,
                user_module_prefix="sa.",
            )
    finally:
        engine.dispose()

    source = (
        '"""Immutable PostgreSQL baseline DDL snapshot. Generated from the '
        'TECH-102e ORM metadata on an empty PostgreSQL 16 database."""\\n\\n'
        "from alembic import op\\n"
        "import sqlalchemy as sa\\n\\n"
        'revision = "tech102e_pg_base"\\n'
        "down_revision = None\\n"
        "branch_labels = None\\n"
        "depends_on = None\\n\\n"
        "def upgrade() -> None:\\n"
        + "".join("    " + line if line.strip() else line for line in upgrade.splitlines(keepends=True))
        + "\\n"
        "def downgrade() -> None:\\n"
        + "".join("    " + line if line.strip() else line for line in downgrade.splitlines(keepends=True))
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(source, encoding="utf-8")
    print(f"Generated explicit DDL snapshot: {output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
