# -*- coding: utf-8 -*-
"""Persistence boundary for tuition adjustment ledger rows."""
from __future__ import annotations

from decimal import Decimal
from typing import Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session, aliased

from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.repositories.base import BaseRepository


class TuitionAdjustmentRepository(BaseRepository[TuitionAdjustment]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, TuitionAdjustment)

    def add(self, adjustment: TuitionAdjustment) -> TuitionAdjustment:
        self._session.add(adjustment)
        return adjustment

    def flush(self) -> None:
        self._session.flush()

    def refresh(self, adjustment: TuitionAdjustment) -> TuitionAdjustment:
        self._session.refresh(adjustment)
        return adjustment

    def has_for_enrollment(self, enrollment_id: int) -> bool:
        return (
            self._session.query(TuitionAdjustment.id)
            .filter(TuitionAdjustment.enrollment_id == enrollment_id)
            .first()
            is not None
        )

    def get_by_id(self, adjustment_id: int) -> Optional[TuitionAdjustment]:
        return self._session.query(TuitionAdjustment).filter(
            TuitionAdjustment.id == adjustment_id
        ).first()

    def get_by_idempotency_key(self, key: str) -> Optional[TuitionAdjustment]:
        return self._session.query(TuitionAdjustment).filter(
            TuitionAdjustment.idempotency_key == key
        ).first()

    def acquire_command_lock(
        self, enrollment_id: int, origin_income_id: Optional[int] = None
    ) -> Tuple[object, object]:
        """Serialize adjustment check-then-act reads before any balance/cap decision.

        SQLite ignores ``FOR UPDATE``. Runtime deployments therefore need a writer
        reservation before reading refundable settlement/origin caps; otherwise two
        distinct idempotency keys can both observe the same pre-refund balance.
        ``BEGIN IMMEDIATE`` matches the transfer concurrency contract and makes the
        second writer wait until the first adjustment commits or rolls back.

        Databases with row locking keep the narrower Enrollment/origin ``FOR UPDATE``
        behavior.
        """
        from centermanager.models.enrollment import Enrollment
        from centermanager.models.income import Income

        bind = self._session.get_bind()
        dialect = getattr(getattr(bind, "dialect", None), "name", "")
        if dialect == "sqlite":
            self._session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            enrollment_query = self._session.query(Enrollment)
            income_query = self._session.query(Income)
        else:
            enrollment_query = self._session.query(Enrollment).with_for_update()
            income_query = self._session.query(Income).with_for_update()

        enrollment = enrollment_query.filter(Enrollment.id == enrollment_id).first()
        origin = None
        if origin_income_id is not None:
            origin = income_query.filter(Income.id == origin_income_id).first()
        return enrollment, origin

    def lock_origin_income(self, income_id: int):
        """Legacy narrow lock helper; new adjustment commands use acquire_command_lock."""
        from centermanager.models.income import Income

        return self._session.query(Income).filter(Income.id == income_id).with_for_update().first()

    def lock_enrollment(self, enrollment_id: int):
        """Legacy narrow lock helper; new adjustment commands use acquire_command_lock."""
        from centermanager.models.enrollment import Enrollment

        return self._session.query(Enrollment).filter(Enrollment.id == enrollment_id).with_for_update().first()

    def sum_refunds_for_origin(self, origin_income_id: int) -> Decimal:
        value = self._session.query(func.coalesce(func.sum(TuitionAdjustment.amount), 0)).filter(
            TuitionAdjustment.kind == TuitionAdjustment.KIND_REFUND,
            TuitionAdjustment.origin_income_id == origin_income_id,
        ).scalar()
        return Decimal(str(value or 0))

    def get_refund_invoice_status(self, refund: TuitionAdjustment) -> Optional[str]:
        """The invoice label of the Income that holds the refund's money (FEAT-017)."""
        from centermanager.models.income import Income

        return self._session.query(Income.invoice_status).filter(
            Income.id == refund.linked_income_id
        ).scalar()

    def refund_reversed_credit(self, income_id: int) -> bool:
        """Whether ``income_id`` is a refund that took credit back (D-028)."""
        refund = aliased(TuitionAdjustment)
        return (
            self._session.query(TuitionAdjustment.id)
            .join(refund, refund.id == TuitionAdjustment.origin_adjustment_id)
            .filter(
                TuitionAdjustment.kind == TuitionAdjustment.KIND_CREDIT_REVERSAL,
                refund.linked_income_id == income_id,
            )
            .first()
            is not None
        )
