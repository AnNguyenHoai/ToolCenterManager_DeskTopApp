# -*- coding: utf-8 -*-
"""One all-or-nothing SQLite transaction around a chain of Alembic migrations.

A batch migration replaces a table: copy, DROP, RENAME. With foreign keys enforced,
the DROP fails when RESTRICT rows refer to the table (BUG-038) and deletes the rows
that refer to it with CASCADE. SQLite therefore asks for enforcement to be off while
tables are replaced, and for ``foreign_key_check`` before the commit.
"""
from __future__ import annotations

import logging
from collections import Counter
from contextlib import contextmanager
from typing import Iterator, NamedTuple

from sqlalchemy.engine import Connection

logger = logging.getLogger(__name__)

_ROWS_NAMED = 5


class MigrationForeignKeyError(RuntimeError):
    """The migrations would leave rows that refer to a missing row."""


class _Violation(NamedTuple):
    table: str
    columns: tuple[str, ...]
    parent: str
    row: tuple


def _foreign_key_violations(connection: Connection) -> Counter[_Violation]:
    """Rows that refer to a missing row, named so that a table rebuild does not rename them.

    SQLite reports a rowid and the position of the foreign key; both can change when
    a table is rebuilt, the primary key and the column names do not.
    """
    quote = connection.dialect.identifier_preparer.quote_identifier
    foreign_keys: dict[str, dict[int, tuple[str, ...]]] = {}
    primary_keys: dict[str, list[str]] = {}
    found: Counter[_Violation] = Counter()
    for table, rowid, parent, key_id in connection.exec_driver_sql("PRAGMA foreign_key_check").all():
        if table not in foreign_keys:
            columns: dict[int, tuple[str, ...]] = {}
            for item in connection.exec_driver_sql(f"PRAGMA foreign_key_list({quote(table)})").all():
                columns[item[0]] = (*columns.get(item[0], ()), item[3])
            foreign_keys[table] = columns
            primary_keys[table] = [
                item[1]
                for item in connection.exec_driver_sql(f"PRAGMA table_info({quote(table)})").all()
                if item[5]
            ]
        row = (rowid,)
        if rowid is not None and primary_keys[table]:
            names = ", ".join(quote(name) for name in primary_keys[table])
            row = tuple(connection.exec_driver_sql(
                f"SELECT {names} FROM {quote(table)} WHERE rowid = ?", (rowid,)
            ).one())
        found[_Violation(table, foreign_keys[table][key_id], parent, row)] += 1
    return found


def _describe(violations: Counter[_Violation]) -> str:
    """Tables, number of rows and the first row ids; never other values of a row."""
    groups: dict[tuple, list[tuple]] = {}
    for violation in violations.elements():
        groups.setdefault(violation[:3], []).append(violation.row)
    parts = []
    for (table, columns, parent), rows in sorted(groups.items()):
        ids = ", ".join("/".join(map(str, row)) for row in rows[:_ROWS_NAMED])
        more = ", ..." if len(rows) > _ROWS_NAMED else ""
        parts.append(f"{table}({', '.join(columns)}) -> {parent}: {len(rows)} row(s), id {ids}{more}")
    return "; ".join(parts)


@contextmanager
def sqlite_migration_transaction(connection: Connection) -> Iterator[None]:
    """Run the migrations of the block in one transaction, without enforcing foreign keys.

    The connection must not be in a transaction: SQLite ignores
    ``PRAGMA foreign_keys`` inside one. The block commits as a whole, or, after any
    error or a new violation, leaves the database as it was. Violations that were
    there before are logged and left alone. The connection gets its enforcement back
    in every case.
    """
    enforced = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
    still_enforced = connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one()
    connection.rollback()  # Ends only SQLAlchemy's own bookkeeping of the PRAGMAs.
    if still_enforced:
        raise RuntimeError("Foreign key enforcement cannot be suspended inside an open transaction.")
    try:
        with connection.begin():
            # The driver opens a transaction before DML only, so DDL would be
            # committed statement by statement without this.
            connection.exec_driver_sql("BEGIN")
            before = _foreign_key_violations(connection)
            if before:
                logger.warning(
                    "Foreign key violations that existed before the migration, left unchanged: %s",
                    _describe(before),
                )
            yield
            new = _foreign_key_violations(connection) - before
            if new:
                raise MigrationForeignKeyError(
                    "Migration rolled back, it would leave rows that refer to a missing row: "
                    + _describe(new)
                )
    finally:
        if enforced:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.rollback()
