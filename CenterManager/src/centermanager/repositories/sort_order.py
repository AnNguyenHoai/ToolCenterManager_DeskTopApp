# -*- coding: utf-8 -*-
"""Row order that is the same in the local database and on the server."""
from __future__ import annotations

from sqlalchemy import String, asc, desc
from sqlalchemy.orm import Session


def sort_order(session: Session, column, ascending: bool):
    """ORDER BY term for ``column``.

    SQLite sorts text by its bytes and an empty value before all others.
    PostgreSQL uses the language of the database and puts an empty value last,
    which would give the lists and CSV files of the server another order.
    """
    if session.get_bind().dialect.name != "postgresql":
        return asc(column) if ascending else desc(column)
    if isinstance(column.type, String):
        column = column.collate("C")
    return asc(column).nulls_first() if ascending else desc(column).nulls_last()


__all__ = ["sort_order"]
