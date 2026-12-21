"""Temporary pytest SQLite-to-PostgreSQL redirect harness for TECH-102c.

This test-only harness is intentionally temporary through TECH-102e. It does
not alter production database configuration. SQLite URLs used by selected
domain tests are redirected to isolated PostgreSQL 16 databases so the same
domain tests can expose dialect and constraint differences.
"""
from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import uuid
import warnings

import psycopg
from psycopg import sql
import pytest
import sqlalchemy
from sqlalchemy.engine import make_url

from centermanager.database.base import Base
import centermanager.models  # noqa: F401 — register all mapped tables


_ORIGINAL_CREATE_ENGINE = sqlalchemy.create_engine
_ADMIN_DSN = os.environ.get("CM_TEST_PG_ADMIN_URL")
_DATABASE_BY_SQLITE_PATH: dict[str, str] = {}
_CREATED_DATABASES: set[str] = set()
_REDIRECTED_ENGINES = []
_REDIRECT_COUNT = 0


class _PragmaFilterCursor(psycopg.Cursor):
    """Replace SQLite-only PRAGMA statements with a harmless PostgreSQL query."""

    def execute(self, query, params=None, **kwargs):
        if isinstance(query, str) and query.lstrip().upper().startswith("PRAGMA"):
            query, params = "SELECT 1", None
        return super().execute(query, params, **kwargs)


def _sqlite_identity(raw_url) -> tuple[bool, str | None]:
    url = make_url(str(raw_url))
    if not url.drivername.startswith("sqlite") or "sqlcipher" in url.drivername.lower():
        return False, None
    database = url.database or ""
    if database in {"", ":memory:"} or "mode=memory" in str(url.query).lower():
        return True, None
    return True, str(Path(database).expanduser().resolve())


def _creator_sqlite_identity(kwargs) -> str | None:
    """Recover the backing SQLite path from create_engine's creator closure.

    Production test helpers use a synthetic SQLite URL plus a creator callback
    that opens a concrete file. Looking only at the URL loses that identity,
    causing each engine to get a fresh PostgreSQL database.
    """
    creator = kwargs.get("creator")
    closure = getattr(creator, "__closure__", None)
    if not closure:
        return None
    for cell in closure:
        try:
            value = cell.cell_contents
        except ValueError:
            continue
        if isinstance(value, Path):
            candidate = value.expanduser().resolve()
            if candidate.is_file():
                return str(candidate)
    return None


def _sqlite_has_initialized_schema(identity: str | None) -> bool:
    """Distinguish a pre-created ORM test DB from an intentionally blank migration DB.

    The desktop test fixture creates its SQLite schema before a service opens
    the same path through SQLAlchemy. The redirect must mirror that schema into
    PostgreSQL. Blank migration fixtures must remain blank so the migration
    under test, rather than this harness, owns schema creation.
    """
    if identity is None or not Path(identity).is_file():
        return False
    try:
        with sqlite3.connect(f"file:{Path(identity).as_posix()}?mode=ro", uri=True) as connection:
            row = connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1"
            ).fetchone()
            return row is not None
    except sqlite3.Error as exc:
        raise pytest.UsageError(
            f"Could not inspect SQLite test database before PostgreSQL redirect: {identity}: {exc}"
        ) from exc


def _new_database_name() -> str:
    return "cm_pg_" + uuid.uuid4().hex[:16]


def _create_database(name: str) -> None:
    if not _ADMIN_DSN:
        raise pytest.UsageError(
            "CM_TEST_PG_ADMIN_URL is required when the PostgreSQL redirect plugin is enabled."
        )
    with psycopg.connect(_ADMIN_DSN, autocommit=True) as connection:
        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name))
        )
    _CREATED_DATABASES.add(name)


def _postgres_url(database_name: str):
    admin_url = make_url(_ADMIN_DSN)
    return admin_url.set(drivername="postgresql+psycopg", database=database_name)


def _redirected_create_engine(url, *args, **kwargs):
    global _REDIRECT_COUNT
    is_sqlite, identity = _sqlite_identity(url)
    if not is_sqlite:
        return _ORIGINAL_CREATE_ENGINE(url, *args, **kwargs)
    if identity is None:
        identity = _creator_sqlite_identity(kwargs)

    # Genuine in-memory SQLite databases have no file whose schema can be
    # inspected. Keep them caller-owned. File-backed databases are identified
    # either by their URL or by the creator closure used by
    # create_engine_for_path(), allowing the PostgreSQL database to be reused
    # for every engine opened against the same test fixture path.
    mirror_initialized_schema = (
        identity is not None and _sqlite_has_initialized_schema(identity)
    )
    database_name = None if identity is None else _DATABASE_BY_SQLITE_PATH.get(identity)
    if database_name is None:
        database_name = _new_database_name()
        _create_database(database_name)
        if identity is not None:
            _DATABASE_BY_SQLITE_PATH[identity] = database_name

    # Keep the harness deterministic: callers' SQLite creator/pool options do
    # not apply to PostgreSQL. Only the documented logging/future options pass.
    forwarded = {key: value for key, value in kwargs.items() if key in {"echo", "future"}}
    engine = _ORIGINAL_CREATE_ENGINE(
        _postgres_url(database_name),
        pool_size=2,
        max_overflow=2,
        connect_args={"cursor_factory": _PragmaFilterCursor},
        **forwarded,
    )
    # Mirror an initialized SQLite fixture whenever it is observed, not only
    # on the first engine creation. Some tests open the path before the fixture
    # finishes creating its schema; the first redirect can therefore see a
    # blank file and a later redirect must perform the bootstrap. checkfirst
    # makes this idempotent for databases already mirrored.
    #
    # Blank migration fixtures (and caller-owned in-memory schemas) remain
    # untouched because mirror_initialized_schema is false for them.
    if mirror_initialized_schema:
        Base.metadata.create_all(engine)
        _SCHEMA_BOOTSTRAPPED_DATABASES.add(database_name)

    _REDIRECT_COUNT += 1
    _REDIRECTED_ENGINES.append(engine)
    return engine


_SCHEMA_BOOTSTRAPPED_DATABASES: set[str] = set()


def pytest_configure(config):
    sqlalchemy.create_engine = _redirected_create_engine
    config._cm_pg_deselect_ids = _load_deselect_ids()
    config._cm_pg_matched_deselect_ids = set()


def _load_deselect_ids() -> dict[str, str]:
    path = Path(__file__).with_name("pg_known_unsupported.txt")
    entries = {}
    if not path.exists():
        return entries
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        node_id, separator, reason = line.partition(" # ")
        if not separator or not reason.strip():
            raise pytest.UsageError(
                f"Each PostgreSQL deselection needs a node id and reason: {path}: {raw_line}"
            )
        entries[node_id.strip()] = reason.strip()
    return entries


def pytest_collection_modifyitems(config, items):
    exclusions = getattr(config, "_cm_pg_deselect_ids", {})
    selected = []
    deselected = []
    for item in items:
        matched = next(
            (node_id for node_id in exclusions
             if item.nodeid == node_id or item.nodeid.startswith(node_id + "[")),
            None,
        )
        if matched is None:
            selected.append(item)
        else:
            config._cm_pg_matched_deselect_ids.add(matched)
            deselected.append(item)
    if deselected:
        config.hook.pytest_deselected(items=deselected)
        items[:] = selected


def pytest_collection_finish(session):
    config = session.config
    exclusions = getattr(config, "_cm_pg_deselect_ids", {})
    matched = getattr(config, "_cm_pg_matched_deselect_ids", set())
    stale = sorted(set(exclusions) - matched)
    if stale:
        pytest.exit(
            "Stale PostgreSQL deselection node id(s) were not collected; "
            "remove or correct these entries:\n- " + "\n- ".join(stale),
            returncode=pytest.ExitCode.USAGE_ERROR,
        )


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    terminalreporter.write_sep(
        "=",
        f"TECH-102c PostgreSQL redirect: {_REDIRECT_COUNT} engine(s), "
        f"{len(_CREATED_DATABASES)} isolated database(s)",
    )
    exclusions = getattr(config, "_cm_pg_deselect_ids", {})
    matched = getattr(config, "_cm_pg_matched_deselect_ids", set())
    if exclusions:
        terminalreporter.write_line(
            f"Explicitly deselected {len(matched)} current known-unsupported node id(s); "
            "see pg_known_unsupported.txt for per-test rationale."
        )


def pytest_sessionfinish(session, exitstatus):
    for engine in _REDIRECTED_ENGINES:
        engine.dispose()
    if not _ADMIN_DSN:
        return
    for database_name in sorted(_CREATED_DATABASES):
        try:
            with psycopg.connect(_ADMIN_DSN, autocommit=True) as connection:
                connection.execute(
                    sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                        sql.Identifier(database_name)
                    )
                )
        except Exception as exc:
            warnings.warn(
                f"Could not drop temporary PostgreSQL database {database_name}: {exc}",
                RuntimeWarning,
                stacklevel=1,
            )
