"""PostgreSQL engine and SQLAlchemy session-factory construction."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import sessionmaker

from centermanager_server.changes import watch_stored_rows
from centermanager_server.row_versions import watch_edits


def create_database_engine(database_url: str) -> Engine:
    """Create the server PostgreSQL engine using the approved pool settings."""
    return create_engine(
        database_url,
        pool_size=10,
        max_overflow=5,
        pool_pre_ping=True,
        # Logged database errors must not quote rows, such as a new password hash.
        hide_parameters=True,
    )


def create_session_factory(engine: Engine) -> sessionmaker:
    """Create the session factory consumed by server-side service composition."""
    factory = sessionmaker(
        bind=engine,
        autocommit=False,
        autoflush=False,
        expire_on_commit=False,
    )
    watch_edits(factory)
    watch_stored_rows(factory)
    return factory
