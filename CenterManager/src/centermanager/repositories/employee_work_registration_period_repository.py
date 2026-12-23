from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation


class EmployeeWorkRegistrationPeriodRepository:
    """Persistence adapter for weekly employee work-registration periods."""

    def __init__(self, session: Session):
        self._session = session

    @staticmethod
    def normalize_week_start(value: date) -> date:
        if not isinstance(value, date):
            raise ValueError("week_start must be a date")
        return value - timedelta(days=value.weekday())

    def get_by_week_start(self, week_start: date) -> Optional[EmployeeWorkRegistrationPeriod]:
        week_start = self.normalize_week_start(week_start)
        return self._session.scalar(
            select(EmployeeWorkRegistrationPeriod).where(
                EmployeeWorkRegistrationPeriod.week_start == week_start
            )
        )

    def get_or_create(self, week_start: date) -> EmployeeWorkRegistrationPeriod:
        week_start = self.normalize_week_start(week_start)
        period = self.get_by_week_start(week_start)
        if period is None:
            lock_allocation(
                self._session, AllocationLock.WORK_REGISTRATION_PERIOD, week_start.toordinal()
            )
            period = self.get_by_week_start(week_start)
        if period is None:
            period = EmployeeWorkRegistrationPeriod(week_start=week_start)
            self._session.add(period)
            self._session.flush()
        return period

    def _lock(self, week_start: date, *, shared: bool) -> bool:
        return self._session.scalar(
            select(EmployeeWorkRegistrationPeriod.id)
            .where(EmployeeWorkRegistrationPeriod.week_start == week_start)
            .with_for_update(read=shared)
        ) is not None

    def get_for_registration(self, week_start: date) -> EmployeeWorkRegistrationPeriod:
        """Read or create a week that cannot be closed until this transaction ends."""
        week_start = self.normalize_week_start(week_start)
        if not self._lock(week_start, shared=True):
            lock_allocation(
                self._session, AllocationLock.WORK_REGISTRATION_PERIOD, week_start.toordinal()
            )
            self._lock(week_start, shared=True)
        return self.get_or_create(week_start)

    def lock_for_status_change(self, week_start: date) -> None:
        """Keep the week's registrations from changing until this transaction ends."""
        self._lock(self.normalize_week_start(week_start), shared=False)

    def refresh(self, period: EmployeeWorkRegistrationPeriod) -> None:
        self._session.refresh(period)

    def detach(self, period: EmployeeWorkRegistrationPeriod) -> None:
        self._session.expunge(period)
