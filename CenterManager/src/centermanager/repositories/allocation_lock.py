"""Serialize allocation, check-then-write and period closing between server
transactions (AD-07).
"""
from __future__ import annotations

import zlib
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
    # Owner: the session whose attendance sheet is read and then written, or counted
    # when the session is completed. Taken after ENROLLMENTS_OF_CLASS.
    ATTENDANCE_SHEET = 1110
    # Taken in this order, after the finance locks and before any row lock.
    # Owner: the student whose enrollments are opened or ended together.
    ENROLLMENTS_OF_STUDENT = 1111
    # Owner: the class whose enrollments depend on the status of its sessions.
    ENROLLMENTS_OF_CLASS = 1112
    # The finance locks are taken in this order, and before any row lock.
    # Owner: the submission key of the form, so its second copy finds the first.
    FINANCE_SUBMISSION = 1201
    # The period configurations, which decide the period a date belongs to.
    FINANCE_PERIOD_SETUP = 1202
    # Owner: the first day of the period, as an ordinal.
    FINANCE_PERIOD = 1203
    # The settlements of all periods, each of which opens with the one before.
    SETTLEMENT_CHAIN = 1204
    # Accounts and roles: their names, the last administrator, the users of a role.
    # Taken before the row lock of an account and before EMPLOYEE_CODE.
    ACCOUNTS = 1301
    # The center's one row of settings.
    CENTER_SETTINGS = 1302
    # Files are locked in this order, each by the number of a text.
    # The upload id, while its row and its file are saved.
    UPLOAD = 1401
    # Owner: the student whose photo is replaced or removed.
    STUDENT_PHOTO = 1402
    # The income or expense whose vouchers are counted and then added to.
    VOUCHERS_OF_RECORD = 1403
    # The stored path of a voucher, which several records may share.
    VOUCHER_FILE = 1404


def has_advisory_locks(session: Session) -> bool:
    """False on SQLite, which has a single writer (the WRITE lease) and needs no lock."""
    return session.get_bind().dialect.name == "postgresql"


def lock_allocation(
    session: Session, kind: AllocationLock, owner_id: int = 0, *, shared: bool = False
) -> None:
    """Wait for other transactions holding the same lock, until commit or rollback.

    Call it before the read the write depends on (the highest number, the rows
    that may overlap), in the transaction that saves the new row: under READ
    COMMITTED the read then sees every row already saved.
    Holders of a ``shared`` lock wait only for an exclusive one, and it for them.
    """
    if not has_advisory_locks(session):
        return
    lock = func.pg_advisory_xact_lock_shared if shared else func.pg_advisory_xact_lock
    session.execute(select(lock(cast(int(kind), Integer), cast(owner_id, Integer))))


def lock_text(session: Session, kind: AllocationLock, key: str) -> None:
    """``lock_allocation`` for an owner known by a text.

    Two different texts may share a number; they then only wait for each other.
    """
    lock_allocation(session, kind, zlib.crc32(key.encode("utf-8")) - 2**31)


def lock_submission(session: Session, key: str) -> None:
    """Wait for another transaction saving the same form submission."""
    lock_text(session, AllocationLock.FINANCE_SUBMISSION, key)
