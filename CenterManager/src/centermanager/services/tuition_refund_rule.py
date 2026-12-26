# -*- coding: utf-8 -*-
"""How real money and non-cash credit share an Enrollment's balance (D-021, D-028).

A discount given when tuition is collected is spread evenly over the lessons, so
every part of the balance holds money and credit in the same proportion. Amounts
are rounded down: money is never paid out, or moved, beyond its share.
"""
from __future__ import annotations

from decimal import ROUND_DOWN, Decimal
from typing import Optional

_PAID_OUT = Decimal("0.01")
_LEDGER = Decimal("0.0001")
_ZERO = Decimal("0")


def money_part(amount: Decimal, cash: Decimal, total: Decimal) -> Decimal:
    """The real money in ``amount``, taken from a balance of ``total`` that holds ``cash``."""
    if cash <= 0 or total <= 0:
        return _ZERO
    return min(amount * cash / total, amount)


def refundable_money(cash: Decimal, total: Decimal, accrued: Decimal) -> Decimal:
    """The unlearned part of the settled tuition, without its credit; not rounded."""
    return money_part(max(total - accrued, _ZERO), cash, total)


def round_refund(amount: Decimal) -> Decimal:
    return amount.quantize(_PAID_OUT, rounding=ROUND_DOWN)


def credit_to_reverse(refund: Decimal, cash: Decimal, total: Decimal) -> Decimal:
    """The credit of the refunded lessons, which would otherwise stay as a balance."""
    credit = total - cash
    if cash <= 0 or credit <= 0:
        return _ZERO
    return (refund * credit / cash).quantize(_LEDGER, rounding=ROUND_DOWN)


def transferred_money(
    amount: Decimal, cash: Optional[Decimal], total: Decimal
) -> Optional[Decimal]:
    """The real money in a transferred balance; None while that of the source is unknown."""
    if amount == 0:
        return _ZERO
    if cash is None:
        return None
    return money_part(amount, cash, total).quantize(_LEDGER, rounding=ROUND_DOWN)
