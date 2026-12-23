"""Serialize "highest number + 1" allocation between server transactions (AD-07)."""
from __future__ import annotations

from enum import IntEnum

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session


class AllocationLock(IntEnum):
    """First key of the PostgreSQL advisory lock; never reuse or renumber a value."""

    STUDENT_CODE = 1101
    SESSION_NUMBER = 1102


def lock_allocation(session: Session, kind: AllocationLock, owner_id: int = 0) -> None:
    """Wait for other transactions allocating the same numbers, until commit or rollback.

    Call it before reading the highest number, in the transaction that saves the
    new row: under READ COMMITTED the read then sees every number already taken.
    SQLite has a single writer (the WRITE lease) and needs no lock.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(select(func.pg_advisory_xact_lock(
        cast(int(kind), Integer), cast(owner_id, Integer)
    )))
