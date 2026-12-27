# -*- coding: utf-8 -*-
"""First-class tuition refund and non-cash credit adjustment workflow."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from sqlalchemy.orm import sessionmaker

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.core.invoice import InvoiceStatusError, invoice_label, validate_invoice_status
from centermanager.core.permission_guard import require_permission
from centermanager.core.wallet import WalletMappingError, canonical_wallet_value
from centermanager.events.event_bus import EventBus
from centermanager.events.finance_events import FinanceDataChanged
from centermanager.models.income import Income
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.audit_service import AuditService
from centermanager.services.finance_ledger_guard import FinanceLedgerGuard
from centermanager.services.tuition_accrual_service import TuitionAccrualService, TuitionAccrualUnresolvedError
from centermanager.services.tuition_refund_rule import (
    credit_to_reverse,
    money_part,
    refundable_money,
    round_refund,
)

_MONEY_QUANTUM = Decimal("0.01")


class TuitionAdjustmentError(Exception):
    pass


class TuitionAdjustmentValidationError(TuitionAdjustmentError):
    pass


class RefundExceedsAvailableError(TuitionAdjustmentValidationError):
    """The message quotes the available amount, which is finance data (D-016)."""


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class _RefundLimit:
    cash: Decimal
    total: Decimal
    accrued: Decimal
    refundable: Decimal

    def credit_to_reverse(self, refund: Decimal) -> Decimal:
        return credit_to_reverse(refund, self.cash, self.total)


class TuitionAdjustmentService:
    """Create immutable adjustments with repository-owned persistence and locking."""

    def __init__(self, session_factory: sessionmaker, repository_provider: Optional[RepositoryProvider] = None,
                 audit_service: Optional[AuditService] = None, event_bus: Optional[EventBus] = None) -> None:
        self._session_factory = session_factory
        self._repository_provider = repository_provider or create_default_repository_provider()
        self._audit_service = audit_service or AuditService(session_factory, repository_provider=self._repository_provider)
        self._event_bus = event_bus

    @staticmethod
    def _reason(value: str) -> str:
        reason = (value or "").strip()
        if not reason:
            raise TuitionAdjustmentValidationError("Adjustment reason is required.")
        return reason

    @staticmethod
    def _idempotency_key(value: str) -> str:
        key = (value or "").strip()
        if not key:
            raise TuitionAdjustmentValidationError("Idempotency key is required.")
        if len(key) > 120:
            raise TuitionAdjustmentValidationError("Idempotency key is too long.")
        return key

    @staticmethod
    def _wallet(value: str) -> str:
        try:
            return canonical_wallet_value(value)
        except WalletMappingError as exc:
            raise TuitionAdjustmentValidationError(str(exc)) from exc

    @staticmethod
    def _actor_name(actor) -> str:
        return getattr(actor, "full_name", None) or getattr(actor, "username", None) or "System"

    @staticmethod
    def _is_integrity_conflict(exc: Exception) -> bool:
        """Recognize persistence integrity failures without importing ORM error types here."""
        return exc.__class__.__name__ == "IntegrityError" and exc.__class__.__module__.startswith("sqlalchemy")

    def _publish(self, adjustment: TuitionAdjustment) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(FinanceDataChanged(entity="tuition_adjustment", action=adjustment.kind.lower(), entity_id=adjustment.id))
        if adjustment.linked_income_id is not None:
            self._event_bus.publish(FinanceDataChanged(entity="income", action="created", entity_id=adjustment.linked_income_id))

    def _ensure_date_mutable(self, session, adjustment_date: date):
        try:
            resolved = FinanceLedgerGuard.ensure_date_mutable(session, self._repository_provider, adjustment_date)
            config = self._repository_provider.finance_periods(session).get_unique_effective(adjustment_date)
        except ValueError as exc:
            raise TuitionAdjustmentValidationError(str(exc)) from exc
        if config is None:
            raise TuitionAdjustmentValidationError(f"No accounting configuration covers adjustment date {adjustment_date.isoformat()}.")
        return config, resolved.period_start

    @staticmethod
    def _validate_date(value: date) -> date:
        if value is None:
            raise TuitionAdjustmentValidationError("Adjustment date is required.")
        if value > get_clock().today():
            raise TuitionAdjustmentValidationError("Adjustment date cannot be in the future.")
        return value

    @staticmethod
    def _validate_amount(value) -> Decimal:
        amount = _money(value)
        if amount <= 0:
            raise TuitionAdjustmentValidationError("Adjustment amount must be greater than 0.")
        return amount

    @staticmethod
    def _same_command(existing: TuitionAdjustment, *, kind: str, enrollment_id: int, amount: Decimal,
                      adjustment_date: date, origin_income_id: Optional[int], origin_adjustment_id: Optional[int],
                      wallet: Optional[str], reason: str) -> bool:
        return (
            existing.kind == kind and existing.enrollment_id == enrollment_id
            and _money(existing.amount) == amount and existing.adjustment_date == adjustment_date
            and existing.origin_income_id == origin_income_id
            and existing.origin_adjustment_id == origin_adjustment_id
            and existing.wallet == wallet and existing.reason == reason
        )

    @staticmethod
    def _invoice_status(value: Optional[str], origin_income_id: Optional[int]) -> Optional[str]:
        """The label the caller states; only a refund of a named payment may leave it out."""
        if value is None and origin_income_id is not None:
            return None
        try:
            return validate_invoice_status(value)
        except InvoiceStatusError as exc:
            raise TuitionAdjustmentValidationError(str(exc)) from exc

    @staticmethod
    def _refund_invoice_status(stated: Optional[str], origin: Optional[Income]) -> Optional[str]:
        """The refund is taken from the part its origin payment is in, also if unclassified."""
        if origin is None:
            return stated
        if stated is not None and stated != origin.invoice_status:
            raise TuitionAdjustmentValidationError(
                "Lần hoàn phải theo khoản thu gốc, đang ghi là "
                f"\"{invoice_label(origin.invoice_status)}\"."
            )
        return origin.invoice_status

    def _return_existing_or_conflict(
        self, repo, key: str, *, invoice_status: Optional[str] = None, **command
    ) -> Optional[TuitionAdjustment]:
        existing = repo.get_by_idempotency_key(key)
        if existing is None:
            return None
        if not self._same_command(existing, **command) or (
            invoice_status is not None and repo.get_refund_invoice_status(existing) != invoice_status
        ):
            raise TuitionAdjustmentValidationError("Idempotency key is already used by a different adjustment command.")
        existing.already_recorded = True
        return existing

    def _recover_integrity_conflict(self, exc: Exception, key: str, command: dict) -> TuitionAdjustment:
        if not self._is_integrity_conflict(exc):
            raise exc
        with self._session_factory() as replay_session:
            replay_repo = self._repository_provider.tuition_adjustments(replay_session)
            existing = self._return_existing_or_conflict(replay_repo, key, **command)
            if existing is not None:
                return existing
        raise TuitionAdjustmentValidationError(
            "Concurrent adjustment conflicted with the current command; retry with the same idempotency key."
        ) from exc

    def _refund_limit(self, session, enrollment, effective_date: date) -> _RefundLimit:
        """The money that may be refunded, and the balance it is taken from (D-021, D-028).

        A back-dated refund is also held to today's figures. Otherwise lessons and
        refunds after its date would not count, and learned tuition could be refunded.
        The amount is rounded down so that the refund never leaves a debt.
        """
        if enrollment.class_id is None:
            raise TuitionAdjustmentValidationError(
                "Enrollment has no class; the refundable tuition cannot be calculated."
            )
        sessions = self._repository_provider.sessions(session).get_by_class(enrollment.class_id)
        incomes = self._repository_provider.incomes(session)

        def balance_on(day: date):
            try:
                accrual = TuitionAccrualService.calculate_from_records(enrollment, sessions, day)
            except TuitionAccrualUnresolvedError as exc:
                raise TuitionAdjustmentValidationError(
                    "Tuition contract is not configured; the refundable tuition cannot be calculated."
                ) from exc
            settled = incomes.get_settled_tuition(int(enrollment.id), as_of_date=day)
            if settled.cash is None:
                raise TuitionAdjustmentValidationError(
                    "Chưa thể hoàn tiền: học phí của ghi danh này có phần đã chuyển lớp trước đây "
                    "mà không xác định được bao nhiêu là tiền thật, bao nhiêu là giảm giá. "
                    "Cần đối chiếu lại lần chuyển lớp đó."
                )
            return settled, accrual.net_accrued

        current_date = get_clock().today()
        today, accrued_today = balance_on(current_date)
        limits = [refundable_money(today.cash, today.total, accrued_today)]
        if effective_date != current_date:
            then, accrued_then = balance_on(effective_date)
            limits.append(refundable_money(then.cash, then.total, accrued_then))
            # The credit is taken back in today's proportion; on the earlier date, too,
            # money and credit together must not exceed what was unlearned.
            limits.append(money_part(max(then.total - accrued_then, Decimal("0")), today.cash, today.total))
        return _RefundLimit(
            cash=today.cash, total=today.total, accrued=accrued_today,
            refundable=round_refund(min(limits)),
        )

    def preview(self, enrollment_id: int, *, origin_income_id: Optional[int] = None,
                as_of_date: Optional[date] = None, amount=None) -> dict:
        """What can be refunded and why; ``amount`` asks about a smaller refund.

        ``credit_reversed`` is the discount that is taken back with the refund.
        """
        cutoff = as_of_date or get_clock().today()
        with self._session_factory() as session:
            enrollment = self._repository_provider.enrollments(session).get_by_id(enrollment_id)
            if enrollment is None:
                raise TuitionAdjustmentValidationError("Enrollment not found.")
            if getattr(enrollment, "reconciled_into_enrollment_id", None) is not None:
                raise TuitionAdjustmentValidationError(
                    "Enrollment has been reconciled into "
                    f"Enrollment #{enrollment.reconciled_into_enrollment_id}; "
                    "use the canonical Enrollment."
                )
            incomes = self._repository_provider.incomes(session)
            adjustments = self._repository_provider.tuition_adjustments(session)
            limit = self._refund_limit(session, enrollment, cutoff)
            refund = limit.refundable if amount is None else self._validate_amount(amount)
            if refund > limit.refundable:
                raise RefundExceedsAvailableError(
                    f"Refund amount {refund} exceeds refundable tuition {limit.refundable}."
                )
            result = {"enrollment_id": enrollment_id, "refundable_amount": limit.refundable,
                      "as_of_date": cutoff, "cash_collected": limit.cash,
                      "credit_balance": limit.total - limit.cash, "accrued_tuition": limit.accrued,
                      "credit_reversed": limit.credit_to_reverse(refund)}
            if origin_income_id is not None:
                origin = incomes.get_by_id(origin_income_id)
                if (origin is None or origin.income_type != "Tuition" or origin.status != Income.STATUS_ACTIVE
                        or _money(origin.amount) <= 0 or origin.enrollment_id != enrollment_id):
                    raise TuitionAdjustmentValidationError("Origin must be a positive ACTIVE Tuition payment for this Enrollment.")
                refunded = _money(adjustments.sum_refunds_for_origin(origin_income_id))
                result["origin_remaining_refundable"] = max(_money(origin.amount) - refunded, Decimal("0.00"))
            return result

    @require_permission("finance.income.create")
    def refund(self, enrollment_id: int, amount, payment_method: str, adjustment_date: date, *, reason: str,
               idempotency_key: str, origin_income_id: Optional[int] = None, prepaid_only: bool = False,
               invoice_status: Optional[str] = None) -> TuitionAdjustment:
        """Refund tuition that has been paid in real money but not yet learned (D-021).

        The discount of those lessons is taken back in the same transaction (D-028).

        ``prepaid_only`` changes nothing: every refund has that limit. It stays
        so that older callers and clients can still send it.

        ``invoice_status`` says from which part of the income the refund is taken
        (FEAT-017). With an origin payment it is that of the payment; without one it
        is required.
        """
        stated_invoice = self._invoice_status(invoice_status, origin_income_id)
        value = self._validate_amount(amount)
        effective_date = self._validate_date(adjustment_date)
        resolved_reason = self._reason(reason)
        key = self._idempotency_key(idempotency_key)
        wallet = self._wallet(payment_method)
        command = dict(kind=TuitionAdjustment.KIND_REFUND, enrollment_id=enrollment_id, amount=value,
                       adjustment_date=effective_date, origin_income_id=origin_income_id, origin_adjustment_id=None,
                       wallet=wallet, reason=resolved_reason, invoice_status=stated_invoice)
        try:
            with self._session_factory() as session:
                adjustments = self._repository_provider.tuition_adjustments(session)
                self._repository_provider.finance_periods(session).lock_ledger([effective_date])
                enrollment, origin = adjustments.acquire_command_lock(enrollment_id, origin_income_id)
                existing = self._return_existing_or_conflict(adjustments, key, **command)
                if existing is not None:
                    return existing
                if enrollment is None:
                    raise TuitionAdjustmentValidationError("Enrollment not found.")
                if getattr(enrollment, "reconciled_into_enrollment_id", None) is not None:
                    raise TuitionAdjustmentValidationError(
                        "Enrollment has been reconciled into "
                        f"Enrollment #{enrollment.reconciled_into_enrollment_id}; "
                        "use the canonical Enrollment."
                    )
                incomes = self._repository_provider.incomes(session)
                if origin_income_id is not None:
                    if (origin is None or origin.deleted_at is not None or origin.income_type != "Tuition"
                            or origin.status != Income.STATUS_ACTIVE or _money(origin.amount) <= 0):
                        raise TuitionAdjustmentValidationError("Origin must be an ACTIVE positive Tuition payment.")
                    if origin.enrollment_id != enrollment_id:
                        raise TuitionAdjustmentValidationError("Origin payment belongs to a different Enrollment.")
                    already_refunded = _money(adjustments.sum_refunds_for_origin(origin_income_id))
                    remaining = max(_money(origin.amount) - already_refunded, Decimal("0.00"))
                    if value > remaining:
                        raise RefundExceedsAvailableError(f"Refund amount {value} exceeds origin remaining refundable {remaining}.")
                refund_invoice = self._refund_invoice_status(stated_invoice, origin)
                limit = self._refund_limit(session, enrollment, effective_date)
                if value > limit.refundable:
                    raise RefundExceedsAvailableError(
                        f"Refund amount {value} exceeds refundable tuition {limit.refundable}."
                    )
                accounting_config, accounting_period_start = self._ensure_date_mutable(session, effective_date)
                actor = get_current_user()
                income = Income(student_id=enrollment.student_id, class_id=enrollment.class_id, enrollment_id=enrollment.id,
                                amount=-value, income_type="Tuition", payment_method=wallet,
                                invoice_status=refund_invoice, payment_date=effective_date,
                                payment_period="REFUND", finance_period_id=accounting_config.id,
                                finance_period_start=accounting_period_start, received_by=self._actor_name(actor),
                                note=f"tuition_adjustment_refund; reason={resolved_reason}", status=Income.STATUS_ACTIVE)
                incomes.add(income)
                incomes.flush()
                adjustment = TuitionAdjustment(enrollment_id=enrollment.id, origin_income_id=origin_income_id,
                                               linked_income_id=income.id, kind=TuitionAdjustment.KIND_REFUND,
                                               amount=value, adjustment_date=effective_date, wallet=wallet,
                                               reason=resolved_reason, idempotency_key=key,
                                               created_by=getattr(actor, "username", None))
                adjustments.add(adjustment)
                adjustments.flush()
                credit_reversed = limit.credit_to_reverse(value)
                if credit_reversed > 0:
                    adjustments.add(TuitionAdjustment(
                        enrollment_id=enrollment.id, origin_adjustment_id=adjustment.id,
                        kind=TuitionAdjustment.KIND_CREDIT_REVERSAL, amount=credit_reversed,
                        adjustment_date=effective_date, reason=resolved_reason,
                        idempotency_key=f"credit-reversal:refund:{adjustment.id}",
                        created_by=getattr(actor, "username", None),
                    ))
                    adjustments.flush()
                self._audit_service.record_in_session(
                    session, action="TUITION_REFUND", module="tuition", target_type="tuition_adjustment",
                    target_id=adjustment.id, target_name=f"Tuition Refund #{adjustment.id}", actor=actor,
                    details={"enrollment_id": enrollment.id, "origin_income_id": origin_income_id,
                             "linked_income_id": income.id, "amount": str(value), "wallet": wallet,
                             "invoice_status": refund_invoice,
                             "credit_reversed": str(credit_reversed),
                             "adjustment_date": effective_date.isoformat(),
                             "accounting_period_start": accounting_period_start.isoformat(),
                             "idempotency_key": key, "reason": resolved_reason},
                    entity_type="TuitionAdjustment", entity_id=adjustment.id,
                    summary=f"Tuition refund for Enrollment#{enrollment.id}")
                record_for_active_write(
                    session, module="tuition", action="REFUND",
                    entity_type="TuitionAdjustment", entity_id=adjustment.id,
                    summary_args={"tuition_adjustment_id": adjustment.id, "enrollment_id": enrollment.id},
                )
                session.commit()
                mirror_after_successful_commit(session)
                adjustments.refresh(adjustment)
        except Exception as exc:
            return self._recover_integrity_conflict(exc, key, command)
        self._publish(adjustment)
        return adjustment

    @require_permission("finance.income.create")
    def credit_adjustment(self, enrollment_id: int, amount, adjustment_date: date, *, reason: str,
                          idempotency_key: str, origin_adjustment_id: Optional[int] = None,
                          cap_to_outstanding: bool = False) -> TuitionAdjustment:
        value = self._validate_amount(amount)
        effective_date = self._validate_date(adjustment_date)
        resolved_reason = self._reason(reason)
        key = self._idempotency_key(idempotency_key)
        command = dict(kind=TuitionAdjustment.KIND_CREDIT, enrollment_id=enrollment_id, amount=value,
                       adjustment_date=effective_date, origin_income_id=None, origin_adjustment_id=origin_adjustment_id,
                       wallet=None, reason=resolved_reason)
        try:
            with self._session_factory() as session:
                adjustments = self._repository_provider.tuition_adjustments(session)
                self._repository_provider.finance_periods(session).lock_ledger([effective_date])
                enrollment, _ = adjustments.acquire_command_lock(enrollment_id)
                existing = self._return_existing_or_conflict(adjustments, key, **command)
                if existing is not None:
                    return existing
                if enrollment is None:
                    raise TuitionAdjustmentValidationError("Enrollment not found.")
                if getattr(enrollment, "reconciled_into_enrollment_id", None) is not None:
                    raise TuitionAdjustmentValidationError(
                        "Enrollment has been reconciled into "
                        f"Enrollment #{enrollment.reconciled_into_enrollment_id}; "
                        "use the canonical Enrollment."
                    )
                if cap_to_outstanding:
                    # For a zero-cash waiver, require verifiable *accrued*
                    # tuition owed at this date. Lock acquisition above prevents
                    # a concurrent waiver command from observing the same old
                    # balance. Do not turn an unconfigured Enrollment into
                    # unearned prepaid tuition.
                    try:
                        sessions = self._repository_provider.sessions(session).get_by_class(enrollment.class_id)
                        accrual = TuitionAccrualService.calculate_from_records(
                            enrollment, sessions, effective_date,
                        )
                    except TuitionAccrualUnresolvedError as exc:
                        raise TuitionAdjustmentValidationError(
                            "Tuition contract is not configured; a credit-only waiver cannot be applied."
                        ) from exc
                    settled = _money(
                        self._repository_provider.incomes(session).sum_active_tuition_for_enrollment(
                            enrollment_id, as_of_date=effective_date
                        )
                    )
                    owed = max(_money(accrual.net_accrued) - settled, Decimal("0.00"))
                    if value > owed:
                        raise TuitionAdjustmentValidationError(
                            "Non-cash waiver exceeds accrued tuition still owed for this Enrollment."
                        )
                if origin_adjustment_id is not None:
                    origin_adjustment = adjustments.get_by_id(origin_adjustment_id)
                    if origin_adjustment is None or origin_adjustment.enrollment_id != enrollment_id:
                        raise TuitionAdjustmentValidationError("Origin adjustment must belong to the same Enrollment.")
                _, accounting_period_start = self._ensure_date_mutable(session, effective_date)
                actor = get_current_user()
                adjustment = TuitionAdjustment(enrollment_id=enrollment.id, origin_adjustment_id=origin_adjustment_id,
                                               linked_income_id=None, kind=TuitionAdjustment.KIND_CREDIT, amount=value,
                                               adjustment_date=effective_date, wallet=None, reason=resolved_reason,
                                               idempotency_key=key, created_by=getattr(actor, "username", None))
                adjustments.add(adjustment)
                adjustments.flush()
                self._audit_service.record_in_session(
                    session, action="TUITION_CREDIT_ADJUSTMENT", module="tuition", target_type="tuition_adjustment",
                    target_id=adjustment.id, target_name=f"Tuition Credit Adjustment #{adjustment.id}", actor=actor,
                    details={"enrollment_id": enrollment.id, "origin_adjustment_id": origin_adjustment_id,
                             "amount": str(value), "adjustment_date": effective_date.isoformat(),
                             "accounting_period_start": accounting_period_start.isoformat(), "idempotency_key": key,
                             "reason": resolved_reason, "wallet_movement": False}, entity_type="TuitionAdjustment",
                    entity_id=adjustment.id, summary=f"Tuition credit adjustment for Enrollment#{enrollment.id}")
                record_for_active_write(
                    session, module="tuition", action="CREDIT_ADJUSTMENT",
                    entity_type="TuitionAdjustment", entity_id=adjustment.id,
                    summary_args={"tuition_adjustment_id": adjustment.id, "enrollment_id": enrollment.id},
                )
                session.commit()
                mirror_after_successful_commit(session)
                adjustments.refresh(adjustment)
        except Exception as exc:
            return self._recover_integrity_conflict(exc, key, command)
        self._publish(adjustment)
        return adjustment
