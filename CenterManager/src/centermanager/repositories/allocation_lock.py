"""Serialize allocation and check-then-write between server transactions (AD-07)."""
from __future__ import annotations

from enum import IntEnum

from sqlalchemy import Integer, cast, func, select
from sqlalchemy.orm import Session


class AllocationLock(IntEnum):
    """First key of the PostgreSQL advisory lock; never reuse or renumber a value."""

    STUDENT_CODE = 1101
    SESSION_NUMBER = 1102
    TEACHER_CODE = 1103
    EMPLOYEE_CODE = 1104
    # Owner: the employee whose rows are checked and then written.
    EMPLOYEE_WORKING_TIME = 1105
    EMPLOYEE_SCHEDULE = 1106
    EMPLOYEE_WORK_REGISTRATION = 1107
    # Owner: the Monday of the week, as an ordinal, while its row is created.
    WORK_REGISTRATION_PERIOD = 1108
    SCHEDULE_WEEK = 1109


def lock_allocation(session: Session, kind: AllocationLock, owner_id: int = 0) -> None:
    """Wait for other transactions holding the same lock, until commit or rollback.

    Call it before the read the write depends on (the highest number, the rows
    that may overlap), in the transaction that saves the new row: under READ
    COMMITTED the read then sees every row already saved.
    SQLite has a single writer (the WRITE lease) and needs no lock.
    """
    if session.get_bind().dialect.name != "postgresql":
        return
    session.execute(select(func.pg_advisory_xact_lock(
        cast(int(kind), Integer), cast(owner_id, Integer)
    )))
