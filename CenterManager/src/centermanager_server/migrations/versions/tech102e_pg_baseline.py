"""Initial PostgreSQL schema baseline for the CenterManager server.

Revision ID: tech102e_pg_base
Revises:
Create Date: 2026-12-20

This is the first server-database revision. It creates the complete current
ORM schema, including dialect-specific indexes and constraints, on an empty
PostgreSQL database. The server migration history is deliberately independent
of the 49 SQLite/SQLCipher client revisions.
"""

from __future__ import annotations

from alembic import op

from centermanager.database.base import Base
import centermanager.models  # noqa: F401 — register every mapped table

revision = "tech102e_pg_base"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Initial baseline is generated from the approved ORM metadata so every
    # model table, FK, unique constraint and PostgreSQL partial index is
    # installed consistently. Future schema changes must use new immutable
    # server revisions; do not edit this baseline after it is applied.
    Base.metadata.create_all(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    # This revision owns the entire initially empty server schema.
    Base.metadata.drop_all(bind=op.get_bind(), checkfirst=True)
