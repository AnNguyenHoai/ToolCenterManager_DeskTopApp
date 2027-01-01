# -*- coding: utf-8 -*-
"""What one tuition contract still owes today."""
from __future__ import annotations

from decimal import Decimal

from centermanager.core.clock import get_clock
from centermanager.services.tuition_accrual_service import TuitionAccrualService


def contract_balance(provider, session, enrollment, sessions) -> Decimal:
    """Accrued minus paid as of today: above 0 is owed, below 0 is paid ahead.

    ``sessions`` are those of the class. Raises TuitionAccrualUnresolvedError for a
    contract that cannot be priced.
    """
    today = get_clock().today()
    accrual = TuitionAccrualService.calculate_from_records(enrollment, sessions, today)
    settled = provider.incomes(session).sum_active_tuition_for_enrollment(
        int(enrollment.id), as_of_date=today
    )
    return Decimal(accrual.net_accrued) - Decimal(settled)


__all__ = ["contract_balance"]
