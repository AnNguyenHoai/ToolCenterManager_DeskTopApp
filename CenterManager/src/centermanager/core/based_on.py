"""Tell the server which version of the data a form shows (D-017).

    with based_on(self._student):
        service.update_student(self._student.id, notes=text)

A remote service sends the versions with the call, and the server refuses the edit
if somebody has changed the data since. A local service is not affected.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class RowVersion:
    """One row as it was read; for rows that reach the form as plain values."""

    table: str
    id: int
    updated_at: datetime


_rows: ContextVar[tuple[object, ...] | None] = ContextVar("centermanager_based_on", default=None)


@contextmanager
def based_on(*rows: object) -> Iterator[None]:
    """Bind the calls inside the block to ``rows``: models or RowVersion objects.

    Pass every row the form shows, exactly as it was read when the form was filled.
    None stands for a row that did not exist then, so ``based_on(None)`` lets the
    call create it but not overwrite one that somebody has added since. Use a block
    for each edit: the next one needs the row that the previous one returned.
    """
    token = _rows.set(tuple(row for row in rows if row is not None))
    try:
        yield
    finally:
        _rows.reset(token)


@contextmanager
def based_on_nothing() -> Iterator[None]:
    """Run code that does not belong to the edit, such as the listeners of its events."""
    token = _rows.set(None)
    try:
        yield
    finally:
        _rows.reset(token)


def set_aside() -> tuple[object, ...] | None:
    """Leave the current block for a while; ``take_up`` goes on in it.

    For an action that waits for the server while other code runs on its thread.
    """
    rows = _rows.get()
    _rows.set(None)
    return rows


def take_up(rows: tuple[object, ...] | None) -> None:
    _rows.set(rows)


def stated_versions() -> list[RowVersion] | None:
    """The versions the current block names, or None outside a block."""
    rows = _rows.get()
    return None if rows is None else [_version(row) for row in rows]


def _version(row: object) -> RowVersion:
    if isinstance(row, RowVersion):
        return row
    # Not getattr: a column that was not read would start a query or raise.
    loaded = vars(row)
    missing = [name for name in ("id", "updated_at") if loaded.get(name) is None]
    if missing:
        raise ValueError(f"{type(row).__name__} was read without {', '.join(missing)}.")
    return RowVersion(type(row).__tablename__, loaded["id"], loaded["updated_at"])


__all__ = ["RowVersion", "based_on", "based_on_nothing", "set_aside", "stated_versions", "take_up"]
