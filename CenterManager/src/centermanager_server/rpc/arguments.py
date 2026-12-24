"""Checks on client-supplied RPC arguments and the errors they cause."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime
from decimal import InvalidOperation
from typing import Protocol

from sqlalchemy.exc import DataError, DBAPIError, StatementError

# Rows one call may ask for. Larger requests are refused, never truncated.
MAX_PAGE_SIZE = 500
_PAGE_SIZE_PARAMETERS = ("limit", "per_page")
# Services accept these from in-process callers. Over the network the acting
# user is always the token's; a client-supplied one could carry any role. The
# moment of a check-in or check-out (``at``) is the server's clock.
SERVER_OWNED_PARAMETERS = frozenset({"actor", "user", "created_by", "at"})
# PostgreSQL: cannot_coerce, datatype_mismatch.
_WRONG_TYPE_SQLSTATES = frozenset({"42846", "42804"})


class InvalidArguments(Exception):
    """The call is refused before the service runs."""


def bind_arguments(
    method: Callable, args: Sequence[object], kwargs: Mapping[str, object]
) -> dict[str, object]:
    """Map every supplied argument to its parameter name, or raise TypeError."""
    bound = inspect.signature(method).bind(*args, **kwargs)
    supplied: dict[str, object] = {}
    for name, value in bound.arguments.items():
        if bound.signature.parameters[name].kind is inspect.Parameter.VAR_KEYWORD:
            supplied.update(value)
        else:
            supplied[name] = value
    return supplied


def check_arguments(supplied: Mapping[str, object]) -> None:
    """Refuse server-owned parameters and out-of-range page sizes."""
    for name in SERVER_OWNED_PARAMETERS & supplied.keys():
        raise InvalidArguments(f"{name} cannot be supplied by the client.")
    for name in _PAGE_SIZE_PARAMETERS:
        value = supplied.get(name)
        if value is None:
            continue
        # Exact type: a numeric string would pass the database but not this cap.
        if type(value) is not int or not 0 <= value <= MAX_PAGE_SIZE:
            raise InvalidArguments(f"{name} must be between 0 and {MAX_PAGE_SIZE}.")


def check_allowed_values(
    supplied: Mapping[str, object], allowed: Sequence[tuple[str, Sequence[object]]]
) -> None:
    """Refuse a supplied parameter whose value is outside its approved set."""
    for name, values in allowed:
        if name in supplied and supplied[name] not in values:
            raise InvalidArguments(f"{name} must be one of {', '.join(map(str, values))}.")


class StatedRow(Protocol):
    type: str
    id: int
    updated_at: datetime


def check_based_on(
    rows: Sequence[StatedRow] | None, edited_table: str | None
) -> dict[int, datetime] | None:
    """The stated version of each row, or None for a method that edits no form.

    An edit must state its rows, or it could overwrite the change of somebody else
    unnoticed. Only rows of the table the method edits are accepted: for others the
    caller would wrongly believe that they are checked.
    """
    if edited_table is None:
        if rows is None:
            return None
        raise InvalidArguments("This method does not edit a row that a form shows.")
    if rows is None:
        raise InvalidArguments("An edit must state the version it is based on.")
    if any(row.type != edited_table for row in rows):
        raise InvalidArguments(f"This method edits only rows of {edited_table}.")
    versions = {row.id: row.updated_at for row in rows}
    if len(versions) != len(rows):
        raise InvalidArguments("A row is stated twice.")
    return versions


def is_argument_error(exc: Exception) -> bool:
    """Whether a failure was caused by a value of the wrong type or range.

    Lost connections, integrity violations and broken queries are not: those
    remain server errors and must be logged.
    """
    if isinstance(exc, (InvalidArguments, InvalidOperation, DataError)):
        return True
    if isinstance(exc, DBAPIError):
        sqlstate = getattr(exc.orig, "sqlstate", None)
        # psycopg raises without a sqlstate when it cannot send the value at all.
        return sqlstate in _WRONG_TYPE_SQLSTATES or (
            sqlstate is None and "cannot adapt type" in str(exc.orig)
        )
    if isinstance(exc, StatementError):
        # SQLAlchemy could not convert a bound value before executing.
        return isinstance(exc.orig, (TypeError, ValueError, LookupError, AttributeError))
    return False


__all__ = [
    "InvalidArguments",
    "MAX_PAGE_SIZE",
    "SERVER_OWNED_PARAMETERS",
    "bind_arguments",
    "check_allowed_values",
    "check_arguments",
    "check_based_on",
    "is_argument_error",
]
