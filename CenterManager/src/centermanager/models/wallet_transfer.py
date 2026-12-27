# -*- coding: utf-8 -*-
"""Money moved between the Cash and the Bank wallet of the center (FEAT-014)."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Optional

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from centermanager.database.base import Base
from centermanager.models.mixins import TimestampMixin


class WalletTransfer(Base, TimestampMixin):
    """Neither Income nor Expense: the total of both wallets stays the same.

    A row is never edited or deleted. A wrong one is voided and entered again.
    """

    __tablename__ = "wallet_transfers"

    STATUS_ACTIVE = "ACTIVE"
    STATUS_VOIDED = "VOIDED"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # The key of the form, so that the same command sent twice is stored once.
    idempotency_key: Mapped[Optional[str]] = mapped_column(
        String(120), nullable=True, unique=True
    )
    transfer_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    finance_period_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("finance_periods.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    from_wallet: Mapped[str] = mapped_column(String(10), nullable=False)
    to_wallet: Mapped[str] = mapped_column(String(10), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default=STATUS_ACTIVE, server_default=STATUS_ACTIVE
    )
    created_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    voided_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    voided_by: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    void_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_wallet_transfer_amount"),
        CheckConstraint(
            "from_wallet IN ('CASH', 'BANK') AND to_wallet IN ('CASH', 'BANK') "
            "AND from_wallet <> to_wallet",
            name="ck_wallet_transfer_wallets",
        ),
        CheckConstraint("status IN ('ACTIVE', 'VOIDED')", name="ck_wallet_transfer_status"),
    )

    @property
    def is_active(self) -> bool:
        return self.status == self.STATUS_ACTIVE

    def __repr__(self) -> str:
        return f"<WalletTransfer(id={self.id}, {self.from_wallet}->{self.to_wallet}, {self.status})>"
