from __future__ import annotations

from datetime import date
from typing import Iterable, Optional, List

from sqlalchemy import select
from sqlalchemy.orm import Session

from centermanager.models.finance_period import FinancePeriod, FinancePeriodDefinition
from centermanager.repositories.allocation_lock import (
    AllocationLock,
    has_advisory_locks,
    lock_allocation,
)


class FinancePeriodRepository:
    """Persistence adapter for finance-period configurations."""

    def __init__(self, session: Session):
        self._session = session

    def lock_configurations(self) -> None:
        """Keep every ledger write and settlement out while the setup changes."""
        lock_allocation(self._session, AllocationLock.FINANCE_PERIOD_SETUP)

    def lock_ledger(
        self,
        dates: Iterable[date],
        *,
        period_starts: Iterable[date] = (),
        exclusive: bool = False,
    ) -> None:
        """Hold the periods of ``dates`` open, or closed to others, until commit.

        A ledger write shares its periods with other writes; a settlement takes
        its period for itself, so its totals hold every saved row and no later
        one. Call it first in the transaction: a row lock taken earlier could
        be awaited by a write that this lock waits for. Several periods are
        taken by date, so two writes never wait for each other.

        A date without exactly one configuration has no period to lock; the
        caller's own check reports it.
        """
        if not has_advisory_locks(self._session):
            return
        lock_allocation(self._session, AllocationLock.FINANCE_PERIOD_SETUP, shared=True)
        starts = set(period_starts)
        for day in dates:
            covering = self.list_covering(day)
            if len(covering) == 1:
                starts.add(
                    FinancePeriodDefinition.resolved_for_configuration(covering[0], day).period_start
                )
        for start in sorted(starts):
            lock_allocation(
                self._session, AllocationLock.FINANCE_PERIOD, start.toordinal(),
                shared=not exclusive,
            )

    def add(self, period: FinancePeriod) -> FinancePeriod:
        self._session.add(period)
        return period

    def refresh(self, period: FinancePeriod) -> FinancePeriod:
        self._session.refresh(period)
        return period

    def get_by_id(self, period_id: int) -> Optional[FinancePeriod]:
        return self._session.scalar(select(FinancePeriod).where(FinancePeriod.id == period_id))

    def list_covering(self, on_date: date) -> List[FinancePeriod]:
        """Return every configuration whose inclusive effective range covers a date.

        Mutation paths use this rather than silently choosing one row so legacy or
        manually-corrupted overlapping configurations become an explicit domain
        error instead of an arbitrary accounting classification.
        """
        return list(self._session.scalars(
            select(FinancePeriod)
            .where(
                FinancePeriod.effective_from <= on_date,
                (FinancePeriod.effective_to.is_(None) | (FinancePeriod.effective_to >= on_date)),
            )
            .order_by(FinancePeriod.effective_from.desc())
        ).all())

    def get_active(self, on_date: date) -> Optional[FinancePeriod]:
        return self.get_effective(on_date)

    def get_effective(self, on_date: date) -> Optional[FinancePeriod]:
        rows = self.list_covering(on_date)
        return rows[0] if rows else None

    def get_unique_effective(self, on_date: date) -> Optional[FinancePeriod]:
        rows = self.list_covering(on_date)
        if len(rows) > 1:
            raise ValueError(f"Multiple FinancePeriod configurations cover {on_date.isoformat()}.")
        return rows[0] if rows else None

    def get_next(self, effective_from: date) -> Optional[FinancePeriod]:
        return self._session.scalar(
            select(FinancePeriod)
            .where(FinancePeriod.effective_from > effective_from)
            .order_by(FinancePeriod.effective_from.asc())
        )

    def list_all(self) -> List[FinancePeriod]:
        return list(self._session.scalars(
            select(FinancePeriod).order_by(FinancePeriod.effective_from.desc())
        ).all())

    def exists_effective_from(self, effective_from: date) -> bool:
        return self._session.scalar(
            select(FinancePeriod.id).where(FinancePeriod.effective_from == effective_from)
        ) is not None
