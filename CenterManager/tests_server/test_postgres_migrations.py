"""PostgreSQL baseline migration and ORM schema parity tests."""

from __future__ import annotations

import os
import re
import uuid
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

import psycopg
from psycopg import sql
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.schema import UniqueConstraint

from centermanager.database.base import Base
import centermanager.models  # noqa: F401 — register all mapped tables
import centermanager_server.auth.models  # noqa: F401 — register server auth tables
import centermanager_server.center.models  # noqa: F401 — register the center settings

ROOT = Path(__file__).resolve().parents[1]


def _normalize_predicate(value: object) -> str:
    text_value = str(value or "").lower()
    text_value = re.sub(r"::(?:character varying|varchar|text|integer|boolean)(?:\(\d+\))?", "", text_value)
    return " ".join(text_value.replace('"', "").replace("(", "").replace(")", "").split())


def _normalize_type(value: str) -> str:
    """Normalize PostgreSQL's reflected aliases for SQLAlchemy generic types."""
    normalized = " ".join(value.upper().split())
    if normalized == "DOUBLE PRECISION":
        return "FLOAT"
    return normalized


def _assert_schema_matches_metadata(engine) -> None:
    inspector = inspect(engine)
    expected_tables = set(Base.metadata.tables)
    actual_tables = set(inspector.get_table_names()) - {"alembic_version"}
    assert actual_tables == expected_tables

    for table_name, table in Base.metadata.tables.items():
        actual_columns = {
            column["name"]: column for column in inspector.get_columns(table_name)
        }
        assert set(actual_columns) == set(table.columns.keys()), table_name

        for column in table.columns:
            actual = actual_columns[column.name]
            expected_type = column.type.compile(dialect=engine.dialect)
            actual_type = actual["type"].compile(dialect=engine.dialect)
            assert _normalize_type(actual_type) == _normalize_type(expected_type), (
                table_name, column.name, actual_type, expected_type
            )
            assert actual["nullable"] is column.nullable, (table_name, column.name)

        expected_indexes = {
            index.name: index for index in table.indexes if index.name
        }
        actual_indexes = {
            index["name"]: index
            for index in inspector.get_indexes(table_name)
            if index.get("name") and not index.get("duplicates_constraint")
        }
        assert set(actual_indexes) == set(expected_indexes), table_name

        for index_name, expected in expected_indexes.items():
            actual = actual_indexes[index_name]
            assert actual["column_names"] == [c.name for c in expected.columns], index_name
            assert bool(actual["unique"]) is bool(expected.unique), index_name
            expected_where = expected.dialect_options["postgresql"].get("where")
            actual_where = actual.get("dialect_options", {}).get("postgresql_where")
            if expected_where is not None:
                assert "status = 'active'" in _normalize_predicate(actual_where), index_name
                assert "class_id is not null" in _normalize_predicate(actual_where), index_name

        expected_unique = {
            tuple(column.name for column in constraint.columns)
            for constraint in table.constraints
            if isinstance(constraint, UniqueConstraint)
        }
        actual_unique = {
            tuple(constraint["column_names"])
            for constraint in inspector.get_unique_constraints(table_name)
        }
        assert actual_unique == expected_unique, table_name



def test_postgresql_baseline_is_an_immutable_explicit_migration() -> None:
    migration_path = (
        ROOT
        / "src"
        / "centermanager_server"
        / "migrations"
        / "versions"
        / "tech102e_pg_baseline.py"
    )
    source = migration_path.read_text(encoding="utf-8")
    assert "metadata.create_all" not in source
    assert "metadata.drop_all" not in source
    assert "centermanager.models" not in source
    assert "centermanager.database.base" not in source
    assert "op.create_table(" in source
    assert "op.drop_table(" in source


def test_postgresql_baseline_upgrade_schema_parity_and_clean_downgrade(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    configured_url = os.environ.get("CM_SERVER_DATABASE_URL")
    if not configured_url:
        pytest.fail(
            "CM_SERVER_DATABASE_URL is required; run tests_server with PostgreSQL 16."
        )

    admin_url = make_url(configured_url).set(database="postgres")
    database_name = "cm_tech102e_" + uuid.uuid4().hex[:12]
    admin_dsn = admin_url.set(drivername="postgresql").render_as_string(
        hide_password=False
    )
    test_url = make_url(configured_url).set(database=database_name)
    test_dsn = test_url.render_as_string(hide_password=False)

    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(
            sql.SQL("CREATE DATABASE {}").format(sql.Identifier(database_name))
        )

    config = Config(str(ROOT / "alembic_server.ini"))
    old_url = os.environ.get("CM_SERVER_DATABASE_URL")
    monkeypatch.setenv("CM_SERVER_DATABASE_URL", test_dsn)

    try:
        command.upgrade(config, "head")
        engine = create_engine(test_dsn)
        try:
            _assert_schema_matches_metadata(engine)
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO incomes "
                        "(amount, income_type, payment_method, payment_date) "
                        "VALUES (875000.5, 'Other', 'CASH', DATE '2026-12-01')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO expenses "
                        "(category, description, amount, payment_method, status, payment_date) "
                        "VALUES ('Office Supply', 'Fractional amount', 875000.5, "
                        "'CASH', 'Completed', DATE '2026-12-01')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO incomes "
                        "(amount, income_type, payment_method, payment_date) "
                        "VALUES (0.1, 'Other', 'CASH', DATE '2026-12-01'), "
                        "(0.2, 'Other', 'CASH', DATE '2026-12-01')"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO expenses "
                        "(category, description, amount, payment_method, status, payment_date) "
                        "VALUES ('Office Supply', 'First', 0.1, 'CASH', 'Completed', DATE '2026-12-01'), "
                        "('Office Supply', 'Second', 0.2, 'CASH', 'Completed', DATE '2026-12-01')"
                    )
                )
                income_amount = connection.execute(
                    text("SELECT amount FROM incomes WHERE amount = 875000.5")
                ).scalar_one()
                expense_amount = connection.execute(
                    text("SELECT amount FROM expenses WHERE amount = 875000.5")
                ).scalar_one()
                income_total = connection.execute(
                    text("SELECT SUM(amount) FROM incomes WHERE amount < 1")
                ).scalar_one()
                expense_total = connection.execute(
                    text("SELECT SUM(amount) FROM expenses WHERE amount < 1")
                ).scalar_one()
                assert income_amount == Decimal("875000.5000")
                assert expense_amount == Decimal("875000.5000")
                assert income_total == Decimal("0.3000")
                assert expense_total == Decimal("0.3000")
        finally:
            engine.dispose()

        command.downgrade(config, "base")
        engine = create_engine(test_dsn)
        try:
            inspector = inspect(engine)
            # Alembic intentionally retains its version bookkeeping table after
            # downgrade; the application schema must be fully removed and the
            # version table must contain no applied revision.
            assert inspector.get_table_names() == ["alembic_version"]
            with engine.connect() as connection:
                assert connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).all() == []
        finally:
            engine.dispose()
    finally:
        if old_url is None:
            monkeypatch.delenv("CM_SERVER_DATABASE_URL", raising=False)
        else:
            monkeypatch.setenv("CM_SERVER_DATABASE_URL", old_url)
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                    sql.Identifier(database_name)
                )
            )


@contextmanager
def _empty_database(monkeypatch: pytest.MonkeyPatch):
    configured_url = os.environ.get("CM_SERVER_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_DATABASE_URL is required; run tests_server with PostgreSQL 16.")
    name = "cm_migration_" + uuid.uuid4().hex[:12]
    admin_dsn = make_url(configured_url).set(
        database="postgres", drivername="postgresql"
    ).render_as_string(hide_password=False)
    with psycopg.connect(admin_dsn, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    dsn = make_url(configured_url).set(database=name).render_as_string(hide_password=False)
    monkeypatch.setenv("CM_SERVER_DATABASE_URL", dsn)
    engine = create_engine(dsn)
    try:
        yield engine
    finally:
        engine.dispose()
        with psycopg.connect(admin_dsn, autocommit=True) as connection:
            connection.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name))
            )


def test_center_settings_migration_keeps_accounts_and_sessions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    config = Config(str(ROOT / "alembic_server.ini"))
    sessions = text("SELECT id, user_id, refresh_token_hash FROM auth_sessions ORDER BY id")
    users = text("SELECT id, username FROM users ORDER BY id")
    with _empty_database(monkeypatch) as engine:
        command.upgrade(config, "tech103b_auth_sessions")
        with engine.begin() as connection:
            connection.execute(text(
                "INSERT INTO roles (id, name, display_name, is_system)"
                " VALUES (1, 'teacher', 'Teacher', true)"
            ))
            connection.execute(text(
                "INSERT INTO users (id, username, password_hash, full_name, role_id, is_active,"
                " force_password_change, login_attempts)"
                " VALUES (1, 'one', 'x', 'One', 1, true, false, 0),"
                " (2, 'two', 'x', 'Two', 1, true, false, 0)"
            ))
            connection.execute(text(
                "INSERT INTO auth_sessions (user_id, refresh_token_hash, family_id, created_at,"
                " last_used_at, expires_at) VALUES (1, 'hash-1', 'a', now(), now(), now()),"
                " (2, 'hash-2', 'b', now(), now(), now())"
            ))
            before = connection.execute(sessions).all(), connection.execute(users).all()

        command.upgrade(config, "head")
        with engine.begin() as connection:
            assert (connection.execute(sessions).all(), connection.execute(users).all()) == before
            connection.execute(text(
                "INSERT INTO center_settings VALUES"
                " (1, 'AnTech', '', '', '', 'VND', '2026-2027', now())"
            ))

        command.downgrade(config, "tech103b_auth_sessions")
        assert "center_settings" not in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (connection.execute(sessions).all(), connection.execute(users).all()) == before

        command.upgrade(config, "head")
        _assert_schema_matches_metadata(engine)
        with engine.begin() as connection:
            # Deleting an account ends its sessions and no others.
            connection.execute(text("DELETE FROM users WHERE id = 1"))
            assert [row.user_id for row in connection.execute(sessions)] == [2]
