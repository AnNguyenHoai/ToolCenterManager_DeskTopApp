from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

from centermanager.core.wallet import Wallet


@dataclass(frozen=True)
class WalletBalanceDTO:
    wallet: Wallet
    # None while the period before is not closed; then the closing is unknown too.
    opening_balance: Optional[Decimal]
    realized_income: Decimal
    realized_expense: Decimal
    expected_closing: Optional[Decimal]
    # Money moved from or to the other wallet: neither income nor expense.
    transfer_in: Decimal = Decimal("0.00")
    transfer_out: Decimal = Decimal("0.00")
    # realized_income by invoice (FEAT-017); the three always add up to it.
    income_invoiced: Decimal = Decimal("0.00")
    income_not_invoiced: Decimal = Decimal("0.00")
    income_unclassified: Decimal = Decimal("0.00")

    @property
    def movement(self) -> Decimal:
        return (
            self.realized_income - self.realized_expense
            + self.transfer_in - self.transfer_out
        )


@dataclass(frozen=True)
class WalletPeriodSummaryDTO:
    period_start: date
    period_end: date
    cash: WalletBalanceDTO
    bank: WalletBalanceDTO

    def for_wallet(self, wallet: Wallet) -> WalletBalanceDTO:
        if wallet == Wallet.CASH:
            return self.cash
        if wallet == Wallet.BANK:
            return self.bank
        raise ValueError(f"Unsupported wallet: {wallet!r}")

    @property
    def realized_income_total(self) -> Decimal:
        return self.cash.realized_income + self.bank.realized_income

    @property
    def realized_expense_total(self) -> Decimal:
        return self.cash.realized_expense + self.bank.realized_expense

    @property
    def net_realized_cashflow(self) -> Decimal:
        return self.realized_income_total - self.realized_expense_total
