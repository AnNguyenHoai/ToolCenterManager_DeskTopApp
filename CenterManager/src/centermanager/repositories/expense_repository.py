# -*- coding: utf-8 -*-
from datetime import date
from decimal import Decimal
from typing import List, Optional

from sqlalchemy import desc, func, or_, select
from sqlalchemy.orm import Session

from centermanager.core.clock import get_clock
from centermanager.core.wallet import WalletMappingError, wallet_aliases
from centermanager.models.expense import Expense
from centermanager.repositories.allocation_lock import has_advisory_locks, lock_submission
from centermanager.repositories.base import BaseRepository
from centermanager.repositories.sort_order import sort_order


class ExpenseRepository(BaseRepository[Expense]):
    """Expense persistence with server-side filtering, sorting and paging."""

    @staticmethod
    def _money(value) -> Decimal:
        """Normalize a SQL aggregate result to the Numeric(14, 4) money scale."""
        return Decimal(str(value or 0)).quantize(Decimal("0.0001"))


    # ``Paid`` is retained as a legacy realized state for existing databases/tests.
    REALIZED_STATUSES = ("Completed", "Paid")
    SORT_COLUMNS = {
        "payment_date": Expense.payment_date,
        "category": Expense.category,
        "description": Expense.description,
        "amount": Expense.amount,
        "payment_method": Expense.payment_method,
        "paid_by": Expense.paid_by,
        "status": Expense.status,
        "created_at": Expense.created_at,
    }

    def __init__(self, session: Session):
        super().__init__(session, Expense)

    def add(self, expense: Expense) -> Expense:
        self._session.add(expense)
        return expense

    def flush(self) -> None:
        """Materialize pending Expense identity inside the caller transaction."""
        self._session.flush()

    def lock_submission(self, key: str) -> None:
        """Wait for a parallel copy of the same Save command to finish."""
        lock_submission(self._session, key)

    def lock_current(self, expense: Expense) -> None:
        """Lock the row and read it again, as another user may have changed it."""
        if not has_advisory_locks(self._session):
            return
        self._session.execute(select(Expense.id).where(Expense.id == expense.id).with_for_update())
        self._session.refresh(expense)

    def get_by_idempotency_key(self, key: str) -> Optional[Expense]:
        """Fetch a durable Save command from the authoritative ledger."""
        return self._session.query(Expense).filter(
            Expense.idempotency_key == key
        ).first()

    def get_by_id(self, expense_id: int) -> Optional[Expense]:
        return self._session.query(Expense).filter(
            Expense.id == expense_id,
            Expense.deleted_at.is_(None),
        ).first()

    def get_by_id_including_deleted(self, expense_id: int) -> Optional[Expense]:
        return self._session.query(Expense).filter(Expense.id == expense_id).first()

    @staticmethod
    def _payment_method_values(payment_method: str):
        try:
            return wallet_aliases(payment_method)
        except WalletMappingError:
            return (payment_method,)

    def _filtered_query(
        self,
        category: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        search_text: Optional[str] = None,
        finance_period_start: Optional[date] = None,
        realized_only: bool = False,
    ):
        query = self._session.query(Expense).filter(Expense.deleted_at.is_(None))
        if finance_period_start:
            query = query.filter(Expense.payment_date >= finance_period_start)
        if category:
            query = query.filter(Expense.category == category)
        if payment_method:
            query = query.filter(
                Expense.payment_method.in_(self._payment_method_values(payment_method))
            )
        if realized_only:
            query = query.filter(Expense.status.in_(self.REALIZED_STATUSES))
        elif status:
            if status == "Completed":
                query = query.filter(Expense.status.in_(self.REALIZED_STATUSES))
            else:
                query = query.filter(Expense.status == status)
        if date_from:
            query = query.filter(Expense.payment_date >= date_from)
        if date_to:
            query = query.filter(Expense.payment_date <= date_to)
        if search_text:
            search = f"%{search_text}%"
            query = query.filter(
                or_(
                    Expense.category.ilike(search),
                    Expense.description.ilike(search),
                    Expense.paid_by.ilike(search),
                    Expense.note.ilike(search),
                )
            )
        return query

    def list_active(
        self,
        category: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        search_text: Optional[str] = None,
        offset: int = 0,
        limit: int = 20,
        finance_period_start: Optional[date] = None,
        sort_by: str = "payment_date",
        ascending: bool = False,
        realized_only: bool = False,
    ) -> List[Expense]:
        query = self._filtered_query(
            category=category,
            payment_method=payment_method,
            status=status,
            date_from=date_from,
            date_to=date_to,
            search_text=search_text,
            finance_period_start=finance_period_start,
            realized_only=realized_only,
        )
        column = self.SORT_COLUMNS.get(sort_by, Expense.payment_date)
        ordering = sort_order(self._session, column, ascending)
        query = query.order_by(ordering, desc(Expense.created_at), desc(Expense.id))
        return query.offset(max(0, offset)).limit(max(1, limit)).all()

    def count_active(
        self,
        category: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        search_text: Optional[str] = None,
        finance_period_start: Optional[date] = None,
        realized_only: bool = False,
    ) -> int:
        return self._filtered_query(
            category=category,
            payment_method=payment_method,
            status=status,
            date_from=date_from,
            date_to=date_to,
            search_text=search_text,
            finance_period_start=finance_period_start,
            realized_only=realized_only,
        ).count()

    def sum_filtered_amount(
        self,
        category: Optional[str] = None,
        payment_method: Optional[str] = None,
        status: Optional[str] = None,
        date_from: Optional[date] = None,
        date_to: Optional[date] = None,
        search_text: Optional[str] = None,
        finance_period_start: Optional[date] = None,
        realized_only: bool = False,
    ) -> Decimal:
        query = self._filtered_query(
            category=category,
            payment_method=payment_method,
            status=status,
            date_from=date_from,
            date_to=date_to,
            search_text=search_text,
            finance_period_start=finance_period_start,
            realized_only=realized_only,
        )
        total = query.with_entities(func.coalesce(func.sum(Expense.amount), 0)).scalar()
        return self._money(total)

    def aggregate_realized_amounts_by_payment_method(
        self,
        *,
        date_from: date,
        date_to: date,
        realized_only: bool = True,
        finance_period_start: Optional[date] = None,
    ):
        """Return complete Expense totals grouped by payment method in SQL.

        Settlement callers pass ``realized_only=True`` explicitly so the
        service boundary owns the realized-ledger policy while aggregation
        remains uncapped and database-side.
        """
        query = self._session.query(
            Expense.payment_method,
            func.coalesce(func.sum(Expense.amount), 0),
        ).filter(
            Expense.deleted_at.is_(None),
            Expense.payment_date >= date_from,
            Expense.payment_date <= date_to,
        )
        if realized_only:
            query = query.filter(Expense.status.in_(self.REALIZED_STATUSES))
        if finance_period_start is not None:
            query = query.filter(Expense.payment_date >= finance_period_start)
        return [
            (payment_method, self._money(amount))
            for payment_method, amount in query.group_by(Expense.payment_method).all()
        ]

    def soft_delete(self, expense: Expense) -> None:
        expense.deleted_at = get_clock().now()
