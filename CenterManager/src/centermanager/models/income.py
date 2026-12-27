# -*- coding: utf-8 -*-
"""
Income model - records income transactions.

EP-FIN-06 adds an explicit lifecycle so voiding a financial transaction is
separate from soft deletion. Transaction identity remains stable after creation.
TUITION-07 adds explicit Enrollment attribution for tuition payments while
payment_date continues to own accounting-period placement only.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional, TYPE_CHECKING
from decimal import Decimal

from sqlalchemy import CheckConstraint, String, Numeric, Date, Text, ForeignKey, DateTime, Integer
from sqlalchemy.orm import Mapped, mapped_column, relationship

from centermanager.database.base import Base
from centermanager.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from centermanager.models.student import Student
    from centermanager.models.class_ import Class
    from centermanager.models.enrollment import Enrollment


class Income(Base, TimestampMixin):
    __tablename__ = "incomes"
    __table_args__ = (
        CheckConstraint(
            "invoice_status IN ('INVOICED', 'NOT_INVOICED')", name="ck_income_invoice_status"
        ),
    )

    STATUS_ACTIVE = "ACTIVE"
    STATUS_VOIDED = "VOIDED"

    id: Mapped[int] = mapped_column(primary_key=True)
    # FIN-03: client command identity survives retries and Git publication.
    # Nullable to preserve all historical entries; unique non-null keys
    # prevent duplicate financial postings from repeated Save commands.
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(120), nullable=True, unique=True
    )


    student_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("students.id"), nullable=True
    )
    class_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("classes.id"), nullable=True
    )
    # Canonical tuition-contract attribution. Historical Tuition rows remain NULL
    # until an explicit reconciliation action links them to an Enrollment.
    enrollment_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("enrollments.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    amount: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    income_type: Mapped[str] = mapped_column(String(50), nullable=False)
    payment_method: Mapped[str] = mapped_column(String(50), nullable=False)
    # INVOICED or NOT_INVOICED (core/invoice.py). NULL: from before FEAT-017, unclassified.
    invoice_status: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    payment_date: Mapped[date] = mapped_column(Date, nullable=False)
    payment_period: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    finance_period_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("finance_periods.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    finance_period_start: Mapped[Optional[date]] = mapped_column(Date, nullable=True)
    received_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Financial lifecycle.
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=STATUS_ACTIVE,
        server_default=STATUS_ACTIVE,
    )
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    voided_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    void_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Audit-safe tombstone. Rows are never hard-deleted by IncomeService.
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    student: Mapped[Optional[Student]] = relationship("Student", lazy="selectin")
    class_: Mapped[Optional[Class]] = relationship("Class", lazy="selectin")
    enrollment: Mapped[Optional[Enrollment]] = relationship("Enrollment", lazy="selectin")

    @property
    def is_active(self) -> bool:
        return self.deleted_at is None and self.status == self.STATUS_ACTIVE

    @property
    def is_voided(self) -> bool:
        return self.deleted_at is None and self.status == self.STATUS_VOIDED

    @property
    def tuition_attribution_status(self) -> str:
        if self.income_type != "Tuition":
            return "NOT_APPLICABLE"
        return "LINKED" if self.enrollment_id is not None else "UNRESOLVED_LEGACY"

    def __repr__(self) -> str:
        return (
            f"<Income(id={self.id}, student_id={self.student_id}, "
            f"enrollment_id={self.enrollment_id}, amount={self.amount}, "
            f"status={self.status})>"
        )
