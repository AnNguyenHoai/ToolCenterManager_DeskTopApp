import sqlite3

from centermanager.database.engine import create_engine_for_path
from centermanager.database.migration import _upgrade_database_with_engine, get_head_revision


def test_migration_commits_the_alembic_revision_with_the_schema(migration_db_path):
    """The revision is DML: without a commit it is lost when the connection closes,
    the tables stay, and the next start fails with "table ... already exists"."""
    for _start in range(2):
        engine = create_engine_for_path(migration_db_path)
        try:
            _upgrade_database_with_engine(migration_db_path, engine)
        finally:
            engine.dispose()

        connection = sqlite3.connect(migration_db_path)
        try:
            stored = connection.execute("SELECT version_num FROM alembic_version").fetchall()
            assert stored == [(get_head_revision(migration_db_path),)]
            assert connection.execute("SELECT count(*) FROM students").fetchone() == (0,)
        finally:
            connection.close()
