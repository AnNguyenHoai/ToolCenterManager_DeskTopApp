"""Where the opening balance of a finance period comes from (FEAT-013, D-025).

The one authority for Settlement, Wallet, Dashboard and Diagnostics: a period
opens with the money that was counted when the period before it was closed.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Iterable, Optional

from centermanager.models.finance_period import FinancePeriodDefinition
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.repositories.provider import RepositoryProvider

# Nothing was closed before this period: the user enters the balance.
MANUAL = "MANUAL"
# The actual closing balance of the period that ends the day before.
CARRIED = "CARRIED"
# Not known until the period before is closed.
WAITING = "WAITING"
# The period is closed and keeps the balance it was closed with.
CONFIRMED = "CONFIRMED"


@dataclass(frozen=True)
class OpeningBalance:
    source: str
    cash: Optional[Decimal]
    bank: Optional[Decimal]
    # For CARRIED the period it comes from; for WAITING what has to be done first.
    note: str = ""


def format_bounds(start: date, end: date) -> str:
    return f"{start:%d/%m/%Y} - {end:%d/%m/%Y}"


def format_money(value: Decimal) -> str:
    whole = value == value.to_integral_value()
    return f"{value:,.0f} ₫" if whole else f"{value:,.2f} ₫"


def follows(row, previous) -> bool:
    """Whether ``row`` starts the day after ``previous`` ends, whatever their lengths."""
    return previous.finance_period_end + timedelta(days=1) == row.finance_period_start


def resolve_opening(
    session, repository_provider: RepositoryProvider, period_start: date
) -> OpeningBalance:
    """The opening balance of the period that starts on ``period_start``."""
    settlements = repository_provider.financial_settlements(session)
    row = settlements.get_by_period_start(period_start)
    if row is not None and row.is_confirmed:
        return OpeningBalance(CONFIRMED, row.opening_cash, row.opening_bank)

    previous = settlements.latest_confirmed_before(period_start)
    if previous is None:
        typed = row is not None
        return OpeningBalance(
            MANUAL,
            row.opening_cash if typed else Decimal("0.00"),
            row.opening_bank if typed else Decimal("0.00"),
        )
    last_day = period_start - timedelta(days=1)
    if (
        previous.finance_period_end == last_day
        and previous.actual_closing_cash is not None
        and previous.actual_closing_bank is not None
    ):
        bounds = format_bounds(previous.finance_period_start, last_day)
        return OpeningBalance(
            CARRIED, previous.actual_closing_cash, previous.actual_closing_bank,
            f"Số thực tế cuối kỳ {bounds}.",
        )
    return OpeningBalance(
        WAITING, None, None,
        _what_to_close_first(session, repository_provider, last_day, previous),
    )


def _what_to_close_first(
    session, repository_provider: RepositoryProvider, last_day: date,
    previous: FinancialSettlement,
) -> str:
    covering = repository_provider.finance_periods(session).list_covering(last_day)
    if len(covering) != 1:
        return (
            f"Chưa có: ngày {last_day:%d/%m/%Y} không thuộc đúng một kỳ nào. "
            "Cần cấu hình kỳ cho những ngày đó rồi chốt."
        )
    period = FinancePeriodDefinition.resolved_for_configuration(covering[0], last_day)
    bounds = format_bounds(period.period_start, period.period_end)
    if previous.finance_period_start == period.period_start:
        # Closed under a configuration that has been changed since.
        return f"Chưa có, cần mở lại rồi chốt lại kỳ {bounds} vì ngày cuối kỳ đã đổi."
    return f"Chưa có, cần chốt kỳ {bounds}."


@dataclass(frozen=True)
class ChainProblem:
    """A closed period that does not continue the closed period before it."""

    settlement_id: int
    period: str
    previous_period: str
    # The wallets whose opening balance differs; empty if a period in between is open.
    wallets: tuple[str, ...]


def chain_problems(confirmed: Iterable) -> list[ChainProblem]:
    """Compare each closed period with the one before; ``confirmed`` is in date order."""
    problems = []
    previous = None
    for row in confirmed:
        if previous is not None:
            differing = tuple(
                wallet for wallet, opening, closing in (
                    ("Cash", row.opening_cash, previous.actual_closing_cash),
                    ("Bank", row.opening_bank, previous.actual_closing_bank),
                ) if opening != closing
            )
            linked = follows(row, previous)
            if not linked or differing:
                problems.append(ChainProblem(
                    settlement_id=row.id,
                    period=format_bounds(row.finance_period_start, row.finance_period_end),
                    previous_period=format_bounds(
                        previous.finance_period_start, previous.finance_period_end
                    ),
                    wallets=differing if linked else (),
                ))
        previous = row
    return problems
