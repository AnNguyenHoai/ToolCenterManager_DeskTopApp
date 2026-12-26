# -*- coding: utf-8 -*-
"""Atomic class-transfer lifecycle for Enrollment tuition contracts."""
from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Collection, Optional

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.session import SessionStatus
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.audit_service import AuditService
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.enrollment_service import EnrollmentService
from centermanager.services.session_scope import (
    cancelled_numbers,
    count_sessions,
    last_session,
    next_session,
)
from centermanager.services.tuition_accrual_service import TuitionAccrualService, TuitionAccrualUnresolvedError
from centermanager.services.tuition_refund_rule import transferred_money


class EnrollmentTransferError(Exception):
    pass


class EnrollmentTransferValidationError(EnrollmentTransferError):
    pass


class _TransferPersistenceConflict(Exception):
    """Internal signal used to leave the owned session before replay recovery."""


_MONEY_QUANTUM = Decimal("0.0001")
# How enrollments made before D-022 recorded an individually agreed fee; they have no column for it.
_FEE_OVERRIDE_ACTION = "TUITION_ENROLLMENT_FEE_OVERRIDE"
_KEPT_FROM = "giữ từ ghi danh #"
_KEPT_FROM_NOTE = re.compile(rf"\s*\(?{_KEPT_FROM}\d+\)?$")
_DISCOUNT_REASON_LENGTH = Enrollment.__table__.c.discount_reason.type.length


def _money(value) -> Decimal:
    return Decimal(str(value or 0)).quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)


class EnrollmentTransferService:
    """Creates a new target contract and preserves the source as immutable history."""

    def __init__(self, session_factory, repository_provider: Optional[RepositoryProvider] = None,
                 audit_service: Optional[AuditService] = None) -> None:
        self._session_factory = session_factory
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()
        self._audit_service = audit_service or AuditService(
            session_factory, repository_provider=self._repository_provider
        )

    @classmethod
    def from_enrollment_service(cls, enrollment_service):
        return cls(
            enrollment_service._session_factory,
            repository_provider=enrollment_service._repository_provider,
            audit_service=enrollment_service._audit_service,
        )

    @classmethod
    def from_class_service(cls, class_service):
        """Compose transfer behavior for Class UI without exposing repositories there."""
        return cls(
            class_service._session_factory,
            repository_provider=class_service._repository_provider,
        )

    @staticmethod
    def _require_reason(reason: str) -> str:
        resolved = (reason or "").strip()
        if not resolved:
            raise EnrollmentTransferValidationError("Transfer reason is required.")
        return resolved

    @staticmethod
    def _idempotency_key(source_enrollment_id: int, value: Optional[str]) -> str:
        key = (value or f"source-enrollment:{source_enrollment_id}").strip()
        if not key:
            raise EnrollmentTransferValidationError("Transfer idempotency key is required.")
        if len(key) > 120:
            raise EnrollmentTransferValidationError("Transfer idempotency key is too long.")
        return key

    @staticmethod
    def _target_start_session(class_obj, sessions) -> int:
        if not class_obj.has_course_contract:
            raise EnrollmentTransferValidationError("Target class tuition contract is incomplete.")
        completed = [
            int(item.session_number)
            for item in sessions
            if item.status == SessionStatus.COMPLETED.value
        ]
        cancelled = cancelled_numbers(sessions)
        start = next_session(max(completed) + 1 if completed else 1, cancelled)
        if start > last_session(1, int(class_obj.planned_sessions), cancelled):
            raise EnrollmentTransferValidationError("Target class has completed all planned sessions.")
        return start

    @staticmethod
    def _target_contract(
        class_obj, start_session: int, cancelled: Collection[int] = frozenset()
    ) -> dict:
        planned_total = int(class_obj.planned_sessions)
        class_last = last_session(1, planned_total, cancelled)
        remaining = count_sessions(int(start_session), class_last, cancelled)
        fee = _money(class_obj.course_fee)
        agreed = _money(fee * Decimal(remaining) / Decimal(planned_total))
        unit_fee = _money(agreed / Decimal(remaining))
        return {
            "agreed_course_fee": agreed,
            "planned_sessions": remaining,
            "unit_fee": unit_fee,
            "enrolled_from_session": int(start_session),
            "enrolled_until_session": class_last,
        }

    @staticmethod
    def _kept_discount(source: Enrollment, agreed_course_fee: Decimal) -> dict:
        """The source discount as the same share of the target fee (D-021).

        Every kind of discount is reduced to its share of the source fee, so the
        older rows that hold only ``discount_amount`` are kept too.
        """
        source_fee = _money(source.agreed_course_fee)
        source_discount = _money(source.discount_amount)
        kept = Decimal("0.0000")
        if source_fee > 0 and source_discount > 0:
            kept = min(_money(agreed_course_fee * source_discount / source_fee), agreed_course_fee)
        if kept == 0:
            return {"discount_amount": kept}
        return {
            "discount_amount": kept,
            "discount_type": source.discount_type,
            # The value of a FIXED discount is its amount; a percentage stays as it was.
            "discount_value": kept if source.discount_type == "FIXED" else source.discount_value,
            "discount_source": source.discount_source,
            "discount_reason": EnrollmentTransferService._kept_reason(source),
            "discount_policy_version": source.discount_policy_version,
        }

    @staticmethod
    def _kept_reason(source: Enrollment) -> str:
        """The original reason and where it comes from, within the column length."""
        note = f"{_KEPT_FROM}{source.id}"
        # After several transfers only the latest source is named; the transfer rows hold the rest.
        original = _KEPT_FROM_NOTE.sub("", source.discount_reason or "").strip()
        if not original:
            return note
        note = f" ({note})"
        return original[:_DISCOUNT_REASON_LENGTH - len(note)] + note

    @staticmethod
    def _same_command(
        existing: EnrollmentTransfer,
        *,
        source_enrollment_id: int,
        target_class_id: int,
        transferred_credit: Optional[Decimal],
        reason: str,
        idempotency_key: str,
    ) -> bool:
        """``transferred_credit`` None stands for the whole available credit."""
        if transferred_credit is None:
            transferred_credit = max(-_money(existing.source_balance_before), Decimal("0.0000"))
        target = getattr(existing, "target_enrollment", None)
        return (
            int(existing.source_enrollment_id) == int(source_enrollment_id)
            and target is not None
            and int(target.class_id) == int(target_class_id)
            and _money(existing.transferred_credit) == transferred_credit
            and existing.reason == reason
            and existing.idempotency_key == idempotency_key
        )

    def _existing_or_conflict(
        self,
        transfer_repo,
        *,
        source_enrollment_id: int,
        target_class_id: int,
        transferred_credit: Optional[Decimal],
        reason: str,
        idempotency_key: str,
    ) -> Optional[EnrollmentTransfer]:
        command = {
            "source_enrollment_id": source_enrollment_id,
            "target_class_id": target_class_id,
            "transferred_credit": transferred_credit,
            "reason": reason,
            "idempotency_key": idempotency_key,
        }
        keyed = transfer_repo.get_by_idempotency_key(idempotency_key)
        if keyed is not None:
            if self._same_command(keyed, **command):
                return keyed
            raise EnrollmentTransferValidationError(
                "Transfer idempotency key is already used by a different command."
            )
        existing = transfer_repo.get_for_source(source_enrollment_id)
        if existing is not None:
            if self._same_command(existing, **command):
                return existing
            raise EnrollmentTransferValidationError(
                "Source Enrollment has already completed a different transfer."
            )
        return None

    def _recover_conflict(
        self,
        *,
        source_enrollment_id: int,
        target_class_id: int,
        transferred_credit: Optional[Decimal],
        reason: str,
        idempotency_key: str,
    ) -> EnrollmentTransfer:
        with self._session_factory() as replay_session:
            transfer_repo = self._repository_provider.enrollment_transfers(replay_session)
            existing = self._existing_or_conflict(
                transfer_repo,
                source_enrollment_id=source_enrollment_id,
                target_class_id=target_class_id,
                transferred_credit=transferred_credit,
                reason=reason,
                idempotency_key=idempotency_key,
            )
            if existing is not None:
                return existing
            enrollments = self._repository_provider.enrollments(replay_session)
            source = enrollments.get_by_id(source_enrollment_id)
            if source is not None and enrollments.exists(
                source.student_id, target_class_id, active_only=True
            ):
                raise EnrollmentTransferValidationError(
                    "Student already has an active Enrollment in target class."
                )
        raise EnrollmentTransferValidationError(
            "Concurrent Enrollment transfer conflict; retry with the same idempotency key."
        )

    def _source_balance(self, session, enrollment: Enrollment) -> Decimal:
        if enrollment.class_id is None or not enrollment.has_tuition_contract:
            raise EnrollmentTransferValidationError("Source Enrollment tuition contract is unresolved.")
        sessions = self._repository_provider.sessions(session).get_by_class(enrollment.class_id)
        try:
            accrual = TuitionAccrualService.calculate_from_records(
                enrollment, sessions, get_clock().today()
            )
        except TuitionAccrualUnresolvedError as exc:
            raise EnrollmentTransferValidationError("Source Enrollment tuition contract is unresolved.") from exc
        settled = self._repository_provider.incomes(session).sum_active_tuition_for_enrollment(
            int(enrollment.id), as_of_date=get_clock().today()
        )
        return _money(Decimal(accrual.net_accrued) - Decimal(settled))

    def preview(self, source_enrollment_id: int, target_class_id: int) -> dict:
        with self._session_factory() as session:
            source = self._repository_provider.enrollments(session).get_by_id(source_enrollment_id)
            if source is None:
                raise EnrollmentTransferValidationError("Source Enrollment not found.")
            target = self._repository_provider.classes(session).get_by_id(target_class_id)
            if target is None or target.deleted_at is not None:
                raise EnrollmentTransferValidationError("Target class not found or archived.")
            sessions = self._repository_provider.sessions(session).get_by_class(target_class_id)
            start = self._target_start_session(target, sessions)
            contract = self._target_contract(target, start, cancelled_numbers(sessions))
            discount = self._kept_discount(source, contract["agreed_course_fee"])
            balance = self._source_balance(session, source)
            return {
                "source_balance": balance,
                "available_prepaid_credit": max(-balance, Decimal("0.0000")),
                "target_class_id": target_class_id,
                **contract,
                **discount,
                "net_course_fee": contract["agreed_course_fee"] - discount["discount_amount"],
                "source_fee_overridden": self._repository_provider.audit_logs(session).has_entry(
                    _FEE_OVERRIDE_ACTION, "enrollment", source_enrollment_id
                ),
            }

    def transfer(self, source_enrollment_id: int, target_class_id: int, *,
                 transferred_credit=0, transfer_all_credit: bool = False,
                 reason: str, actor=None,
                 idempotency_key: Optional[str] = None) -> EnrollmentTransfer:
        """Move the student to the target class with ``transferred_credit``.

        ``transfer_all_credit`` moves whatever prepaid credit exists instead; the
        amount is computed under the command lock, so the caller need not know it.
        """
        resolved_reason = self._require_reason(reason)
        resolved_key = self._idempotency_key(source_enrollment_id, idempotency_key)
        resolved_actor = actor if actor is not None else get_current_user()
        if resolved_actor is not None:
            AuthorizationService.require(resolved_actor, Capability.ENROLLMENT_MANAGE)
        credit: Optional[Decimal] = _money(transferred_credit)
        if credit < 0:
            raise EnrollmentTransferValidationError("Transferred credit cannot be negative.")
        if transfer_all_credit:
            if credit != 0:
                raise EnrollmentTransferValidationError(
                    "Choose either an amount or the whole available credit, not both."
                )
            credit = None

        try:
            with self._session_factory() as session:
                self._repository_provider.finance_periods(session).lock_ledger(
                    [get_clock().today()]
                )
                enrollments = self._repository_provider.enrollments(session)
                transfer_repo = self._repository_provider.enrollment_transfers(session)
                enrollments.lock_scope_of(source_enrollment_id, other_class_id=target_class_id)
                source, target_class = transfer_repo.acquire_command_lock(
                    source_enrollment_id, target_class_id
                )

                existing = self._existing_or_conflict(
                    transfer_repo,
                    source_enrollment_id=source_enrollment_id,
                    target_class_id=target_class_id,
                    transferred_credit=credit,
                    reason=resolved_reason,
                    idempotency_key=resolved_key,
                )
                if existing is not None:
                    return existing

                if source is None:
                    raise EnrollmentTransferValidationError("Source Enrollment not found.")
                if source.status != "ACTIVE":
                    raise EnrollmentTransferValidationError("Only an ACTIVE Enrollment can be transferred.")
                if source.student is not None and source.student.status == "ARCHIVED":
                    raise EnrollmentTransferValidationError(
                        "Học sinh đang được lưu trữ. Hãy kích hoạt lại học sinh trước khi chuyển lớp."
                    )
                if source.class_id == target_class_id:
                    raise EnrollmentTransferValidationError("Target class must differ from source class.")
                freeze_repo = self._repository_provider.enrollment_freezes(session)
                if freeze_repo.get_open(source_enrollment_id) is not None:
                    raise EnrollmentTransferValidationError("Resume the open tuition freeze before transferring.")
                if enrollments.exists(source.student_id, target_class_id, active_only=True):
                    raise EnrollmentTransferValidationError("Student already has an active Enrollment in target class.")

                if target_class is None or target_class.deleted_at is not None:
                    raise EnrollmentTransferValidationError("Target class not found or archived.")
                if target_class.capacity is not None and len(
                    enrollments.get_active_by_class(target_class_id)
                ) >= target_class.capacity:
                    raise EnrollmentTransferValidationError(
                        f"Target class capacity ({target_class.capacity}) reached."
                    )

                source_sessions = self._repository_provider.sessions(session).get_by_class(
                    source.class_id
                )
                source_withdrawn_from_session = (
                    EnrollmentService._resolve_withdrawn_from_session(
                        source,
                        source_sessions,
                    )
                )

                target_sessions = self._repository_provider.sessions(session).get_by_class(target_class_id)
                target_start = self._target_start_session(target_class, target_sessions)
                target_contract = self._target_contract(
                    target_class, target_start, cancelled_numbers(target_sessions)
                )
                kept_discount = self._kept_discount(source, target_contract["agreed_course_fee"])
                source_balance = self._source_balance(session, source)
                available_credit = max(-source_balance, Decimal("0.0000"))
                moved_credit = available_credit if credit is None else credit
                if moved_credit > available_credit:
                    raise EnrollmentTransferValidationError(
                        f"Transferred credit {moved_credit} exceeds available prepaid credit {available_credit}."
                    )

                today = get_clock().today()
                # The target receives money and credit in the proportion of the source (D-028).
                settled = self._repository_provider.incomes(session).get_settled_tuition(
                    int(source.id), as_of_date=today
                )
                moved_cash = transferred_money(moved_credit, settled.cash, settled.total)
                target = Enrollment(
                    student_id=source.student_id,
                    class_id=target_class_id,
                    class_name=target_class.name,
                    course_name=target_class.course,
                    start_date=today,
                    status="ACTIVE",
                    **target_contract,
                    **kept_discount,
                )
                enrollments.add(target)
                if not transfer_repo.flush_guarded():
                    raise _TransferPersistenceConflict()

                source.status = "WITHDRAWN"
                source.end_date = today
                source.withdrawn_from_session = source_withdrawn_from_session
                transfer = EnrollmentTransfer(
                    source_enrollment_id=int(source.id),
                    target_enrollment_id=int(target.id),
                    idempotency_key=resolved_key,
                    transferred_credit=moved_credit,
                    transferred_cash=moved_cash,
                    source_balance_before=source_balance,
                    reason=resolved_reason,
                    transferred_at=get_clock().now(),
                    created_by=getattr(resolved_actor, "username", None),
                )
                transfer_repo.add(transfer)
                if not transfer_repo.flush_guarded():
                    raise _TransferPersistenceConflict()
                self._audit_service.record_in_session(
                    session,
                    action="TUITION_ENROLLMENT_TRANSFER",
                    module="tuition",
                    target_type="enrollment_transfer",
                    target_id=transfer.id,
                    target_name=f"{source.class_name} -> {target_class.name}",
                    actor=resolved_actor,
                    details={
                        "student_id": source.student_id,
                        "source_enrollment_id": source.id,
                        "target_enrollment_id": target.id,
                        "source_class_id": source.class_id,
                        "target_class_id": target_class_id,
                        "source_balance_before": str(source_balance),
                        "source_withdrawn_from_session": source_withdrawn_from_session,
                        "transferred_credit": str(moved_credit),
                        "transferred_cash": None if moved_cash is None else str(moved_cash),
                        "target_unit_fee": str(target.unit_fee),
                        "source_discount_amount": str(_money(source.discount_amount)),
                        "kept_discount_amount": str(kept_discount["discount_amount"]),
                        "idempotency_key": resolved_key,
                        "reason": resolved_reason,
                    },
                    summary=f"Enrollment transfer from {source.class_name} to {target_class.name}",
                )
                record_for_active_write(
                    session, module="enrollment", action="TRANSFER",
                    entity_type="EnrollmentTransfer", entity_id=transfer.id, entity_object=transfer,
                    summary_args={"transfer_id": transfer.id, "source_enrollment_id": source.id},
                )
                session.commit()
                mirror_after_successful_commit(session)
                transfer_repo.refresh(transfer)
                return transfer
        except _TransferPersistenceConflict:
            return self._recover_conflict(
                source_enrollment_id=source_enrollment_id,
                target_class_id=target_class_id,
                transferred_credit=credit,
                reason=resolved_reason,
                idempotency_key=resolved_key,
            )
