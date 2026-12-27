from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Iterable, Optional, Tuple

from sqlalchemy.orm import sessionmaker

from centermanager.core.capabilities import Capability
from centermanager.core.current_user import get_current_user
from centermanager.core.invoice import INVOICED, NOT_INVOICED
from centermanager.core.permission_guard import require_permission
from centermanager.core.wallet import Wallet, resolve_wallet
from centermanager.dto.wallet_dto import WalletBalanceDTO, WalletPeriodSummaryDTO
from centermanager.repositories.provider import (
    RepositoryProvider,
    create_default_repository_provider,
)
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.opening_balance import OpeningBalance, resolve_opening


_MONEY_QUANTUM = Decimal("0.01")


class WalletService:
    """Canonical Wallet V2 read model over realized Income, Expense and wallet transfers.

    This service owns the Cash/Bank aggregation semantics. Unknown historical
    aliases fail explicitly so live accounting never guesses or silently drops
    money. Settlement may call ``_calculate_in_session`` inside its own atomic
    confirmation transaction.
    """

    def __init__(
        self,
        session_factory: sessionmaker,
        repository_provider: Optional[RepositoryProvider] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repository_provider = (
            repository_provider or create_default_repository_provider()
        )

    @staticmethod
    def _money(value: Any) -> Decimal:
        if value is None:
            return Decimal("0.00")
        return Decimal(str(value)).quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)

    @classmethod
    def aggregate_wallet_rows(
        cls,
        rows: Iterable[Tuple[Optional[str], Any]],
        *,
        source: str,
    ) -> dict[Wallet, Decimal]:
        """Map complete grouped SQL rows for Wallet, Settlement and Dashboard."""
        totals = {
            Wallet.CASH: Decimal("0.00"),
            Wallet.BANK: Decimal("0.00"),
        }
        for payment_method, amount in rows:
            try:
                wallet = resolve_wallet(payment_method)
            except ValueError as exc:
                raise ValueError(
                    f"{source} contains an unknown wallet alias {payment_method!r}; "
                    "financial totals cannot continue safely."
                ) from exc
            totals[wallet] += cls._money(amount)
        return {wallet: cls._money(amount) for wallet, amount in totals.items()}

    def _sum_rows(self, rows, *, source: str) -> dict[Wallet, Decimal]:
        return self.aggregate_wallet_rows(rows, source=source)

    @classmethod
    def split_income_by_invoice(
        cls, rows: Iterable[Tuple[Optional[str], Optional[str], Any]]
    ) -> dict[Wallet, dict[Optional[str], Decimal]]:
        """Each wallet's income (payment method, invoice status, amount) by invoice.

        The parts add up to ``aggregate_wallet_rows`` of the same rows. That total is
        rounded per payment method, so a cent left over by rounding the parts goes to
        the largest one.
        """
        rows = list(rows)
        methods: dict[Optional[str], Decimal] = {}
        for payment_method, _, amount in rows:
            methods[payment_method] = methods.get(payment_method, Decimal("0")) + amount
        totals = cls.aggregate_wallet_rows(methods.items(), source="Income ledger")
        split = {}
        for wallet, total in totals.items():
            parts = {INVOICED: Decimal("0"), NOT_INVOICED: Decimal("0"), None: Decimal("0")}
            for payment_method, invoice_status, amount in rows:
                if resolve_wallet(payment_method) == wallet:
                    parts[invoice_status] += amount
            largest = max(parts, key=lambda status: abs(parts[status]))
            parts = {status: cls._money(amount) for status, amount in parts.items()}
            parts[largest] += total - sum(parts.values())
            split[wallet] = parts
        return split

    @classmethod
    def aggregate_transfer_rows(
        cls, rows: Iterable[Tuple[str, str, Any]]
    ) -> tuple[dict[Wallet, Decimal], dict[Wallet, Decimal]]:
        """What the transfers (from wallet, to wallet, amount) add to and take from each wallet."""
        moved = cls.aggregate_wallet_rows(
            ((target, amount) for _, target, amount in rows), source="Wallet transfer ledger"
        )
        # There are only two wallets, so what one receives has left the other.
        return moved, {Wallet.CASH: moved[Wallet.BANK], Wallet.BANK: moved[Wallet.CASH]}

    def _calculate_in_session(
        self,
        session,
        *,
        period_start: date,
        period_end: date,
        opening_cash: Any = 0,
        opening_bank: Any = 0,
        realized_only: bool = True,
    ) -> WalletPeriodSummaryDTO:
        """Calculate complete Wallet activity in the caller transaction.

        Live accounting callers must pass ``realized_only=True``. The argument
        remains explicit so Settlement keeps ownership of its realized-ledger
        policy while WalletService owns canonical mapping and aggregation.
        """

        income_rows = self._repository_provider.incomes(
            session
        ).aggregate_active_amounts_by_invoice(
            finance_period_start=period_start,
            date_from=period_start,
            date_to=period_end,
        )
        expense_rows = self._repository_provider.expenses(
            session
        ).aggregate_realized_amounts_by_payment_method(
            date_from=period_start,
            date_to=period_end,
            realized_only=realized_only,
        )

        invoices = self.split_income_by_invoice(income_rows)
        income = {wallet: sum(parts.values()) for wallet, parts in invoices.items()}
        expense = self._sum_rows(expense_rows, source="Expense ledger")
        transfer_in, transfer_out = self.aggregate_transfer_rows(
            self._repository_provider.wallet_transfers(session).aggregate_active_amounts(
                date_from=period_start, date_to=period_end
            )
        )
        opening = {
            Wallet.CASH: None if opening_cash is None else self._money(opening_cash),
            Wallet.BANK: None if opening_bank is None else self._money(opening_bank),
        }

        def balance(wallet: Wallet) -> WalletBalanceDTO:
            start = opening[wallet]
            expected = None if start is None else (
                start + income[wallet] - expense[wallet]
                + transfer_in[wallet] - transfer_out[wallet]
            )
            return WalletBalanceDTO(
                wallet=wallet,
                opening_balance=opening[wallet],
                realized_income=income[wallet],
                realized_expense=expense[wallet],
                expected_closing=None if expected is None else self._money(expected),
                transfer_in=transfer_in[wallet],
                transfer_out=transfer_out[wallet],
                income_invoiced=invoices[wallet][INVOICED],
                income_not_invoiced=invoices[wallet][NOT_INVOICED],
                income_unclassified=invoices[wallet][None],
            )

        return WalletPeriodSummaryDTO(
            period_start=period_start,
            period_end=period_end,
            cash=balance(Wallet.CASH),
            bank=balance(Wallet.BANK),
        )

    @require_permission("finance.view")
    def get_opening(self, period_start: date) -> Optional[OpeningBalance]:
        """The opening balance that the settlement of this period shows.

        None for a user who may not see settlements.
        """
        if not AuthorizationService.allows(
            get_current_user(), Capability.FINANCE_SETTLEMENT_VIEW
        ):
            return None
        with self._session_factory() as session:
            return resolve_opening(session, self._repository_provider, period_start)

    @require_permission("finance.view")
    def get_period_summary(
        self,
        *,
        period_start: date,
        period_end: date,
        opening_cash: Any = None,
        opening_bank: Any = None,
    ) -> WalletPeriodSummaryDTO:
        """Without explicit balances the period opens as its settlement does."""
        with self._session_factory() as session:
            if opening_cash is None or opening_bank is None:
                opening = resolve_opening(session, self._repository_provider, period_start)
                opening_cash = opening.cash if opening_cash is None else opening_cash
                opening_bank = opening.bank if opening_bank is None else opening_bank
            return self._calculate_in_session(
                session,
                period_start=period_start,
                period_end=period_end,
                opening_cash=opening_cash,
                opening_bank=opening_bank,
                realized_only=True,
            )

    @require_permission("finance.view")
    def get_period_position(
        self, *, period_start: date, period_end: date
    ) -> WalletPeriodSummaryDTO:
        """The period as its settlement shows it, so far.

        A user who may not see settlements gets the movements without the balances.
        """
        opening = self.get_opening(period_start)
        with self._session_factory() as session:
            return self._calculate_in_session(
                session,
                period_start=period_start,
                period_end=period_end,
                opening_cash=None if opening is None else opening.cash,
                opening_bank=None if opening is None else opening.bank,
                realized_only=True,
            )
