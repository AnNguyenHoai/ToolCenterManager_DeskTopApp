from __future__ import annotations

from datetime import date
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.base import BaseRepository


class FinancialSettlementRepository(BaseRepository[FinancialSettlement]):
    """Persistence adapter for FinancePeriod settlement snapshots."""

    def __init__(self, session: Session) -> None:
        super().__init__(session, FinancialSettlement)

    def get_by_period_start(self, period_start: date) -> Optional[FinancialSettlement]:
        return self._session.scalar(
            select(FinancialSettlement).where(
                FinancialSettlement.finance_period_start == period_start
            )
        )

    def lock_chain(self) -> None:
        """Save, close and reopen settlements one after another, until commit.

        Each of them depends on the state of the other periods. Call it after
        ``lock_ledger`` and before the settlements are read.
        """
        lock_allocation(self._session, AllocationLock.SETTLEMENT_CHAIN)

    def latest_confirmed_before(self, period_start: date) -> Optional[FinancialSettlement]:
        return self._session.scalar(
            select(FinancialSettlement)
            .where(
                FinancialSettlement.status == FinancialSettlement.STATUS_CONFIRMED,
                FinancialSettlement.finance_period_start < period_start,
            )
            .order_by(FinancialSettlement.finance_period_start.desc())
            .limit(1)
        )

    def latest_confirmed_after(self, period_start: date) -> Optional[FinancialSettlement]:
        return self._session.scalar(
            select(FinancialSettlement)
            .where(
                FinancialSettlement.status == FinancialSettlement.STATUS_CONFIRMED,
                FinancialSettlement.finance_period_start > period_start,
            )
            .order_by(FinancialSettlement.finance_period_start.desc())
            .limit(1)
        )

    def list_confirmed(self) -> List[FinancialSettlement]:
        """Every closed period in date order; there is one row per period."""
        return list(self._session.scalars(
            select(FinancialSettlement)
            .where(FinancialSettlement.status == FinancialSettlement.STATUS_CONFIRMED)
            .order_by(FinancialSettlement.finance_period_start)
        ).all())
