# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.repositories.allocation_lock import has_advisory_locks, lock_submission
from centermanager.repositories.base import BaseRepository


class WalletTransferRepository(BaseRepository[WalletTransfer]):
    """Persistence of the transfers between the Cash and the Bank wallet."""

    SORT_COLUMNS = {
        "transfer_date": WalletTransfer.transfer_date,
        "amount": WalletTransfer.amount,
    }

    def __init__(self, session: Session) -> None:
        super().__init__(session, WalletTransfer)

    def lock_submission(self, key: str) -> None:
        """Wait for a parallel copy of the same Save command to finish."""
        lock_submission(self._session, key)

    def lock_current(self, transfer: WalletTransfer) -> None:
        """Lock the row and read it again, as another user may have voided it."""
        if not has_advisory_locks(self._session):
            return
        self._session.execute(
            select(WalletTransfer.id).where(WalletTransfer.id == transfer.id).with_for_update()
        )
        self._session.refresh(transfer)

    def get_by_idempotency_key(self, key: str) -> Optional[WalletTransfer]:
        return self._session.scalar(
            select(WalletTransfer).where(WalletTransfer.idempotency_key == key)
        )

    @staticmethod
    def _conditions(
        date_from: Optional[date], date_to: Optional[date], status: Optional[str]
    ) -> list:
        conditions = []
        if date_from is not None:
            conditions.append(WalletTransfer.transfer_date >= date_from)
        if date_to is not None:
            conditions.append(WalletTransfer.transfer_date <= date_to)
        if status:
            conditions.append(WalletTransfer.status == status)
        return conditions

    def list_filtered(
        self,
        *,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status: Optional[str] = None,
        sort_by: str = "transfer_date",
        ascending: bool = False,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> List[WalletTransfer]:
        column = self.SORT_COLUMNS.get(sort_by, WalletTransfer.transfer_date)
        return list(self._session.scalars(
            select(WalletTransfer)
            .where(*self._conditions(date_from, date_to, status))
            .order_by(column.asc() if ascending else column.desc(), WalletTransfer.id.desc())
            .offset(offset)
            .limit(limit)
        ).all())

    def count_filtered(
        self,
        *,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        status: Optional[str] = None,
    ) -> int:
        return self._session.scalar(
            select(func.count()).select_from(WalletTransfer)
            .where(*self._conditions(date_from, date_to, status))
        ) or 0

    def aggregate_active_amounts(
        self, *, date_from: date, date_to: date
    ) -> List[Tuple[str, str, Decimal]]:
        """Complete totals of the valid transfers as (from wallet, to wallet, amount)."""
        return [
            (source, target, Decimal(str(amount)))
            for source, target, amount in self._session.execute(
                select(
                    WalletTransfer.from_wallet, WalletTransfer.to_wallet,
                    func.sum(WalletTransfer.amount),
                )
                .where(*self._conditions(date_from, date_to, WalletTransfer.STATUS_ACTIVE))
                .group_by(WalletTransfer.from_wallet, WalletTransfer.to_wallet)
            )
        ]
