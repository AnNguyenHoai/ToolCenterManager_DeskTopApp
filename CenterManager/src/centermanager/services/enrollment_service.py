# -*- coding: utf-8 -*-
"""Canonical Enrollment lifecycle service."""
from __future__ import annotations

from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from enum import Enum
from typing import Callable, Collection, List, NamedTuple, Optional

from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.session import SessionStatus, session_effective_date
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.events.student_events import StudentEnrollmentChanged
from centermanager.services.audit_service import AuditService
from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.contract_balance import contract_balance
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.session_scope import (
    cancelled_numbers,
    count_sessions,
    last_session,
    next_session,
)
from centermanager.services.tuition_discount_policy import (
    TuitionDiscountPolicy,
    TuitionDiscountPolicyError,
)


class EnrollmentStatus(str, Enum):
    ACTIVE = "ACTIVE"
    COMPLETED = "COMPLETED"
    WITHDRAWN = "WITHDRAWN"


class EnrollmentError(Exception): pass
class EnrollmentNotFoundError(EnrollmentError): pass
class EnrollmentAlreadyActiveError(EnrollmentError): pass
class InvalidEnrollmentTransitionError(EnrollmentError): pass
class EnrollmentCapacityError(EnrollmentError): pass
class EnrollmentValidationError(EnrollmentError): pass
class EnrollmentRangeOverlapError(EnrollmentValidationError): pass


_MONEY_QUANTUM = Decimal("0.0001")
# A contract with this many sessions left, or fewer, is announced as ending.
CONTRACT_ENDING_SESSIONS = 4


def _money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY_QUANTUM, rounding=ROUND_HALF_UP)


class _RestorePlan(NamedTuple):
    first_session: int
    last_session: int
    waived: tuple[int, ...]


class EnrollmentService:
    """Owns Enrollment lifecycle while preserving historical rows.

    Tuition terms are snapshotted when a new enrollment is created. Historical
    rows created before the tuition-contract migration deliberately remain
    unresolved rather than inheriting today's Class contract retroactively.
    """

    def __init__(
        self,
        session_factory: Callable,
        event_bus: Optional[EventDispatcherProtocol] = None,
        repository_provider: Optional[RepositoryProvider] = None,
        audit_service: Optional[AuditService] = None,
    ):
        self._session_factory = session_factory
        self._event_bus = event_bus
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()
        self._audit_service = audit_service or AuditService(
            session_factory,
            repository_provider=self._repository_provider,
        )

    def _publish_change(
        self, enrollment: Enrollment, action: str, previous_status: Optional[str]
    ) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(StudentEnrollmentChanged(
            student_id=enrollment.student_id,
            enrollment_id=enrollment.id,
            class_id=enrollment.class_id,
            action=action,
            previous_status=previous_status,
            current_status=enrollment.status,
        ))

    @staticmethod
    def _resolve_discount_snapshot(
        agreed_course_fee: Decimal,
        *,
        discount_amount: Decimal | int = 0,
        discount_type: Optional[str] = None,
        discount_value: Optional[Decimal | int] = None,
        discount_source: Optional[str] = None,
        discount_reason: Optional[str] = None,
    ) -> dict:
        """Resolve rule metadata into the canonical immutable discount amount.

        ``discount_amount`` remains as a compatibility input for existing
        callers. New fixed/percentage rules use discount_type/value and persist
        their provenance alongside the canonical amount.
        """
        has_rule = discount_type is not None or discount_value not in (None, "")
        try:
            legacy_amount = _money(Decimal(str(discount_amount or 0)))
        except Exception as exc:
            raise EnrollmentValidationError("Discount amount must be a valid number.") from exc
        if legacy_amount < 0:
            raise EnrollmentValidationError("Discount amount cannot be negative.")
        if has_rule and legacy_amount != 0:
            raise EnrollmentValidationError(
                "Use either discount_amount or discount_type/discount_value, not both."
            )
        if has_rule:
            try:
                snapshot = TuitionDiscountPolicy.resolve(
                    agreed_course_fee,
                    discount_type=discount_type,
                    discount_value=discount_value,
                    source=discount_source,
                    reason=discount_reason,
                )
            except TuitionDiscountPolicyError as exc:
                raise EnrollmentValidationError(str(exc)) from exc
            return {
                "discount_amount": snapshot.discount_amount,
                "discount_type": snapshot.discount_type,
                "discount_value": snapshot.discount_value,
                "discount_source": snapshot.discount_source,
                "discount_reason": snapshot.discount_reason,
                "discount_policy_version": snapshot.discount_policy_version,
            }
        if legacy_amount > agreed_course_fee:
            raise EnrollmentValidationError("Discount amount cannot exceed the agreed course fee.")
        return {
            "discount_amount": legacy_amount,
            "discount_type": "FIXED" if legacy_amount > 0 else None,
            "discount_value": legacy_amount if legacy_amount > 0 else None,
            "discount_source": (discount_source or "").strip().upper() or None,
            "discount_reason": (discount_reason or "").strip() or None,
            "discount_policy_version": "legacy_fixed_v1" if legacy_amount > 0 else None,
        }

    @staticmethod
    def _snapshot_tuition_contract(
        class_obj,
        *,
        enrolled_from_session: int,
        enrolled_until_session: Optional[int],
        cancelled: Collection[int] = frozenset(),
        discount_amount: Decimal | int = 0,
        discount_type: Optional[str] = None,
        discount_value: Optional[Decimal | int] = None,
        discount_source: Optional[str] = None,
        discount_reason: Optional[str] = None,
    ) -> dict:
        """Price the sessions from the first to the last one that are not ``cancelled``."""
        if not class_obj.has_course_contract:
            raise EnrollmentValidationError(
                "Class course contract is incomplete; complete tuition terms before enrolling students."
            )
        class_planned_sessions = int(class_obj.planned_sessions)
        class_last = last_session(1, class_planned_sessions, cancelled)
        effective_until = class_last if enrolled_until_session is None else enrolled_until_session
        if enrolled_from_session < 1 or enrolled_from_session > class_last:
            raise EnrollmentValidationError(
                f"Enrollment start session must be between 1 and {class_last}."
            )
        if effective_until < enrolled_from_session or effective_until > class_last:
            raise EnrollmentValidationError(
                f"Enrollment end session must be between {enrolled_from_session} and {class_last}."
            )
        contracted_sessions = count_sessions(enrolled_from_session, effective_until, cancelled)
        if contracted_sessions < 1:
            raise EnrollmentValidationError("Every session of the chosen range is cancelled.")
        effective_until = last_session(enrolled_from_session, contracted_sessions, cancelled)
        class_fee = Decimal(class_obj.course_fee)
        agreed_course_fee = _money(class_fee * Decimal(contracted_sessions) / Decimal(class_planned_sessions))
        unit_fee = _money(agreed_course_fee / Decimal(contracted_sessions))
        discount_snapshot = EnrollmentService._resolve_discount_snapshot(
            agreed_course_fee,
            discount_amount=discount_amount,
            discount_type=discount_type,
            discount_value=discount_value,
            discount_source=discount_source,
            discount_reason=discount_reason,
        )
        return {
            "agreed_course_fee": agreed_course_fee,
            "planned_sessions": contracted_sessions,
            "unit_fee": unit_fee,
            "enrolled_from_session": enrolled_from_session,
            "enrolled_until_session": effective_until,
            **discount_snapshot,
        }

    @classmethod
    def _resolved_start_session(cls, class_obj, sessions, history=()) -> tuple[int, str]:
        """The first session of a new contract when nobody names one.

        ``history`` are the earlier contracts of the student in this class. Sessions
        taught after a completed contract ran out, while the student was still in the
        class, belong to the new one (BUG-042).
        """
        if not class_obj.has_course_contract:
            raise EnrollmentValidationError(
                "Class course contract is incomplete; complete tuition terms before enrolling students."
            )
        cancelled = cancelled_numbers(sessions)
        completed_numbers = [int(item.session_number) for item in sessions if item.status == SessionStatus.COMPLETED.value]
        if not completed_numbers:
            return next_session(1, cancelled), "NO_COMPLETED_SESSIONS"
        first = next_session(max(completed_numbers) + 1, cancelled)
        resolution = "AFTER_LAST_COMPLETED_SESSION"
        uncovered = cls._first_session_after_contract(history, sessions, cancelled)
        if uncovered is not None and uncovered < first:
            first, resolution = uncovered, "AFTER_PREVIOUS_CONTRACT"
        if first > last_session(1, int(class_obj.planned_sessions), cancelled):
            raise EnrollmentValidationError(
                "The class has already completed all planned sessions; a new enrollment cannot be created."
            )
        return first, resolution

    @classmethod
    def _first_session_after_contract(cls, history, sessions, cancelled) -> Optional[int]:
        """The session after the latest contract, if lessons went on before it was completed."""
        ended = [
            (effective[1], item) for item in history
            if (effective := cls._effective_historical_range(item, sessions)) is not None
        ]
        if not ended:
            return None
        last, contract = max(ended, key=lambda entry: entry[0])
        if contract.status != EnrollmentStatus.COMPLETED.value or contract.end_date is None:
            return None
        number = next_session(last + 1, cancelled)
        taught = any(
            int(item.session_number) >= number
            and item.status == SessionStatus.COMPLETED.value
            and session_effective_date(item) <= contract.end_date
            for item in sessions
        )
        return number if taught else None

    def preview_enrollment_pricing(
        self,
        class_id: int,
        *,
        enrolled_from_session: Optional[int] = None,
        enrolled_until_session: Optional[int] = None,
        discount_amount: Decimal | int = 0,
        discount_type: Optional[str] = None,
        discount_value: Optional[Decimal | int] = None,
        discount_source: Optional[str] = None,
        discount_reason: Optional[str] = None,
        student_ids: Collection[int] = (),
    ) -> dict:
        """Price a contract; without a start session, suggest one for ``student_ids``.

        Students with different starts get the one of a new student, and ``mixed_starts``.
        """
        with self._session_factory() as session:
            class_obj = self._repository_provider.classes(session).get_by_id(class_id)
            if class_obj is None or class_obj.deleted_at is not None:
                raise EnrollmentError("Class not found or archived.")
            resolution = "EXPLICIT"
            effective_from = enrolled_from_session
            sessions = self._repository_provider.sessions(session).get_by_class(class_id)
            mixed_starts = False
            if effective_from is None:
                enrollments = self._repository_provider.enrollments(session) if student_ids else None
                starts = {
                    self._resolved_start_session(
                        class_obj, sessions,
                        enrollments.get_by_student_and_class(int(student_id), class_id),
                    )
                    for student_id in student_ids
                }
                mixed_starts = len(starts) > 1
                effective_from, resolution = (
                    starts.pop() if len(starts) == 1
                    else self._resolved_start_session(class_obj, sessions)
                )
            return {
                **self._priced(
                    class_obj, sessions, int(effective_from), enrolled_until_session,
                    discount_amount=discount_amount, discount_type=discount_type,
                    discount_value=discount_value, discount_source=discount_source,
                    discount_reason=discount_reason,
                ),
                "resolution": resolution,
                "mixed_starts": mixed_starts,
            }

    @classmethod
    def _priced(cls, class_obj, sessions, first: int, last: Optional[int], **discount) -> dict:
        """The terms of a contract as the screens show them before it is saved."""
        cancelled = cancelled_numbers(sessions)
        snapshot = cls._snapshot_tuition_contract(
            class_obj, enrolled_from_session=first, enrolled_until_session=last,
            cancelled=cancelled, **discount,
        )
        return {
            **snapshot,
            "suggested_agreed_course_fee": snapshot["agreed_course_fee"],
            "net_course_fee": _money(snapshot["agreed_course_fee"] - snapshot["discount_amount"]),
            "class_planned_sessions": int(class_obj.planned_sessions),
            "class_last_session": last_session(1, int(class_obj.planned_sessions), cancelled),
            "class_course_fee": _money(Decimal(class_obj.course_fee)),
            # Already taught, so they are charged as soon as the contract exists.
            "taught_sessions": sorted(
                int(item.session_number) for item in sessions
                if item.status == SessionStatus.COMPLETED.value
                and snapshot["enrolled_from_session"] <= int(item.session_number)
                <= snapshot["enrolled_until_session"]
            ),
        }

    @classmethod
    def _effective_historical_range(cls, enrollment: Enrollment, sessions) -> Optional[tuple[int, int]]:
        """Return the session range actually occupied by a historical contract."""
        start = getattr(enrollment, "enrolled_from_session", None)
        end = getattr(enrollment, "enrolled_until_session", None)
        if start is None or end is None:
            return None
        start = int(start)
        end = int(end)
        withdrawn_from = getattr(enrollment, "withdrawn_from_session", None)
        if withdrawn_from is not None:
            effective_end = min(end, int(withdrawn_from) - 1)
            return (start, effective_end) if effective_end >= start else None
        if getattr(enrollment, "status", None) == EnrollmentStatus.ACTIVE.value:
            return start, end
        ended_on = getattr(enrollment, "end_date", None)
        if ended_on is None:
            return start, end
        occupied = []
        for item in sessions:
            number = getattr(item, "session_number", None)
            effective_date = session_effective_date(item)
            if number is None or effective_date is None:
                continue
            number = int(number)
            if start <= number <= end and effective_date <= ended_on:
                occupied.append(number)
        if not occupied:
            return None
        return start, max(occupied)

    @classmethod
    def _ensure_no_overlapping_contract(
        cls,
        enrollments,
        sessions,
        *,
        new_start: int,
        new_end: int,
        exclude_enrollment_id: Optional[int] = None,
    ) -> None:
        for existing in enrollments:
            if exclude_enrollment_id is not None and existing.id == exclude_enrollment_id:
                continue
            effective = cls._effective_historical_range(existing, sessions)
            if effective is None:
                continue
            old_start, old_end = effective
            if cls._ranges_overlap(new_start, new_end, old_start, old_end):
                raise EnrollmentRangeOverlapError(
                    f"Enrollment session range {new_start}-{new_end} overlaps "
                    f"Enrollment #{existing.id} range {old_start}-{old_end}. "
                    "Restore the existing enrollment or choose a non-overlapping session range."
                )

    @staticmethod
    def _require_not_archived(student) -> None:
        if getattr(student, "status", None) == "ARCHIVED":
            raise EnrollmentValidationError(
                "Học sinh đang được lưu trữ. Hãy kích hoạt lại học sinh trước khi ghi danh."
            )

    @staticmethod
    def _latest_withdrawn(rows) -> Optional[Enrollment]:
        """The earlier withdrawal that a restore would undo.

        ``rows`` are the enrollments of one student in one class, the latest first
        and without the duplicates that were merged into another one.
        """
        return next(
            (item for item in rows if item.status == EnrollmentStatus.WITHDRAWN.value), None
        )

    @staticmethod
    def _require_may_enroll_again(actor) -> None:
        """A new contract in place of a restore changes tuition just as much (D-024)."""
        if actor is not None and not AuthorizationService.allows(
            actor, Capability.ENROLLMENT_MANAGE
        ):
            raise PermissionDeniedError(
                "Học sinh từng học rồi nghỉ lớp này. Hãy nhờ quản lý khôi phục ghi danh cũ "
                "hoặc tạo ghi danh mới."
            )

    def get_latest_restorable(self, student_id: int, class_id: int) -> Optional[Enrollment]:
        """Return the latest withdrawn contract that may be restored by the UI."""
        with self._session_factory() as session:
            rows = self._repository_provider.enrollments(session).get_by_student_and_class(
                student_id, class_id
            )
            return self._latest_withdrawn(rows)

    def enroll(
        self,
        student_id: int,
        class_id: int,
        start_date: Optional[date] = None,
        *,
        enrolled_from_session: Optional[int] = None,
        enrolled_until_session: Optional[int] = None,
        discount_amount: Decimal | int = 0,
        discount_type: Optional[str] = None,
        discount_value: Optional[Decimal | int] = None,
        discount_source: Optional[str] = None,
        discount_reason: Optional[str] = None,
        agreed_course_fee_override: Optional[Decimal | int] = None,
        override_reason: Optional[str] = None,
        actor=None,
    ) -> Enrollment:
        """Enroll at the list price of the class, less an approved discount.

        A student who withdrew from this class before needs ``enrollment.manage``,
        as the restore does (D-024).

        ``agreed_course_fee_override`` is refused for everyone (D-022). It and its
        ``override_reason`` stay so that older clients get a clear answer.
        """
        if agreed_course_fee_override is not None:
            raise EnrollmentValidationError(
                "Không còn học phí thỏa thuận riêng. Học phí theo giá niêm yết của lớp; "
                "muốn thu ít hơn, hãy dùng giảm giá."
            )
        resolved_actor = actor if actor is not None else get_current_user()
        with self._session_factory() as session:
            repo = self._repository_provider.enrollments(session)
            lock_scope = getattr(repo, "lock_scope", None)
            if callable(lock_scope):
                lock_scope(student_id=student_id, class_ids=[class_id])
            enrollment = self._open_contract(
                session, repo, student_id, class_id, start_date,
                enrolled_from_session=enrolled_from_session,
                enrolled_until_session=enrolled_until_session,
                discount_amount=discount_amount,
                discount_type=discount_type,
                discount_value=discount_value,
                discount_source=discount_source,
                discount_reason=discount_reason,
                actor=resolved_actor,
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(enrollment)
            self._publish_change(enrollment, "ENROLLED", None)
            return enrollment

    def _open_contract(
        self, session, repo, student_id: int, class_id: int, start_date: Optional[date], *,
        enrolled_from_session: Optional[int], enrolled_until_session: Optional[int],
        discount_amount, discount_type, discount_value, discount_source, discount_reason,
        actor, renewal: bool = False,
    ) -> Enrollment:
        """Check and add one contract in the caller's transaction, which holds the locks.

        A ``renewal`` takes the place the student already has in the class.
        """
        class_obj = self._repository_provider.classes(session).get_by_id(class_id)
        if class_obj is None or class_obj.deleted_at is not None:
            raise EnrollmentError("Class not found or archived.")
        student = self._repository_provider.students(session).get_by_id(student_id)
        if student is None or student.deleted_at is not None:
            raise EnrollmentError("Student not found or inactive.")
        self._require_not_archived(student)
        if repo.exists(student_id, class_id, active_only=True):
            raise EnrollmentAlreadyActiveError("Student already has an active enrollment in this class.")
        history_getter = getattr(repo, "get_by_student_and_class", None)
        history = history_getter(student_id, class_id) if callable(history_getter) else []
        if self._latest_withdrawn(history) is not None:
            self._require_may_enroll_again(actor)
        if (
            not renewal
            and class_obj.capacity is not None
            and len(repo.get_active_by_class(class_id)) >= class_obj.capacity
        ):
            raise EnrollmentCapacityError(f"Class capacity ({class_obj.capacity}) reached.")
        session_factory = getattr(self._repository_provider, "sessions", None)
        sessions = (
            session_factory(session).get_by_class(class_id) if callable(session_factory) else []
        )
        effective_from = enrolled_from_session
        if effective_from is None:
            effective_from, _ = self._resolved_start_session(class_obj, sessions, history)
        tuition_snapshot = self._snapshot_tuition_contract(
            class_obj,
            enrolled_from_session=int(effective_from),
            enrolled_until_session=enrolled_until_session,
            cancelled=cancelled_numbers(sessions),
            discount_amount=discount_amount,
            discount_type=discount_type,
            discount_value=discount_value,
            discount_source=discount_source,
            discount_reason=discount_reason,
        )
        if callable(session_factory):
            self._ensure_no_overlapping_contract(
                history,
                sessions,
                new_start=int(tuition_snapshot["enrolled_from_session"]),
                new_end=int(tuition_snapshot["enrolled_until_session"]),
            )
        discount_source_value = tuition_snapshot.get("discount_source")
        discount_reason_value = tuition_snapshot.get("discount_reason")
        has_discount = tuition_snapshot["discount_amount"] > 0
        if has_discount:
            # However the discount was entered, the older discount_amount included.
            AuthorizationService.require(actor, Capability.TUITION_ENROLLMENT_OVERRIDE)
            if discount_type is not None and not discount_source_value:
                raise EnrollmentValidationError("Discount source is required for a discount rule.")
            if not discount_reason_value:
                raise EnrollmentValidationError("A reason is required for a manual discount.")

        enrollment = Enrollment(
            student_id=student_id,
            class_id=class_id,
            class_name=class_obj.name,
            course_name=class_obj.course,
            start_date=start_date or class_obj.start_date or get_clock().today(),
            status=EnrollmentStatus.ACTIVE.value,
            **tuition_snapshot,
        )
        repo.add(enrollment)
        if has_discount:
            flush = getattr(repo, "flush", None)
            if callable(flush):
                flush()
            self._audit_service.record_in_session(
                session,
                action="TUITION_ENROLLMENT_DISCOUNT",
                module="tuition",
                target_type="enrollment",
                target_id=enrollment.id,
                target_name=class_obj.name,
                actor=actor,
                details={
                    "student_id": student_id,
                    "class_id": class_id,
                    "discount_type": tuition_snapshot.get("discount_type"),
                    "discount_value": str(tuition_snapshot.get("discount_value")),
                    "discount_amount": str(tuition_snapshot["discount_amount"]),
                    "discount_source": tuition_snapshot.get("discount_source"),
                    "discount_reason": tuition_snapshot.get("discount_reason"),
                    "discount_policy_version": tuition_snapshot.get("discount_policy_version"),
                    "gross_agreed_course_fee": str(tuition_snapshot["agreed_course_fee"]),
                },
                summary=f"Tuition discount for enrollment in {class_obj.name}",
            )
        record_for_active_write(
            session, module="enrollment", action="ENROLL",
            entity_type="Enrollment", entity_id=enrollment.id, entity_object=enrollment,
            summary_args={
                "enrollment_id": enrollment.id,
                "student_id": enrollment.student_id,
                "class_id": enrollment.class_id,
            },
        )
        return enrollment

    @staticmethod
    def _sessions_left(enrollment: Enrollment, sessions) -> list[int]:
        """The numbers of the contract that are neither completed nor cancelled."""
        settled = {
            int(item.session_number) for item in sessions
            if item.status in (SessionStatus.COMPLETED.value, SessionStatus.CANCELLED.value)
        }
        first, last = int(enrollment.enrolled_from_session), int(enrollment.enrolled_until_session)
        return [number for number in range(first, last + 1) if number not in settled]

    def _require_renewable(self, class_obj, enrollment: Enrollment, sessions) -> int:
        """Refuse a renewal that is not possible now; the first session it may start with."""
        if class_obj is None or class_obj.deleted_at is not None:
            raise EnrollmentValidationError("Lớp đã lưu trữ hoặc không còn. Không gia hạn được.")
        if enrollment.status != EnrollmentStatus.ACTIVE.value:
            raise InvalidEnrollmentTransitionError(
                "Hợp đồng này đã kết thúc, có thể người khác vừa gia hạn. Hãy tải lại."
            )
        if not enrollment.has_tuition_contract:
            raise EnrollmentValidationError(
                "Ghi danh này không có khoảng buổi của hợp đồng nên không gia hạn được."
            )
        if enrollment.has_open_freeze:
            raise InvalidEnrollmentTransitionError(
                "Hợp đồng đang tạm dừng học phí. Hãy mở lại học phí trước khi gia hạn."
            )
        left = self._sessions_left(enrollment, sessions)
        if left:
            days = {int(item.session_number): session_effective_date(item) for item in sessions}
            names = ", ".join(
                f"{number} ({days[number]:%d/%m/%Y})" if days.get(number) else str(number)
                for number in left
            )
            raise EnrollmentValidationError(
                f"Còn buổi {names} chưa học. Gia hạn sau khi hoàn thành buổi {left[-1]}."
            )
        cancelled = cancelled_numbers(sessions)
        first = next_session(int(enrollment.enrolled_until_session) + 1, cancelled)
        if not class_obj.has_course_contract or first > last_session(
            1, int(class_obj.planned_sessions), cancelled
        ):
            raise EnrollmentValidationError(
                "Lớp không còn buổi nào sau hợp đồng này. Hãy tăng số buổi của lớp trước."
            )
        return first

    def preview_renewals(
        self,
        class_id: int,
        *,
        student_ids: Optional[Collection[int]] = None,
        enrolled_from_session: Optional[int] = None,
        enrolled_until_session: Optional[int] = None,
        discount_type: Optional[str] = None,
        discount_value: Optional[Decimal | int] = None,
        discount_source: Optional[str] = None,
        discount_reason: Optional[str] = None,
    ) -> List[dict]:
        """What ``renew`` would do for each open contract of the class.

        ``problem`` says why one cannot be renewed; ``sessions_left`` counts the
        sessions it still has. ``old_balance`` is None without ``finance.view``.
        """
        sees_money = AuthorizationService.allows(get_current_user(), Capability.FINANCE_VIEW)
        wanted = None if student_ids is None else {int(item) for item in student_ids}
        with self._session_factory() as session:
            class_obj = self._repository_provider.classes(session).get_by_id(class_id)
            sessions = self._repository_provider.sessions(session).get_by_class(class_id)
            contracts = self._repository_provider.enrollments(session).get_by_class_with_student(
                class_id
            )
            left_before = {
                item.student_id for item in contracts
                if item.status == EnrollmentStatus.WITHDRAWN.value
            }
            rows = []
            for enrollment in contracts:
                student = enrollment.student
                if (
                    enrollment.status != EnrollmentStatus.ACTIVE.value
                    or student is None or student.deleted_at is not None
                    or student.status == "ARCHIVED"
                    or wanted is not None and student.id not in wanted
                ):
                    continue
                row = {
                    "enrollment_id": enrollment.id, "student_id": student.id,
                    "student_code": student.student_code or "", "student_name": student.full_name,
                    "old_from_session": enrollment.enrolled_from_session,
                    "old_until_session": enrollment.enrolled_until_session,
                    "sessions_left": None, "old_balance": None, "problem": "", "terms": None,
                }
                rows.append(row)
                if enrollment.has_tuition_contract:
                    row["sessions_left"] = len(self._sessions_left(enrollment, sessions))
                    if sees_money:
                        row["old_balance"] = _money(contract_balance(
                            self._repository_provider, session, enrollment, sessions
                        ))
                try:
                    first = self._require_renewable(class_obj, enrollment, sessions)
                    if student.id in left_before:
                        self._require_may_enroll_again(get_current_user())
                    start = self._renewal_start(enrollment, first, enrolled_from_session)
                    row["terms"] = self._priced(
                        class_obj, sessions, start, enrolled_until_session,
                        discount_type=discount_type, discount_value=discount_value,
                        discount_source=discount_source, discount_reason=discount_reason,
                    )
                except (EnrollmentError, PermissionDeniedError) as exc:
                    row["problem"] = str(exc)
            return sorted(rows, key=lambda row: (row["student_name"].casefold(), row["student_id"]))

    @staticmethod
    def _renewal_start(enrollment: Enrollment, first: int, chosen: Optional[int]) -> int:
        if chosen is None:
            return first
        if int(chosen) <= int(enrollment.enrolled_until_session):
            raise EnrollmentRangeOverlapError(
                f"Hợp đồng cũ tới buổi {enrollment.enrolled_until_session}. "
                f"Hợp đồng mới phải bắt đầu từ buổi {first} trở đi."
            )
        return int(chosen)

    def renew(
        self,
        enrollment_id: int,
        *,
        enrolled_from_session: Optional[int] = None,
        enrolled_until_session: Optional[int] = None,
        discount_type: Optional[str] = None,
        discount_value: Optional[Decimal | int] = None,
        discount_source: Optional[str] = None,
        discount_reason: Optional[str] = None,
        actor=None,
    ) -> Enrollment:
        """Complete a contract that ran out and open the next one, in one transaction.

        The new contract follows the rules of ``enroll``: list price, and a discount only
        with its permission. Nothing is copied from the old contract and no money moves.
        """
        resolved_actor = actor if actor is not None else get_current_user()
        with self._session_factory() as session:
            repo = self._repository_provider.enrollments(session)
            repo.lock_scope_of(enrollment_id)
            old = repo.get_by_id(enrollment_id)
            if old is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            class_obj = self._repository_provider.classes(session).get_by_id(old.class_id)
            sessions = self._repository_provider.sessions(session).get_by_class(old.class_id)
            first = self._require_renewable(class_obj, old, sessions)
            start = self._renewal_start(old, first, enrolled_from_session)
            self._apply_transition(
                session, old, EnrollmentStatus.COMPLETED, None,
                transition_reason=f"Gia hạn: hợp đồng mới từ buổi {start}",
                actor=resolved_actor, withdrawn_from_session=None,
            )
            repo.flush()  # one ACTIVE contract per student and class
            first_day = next(
                (session_effective_date(item) for item in sessions
                 if int(item.session_number) == start), None
            )
            renewed = self._open_contract(
                session, repo, old.student_id, old.class_id,
                first_day or get_clock().today(),
                enrolled_from_session=start,
                enrolled_until_session=enrolled_until_session,
                discount_amount=0,
                discount_type=discount_type,
                discount_value=discount_value,
                discount_source=discount_source,
                discount_reason=discount_reason,
                actor=resolved_actor,
                renewal=True,
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(old)
            repo.refresh(renewed)
            self._publish_change(old, "COMPLETED", EnrollmentStatus.ACTIVE.value)
            self._publish_change(renewed, "ENROLLED", None)
            return renewed

    def get_contract_alerts(self, class_ids: Collection[int]) -> dict:
        """How many students of each class are close to the end of their contract.

        ``ending`` have 1 to 4 sessions left, ``ended`` have none. Classes without
        either are left out.
        """
        wanted = {int(item) for item in class_ids}
        with self._session_factory() as session:
            sessions: dict = {}
            for item in self._repository_provider.sessions(session).list_by_classes(wanted):
                sessions.setdefault(item.class_id, []).append(item)
            alerts: dict = {}
            for item in self._repository_provider.enrollments(
                session
            ).list_monthly_roster_candidates(wanted):
                if (
                    item.status != EnrollmentStatus.ACTIVE.value or not item.has_tuition_contract
                    or item.student is None or item.student.deleted_at is not None
                    or item.student.status == "ARCHIVED"
                ):
                    continue
                left = len(self._sessions_left(item, sessions.get(item.class_id, [])))
                if left <= CONTRACT_ENDING_SESSIONS:
                    counts = alerts.setdefault(item.class_id, {"ending": 0, "ended": 0})
                    counts["ending" if left else "ended"] += 1
            return alerts

    @staticmethod
    def _ranges_overlap(start_a: int, end_a: Optional[int], start_b: int, end_b: Optional[int]) -> bool:
        infinity = 2**31 - 1
        return int(start_a) <= int(end_b if end_b is not None else infinity) and int(start_b) <= int(end_a if end_a is not None else infinity)

    @staticmethod
    def _require_reason(reason: Optional[str], label: str) -> str:
        resolved = (reason or "").strip()
        if not resolved:
            raise EnrollmentValidationError(f"{label} reason is required.")
        return resolved

    @staticmethod
    def _require_active_tuition_range(enrollment: Enrollment) -> tuple[int, int]:
        if enrollment.status != EnrollmentStatus.ACTIVE.value:
            raise EnrollmentValidationError("Only an ACTIVE enrollment can be frozen or resumed.")
        start = enrollment.enrolled_from_session
        end = enrollment.enrolled_until_session
        if start is None or end is None:
            raise EnrollmentValidationError("Enrollment tuition session range is unresolved.")
        return int(start), int(end)

    @staticmethod
    def _require_manage_capability(actor) -> None:
        """Pausing, resuming and restoring change tuition, so they need more (D-024)."""
        if actor is not None:
            AuthorizationService.require(actor, Capability.ENROLLMENT_MANAGE)

    def list_freezes(self, enrollment_id: int) -> List[EnrollmentFreeze]:
        with self._session_factory() as session:
            if self._repository_provider.enrollments(session).get_by_id(enrollment_id) is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            return self._repository_provider.enrollment_freezes(session).list_for_enrollment(enrollment_id)

    def freeze(
        self,
        enrollment_id: int,
        start_session: int,
        reason: str,
        *,
        end_session: Optional[int] = None,
        actor=None,
    ) -> EnrollmentFreeze:
        """Pause tuition for an explicit session range without changing Sessions."""
        freeze_reason = self._require_reason(reason, "Freeze")
        resolved_actor = actor if actor is not None else get_current_user()
        self._require_manage_capability(resolved_actor)
        with self._session_factory() as session:
            enrollment_repo = self._repository_provider.enrollments(session)
            enrollment_repo.lock_scope_of(enrollment_id)
            enrollment = enrollment_repo.get_by_id(enrollment_id)
            if enrollment is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            range_start, range_end = self._require_active_tuition_range(enrollment)
            start_session = int(start_session)
            end_session = int(end_session) if end_session is not None else None
            if start_session < range_start or start_session > range_end:
                raise EnrollmentValidationError(
                    f"Freeze start session must be between {range_start} and {range_end}."
                )
            if end_session is not None and (end_session < start_session or end_session > range_end):
                raise EnrollmentValidationError(
                    f"Freeze end session must be between {start_session} and {range_end}."
                )
            sessions = self._repository_provider.sessions(session).get_by_class(enrollment.class_id)
            completed_numbers = [
                int(item.session_number)
                for item in sessions
                if item.status == SessionStatus.COMPLETED.value
            ]
            if completed_numbers and start_session <= max(completed_numbers):
                raise EnrollmentValidationError(
                    "Freeze cannot start on or before an already completed session; historical tuition cannot be reinterpreted."
                )
            freeze_repo = self._repository_provider.enrollment_freezes(session)
            existing = freeze_repo.list_for_enrollment(enrollment_id)
            if any(self._ranges_overlap(start_session, end_session, item.start_session, item.end_session) for item in existing):
                raise EnrollmentValidationError("Freeze range overlaps existing Enrollment freeze history.")
            freeze = EnrollmentFreeze(
                enrollment_id=enrollment_id,
                start_session=start_session,
                end_session=end_session,
                reason=freeze_reason,
                created_by=getattr(resolved_actor, "username", None),
            )
            freeze_repo.add(freeze)
            freeze_repo.flush()
            self._audit_service.record_in_session(
                session,
                action="TUITION_ENROLLMENT_FREEZE",
                module="tuition",
                target_type="enrollment",
                target_id=enrollment_id,
                target_name=enrollment.class_name,
                actor=resolved_actor,
                details={
                    "freeze_id": freeze.id,
                    "start_session": start_session,
                    "end_session": end_session,
                    "reason": freeze_reason,
                },
                summary=f"Tuition freeze for enrollment #{enrollment_id}",
            )
            record_for_active_write(
                session, module="enrollment", action="FREEZE",
                entity_type="Enrollment", entity_id=enrollment.id, entity_object=enrollment,
                summary_args={
                    "enrollment_id": enrollment.id,
                    "student_id": enrollment.student_id,
                    "class_id": enrollment.class_id,
                },
            )
            session.commit()
            mirror_after_successful_commit(session)
            freeze_repo.refresh(freeze)
            self._publish_change(enrollment, "TUITION_FROZEN", enrollment.status)
            return freeze

    def resume(
        self,
        enrollment_id: int,
        end_session: int,
        reason: str,
        *,
        actor=None,
    ) -> EnrollmentFreeze:
        """Close the currently open freeze; tuition resumes after end_session."""
        resume_reason = self._require_reason(reason, "Resume")
        resolved_actor = actor if actor is not None else get_current_user()
        self._require_manage_capability(resolved_actor)
        with self._session_factory() as session:
            enrollment_repo = self._repository_provider.enrollments(session)
            enrollment = enrollment_repo.get_by_id(enrollment_id)
            if enrollment is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            _, range_end = self._require_active_tuition_range(enrollment)
            freeze_repo = self._repository_provider.enrollment_freezes(session)
            freeze = freeze_repo.get_open(enrollment_id)
            if freeze is None:
                raise EnrollmentValidationError("Enrollment has no open tuition freeze to resume.")
            end_session = int(end_session)
            if end_session < int(freeze.start_session) or end_session > range_end:
                raise EnrollmentValidationError(
                    f"Last frozen session must be between {freeze.start_session} and {range_end}."
                )
            freeze.end_session = end_session
            freeze.resumed_at = get_clock().now()
            freeze.resume_reason = resume_reason
            freeze.resumed_by = getattr(resolved_actor, "username", None)
            self._audit_service.record_in_session(
                session,
                action="TUITION_ENROLLMENT_RESUME",
                module="tuition",
                target_type="enrollment",
                target_id=enrollment_id,
                target_name=enrollment.class_name,
                actor=resolved_actor,
                details={
                    "freeze_id": freeze.id,
                    "start_session": freeze.start_session,
                    "end_session": end_session,
                    "reason": resume_reason,
                },
                summary=f"Tuition resume for enrollment #{enrollment_id}",
            )
            record_for_active_write(
                session, module="enrollment", action="RESUME",
                entity_type="Enrollment", entity_id=enrollment.id, entity_object=enrollment,
                summary_args={
                    "enrollment_id": enrollment.id,
                    "student_id": enrollment.student_id,
                    "class_id": enrollment.class_id,
                },
            )
            session.commit()
            mirror_after_successful_commit(session)
            freeze_repo.refresh(freeze)
            self._publish_change(enrollment, "TUITION_RESUMED", enrollment.status)
            return freeze

    @staticmethod
    def _resolve_withdrawn_from_session(
        enrollment: Enrollment,
        sessions,
        explicit_session: Optional[int] = None,
    ) -> Optional[int]:
        start = getattr(enrollment, "enrolled_from_session", None)
        end = getattr(enrollment, "enrolled_until_session", None)
        if start is None or end is None:
            return None
        start = int(start)
        end = int(end)
        completed = [
            int(item.session_number)
            for item in sessions
            if (
                getattr(item, "status", None) == SessionStatus.COMPLETED.value
                and getattr(item, "session_number", None) is not None
                and start <= int(item.session_number) <= end
            )
        ]
        earliest_safe_boundary = max(start, (max(completed) + 1) if completed else start)
        latest_boundary = end + 1
        if explicit_session is None:
            return min(earliest_safe_boundary, latest_boundary)
        boundary = int(explicit_session)
        if boundary < earliest_safe_boundary or boundary > latest_boundary:
            raise EnrollmentValidationError(
                "Withdrawal effective session must be after all completed sessions "
                f"and between {earliest_safe_boundary} and {latest_boundary}."
            )
        return boundary

    def withdraw(
        self,
        enrollment_id: int,
        end_date: Optional[date] = None,
        *,
        effective_from_session: Optional[int] = None,
        reason: Optional[str] = None,
        actor=None,
    ) -> Enrollment:
        sessions_factory = getattr(self._repository_provider, "sessions", None)

        # Preserve the historical repository contract for injected/minimal
        # providers. They do not expose a Sessions repository, so there is
        # nothing useful to pre-read here; _transition() remains the single
        # Enrollment lookup exactly as before this feature.
        if not callable(sessions_factory):
            boundary = (
                int(effective_from_session)
                if effective_from_session is not None
                else None
            )
            return self._transition(
                enrollment_id,
                EnrollmentStatus.WITHDRAWN,
                end_date,
                reason=reason,
                actor=actor,
                withdrawn_from_session=boundary,
            )

        # Production/default providers are session-aware. Resolve the exact
        # first excluded Session before applying the lifecycle transition.
        with self._session_factory() as session:
            enrollment = self._repository_provider.enrollments(session).get_by_id(enrollment_id)
            if enrollment is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            sessions = sessions_factory(session).get_by_class(enrollment.class_id)
            boundary = self._resolve_withdrawn_from_session(
                enrollment,
                sessions,
                explicit_session=effective_from_session,
            )

        return self._transition(
            enrollment_id,
            EnrollmentStatus.WITHDRAWN,
            end_date,
            reason=reason,
            actor=actor,
            withdrawn_from_session=boundary,
        )

    def complete(
        self,
        enrollment_id: int,
        end_date: Optional[date] = None,
        *,
        reason: Optional[str] = None,
        actor=None,
    ) -> Enrollment:
        return self._transition(
            enrollment_id,
            EnrollmentStatus.COMPLETED,
            end_date,
            reason=reason,
            actor=actor,
        )

    def _restore_plan(self, session, enrollment: Enrollment) -> "_RestorePlan":
        """The scope and the waived sessions of a restore; refuse one that is not possible.

        Sessions taught while the student was away are waived (D-021): the completed
        ones that the withdrawal keeps out of the bill today. A session that has not
        taken place yet stays part of the contract.
        """
        if enrollment.status != EnrollmentStatus.WITHDRAWN.value:
            raise InvalidEnrollmentTransitionError("Only a WITHDRAWN enrollment can be restored.")
        class_obj = self._repository_provider.classes(session).get_by_id(enrollment.class_id)
        if class_obj is None or class_obj.deleted_at is not None:
            raise EnrollmentValidationError("Class not found or archived.")
        self._require_not_archived(
            self._repository_provider.students(session).get_by_id(enrollment.student_id)
        )
        repo = self._repository_provider.enrollments(session)
        if repo.exists(enrollment.student_id, enrollment.class_id, active_only=True):
            raise EnrollmentAlreadyActiveError("Student already has an active enrollment in this class.")
        if (
            enrollment.enrolled_from_session is None
            or enrollment.enrolled_until_session is None
            or not enrollment.planned_sessions
        ):
            raise EnrollmentValidationError("Enrollment tuition session range is unresolved.")
        withdrawn_from, ended_on = enrollment.withdrawn_from_session, enrollment.end_date
        if withdrawn_from is None and ended_on is None:
            raise EnrollmentValidationError(
                "Không xác định được học sinh nghỉ từ buổi nào, vì ghi danh không lưu buổi "
                "bắt đầu nghỉ và ngày nghỉ. Không thể khôi phục; hãy tạo ghi danh mới."
            )
        sessions = self._repository_provider.sessions(session).get_by_class(enrollment.class_id)
        first = int(enrollment.enrolled_from_session)
        last = last_session(first, int(enrollment.planned_sessions), cancelled_numbers(sessions))
        self._ensure_no_overlapping_contract(
            repo.get_by_student_and_class(enrollment.student_id, enrollment.class_id),
            sessions,
            new_start=first,
            new_end=last,
            exclude_enrollment_id=enrollment.id,
        )
        self._require_absence_settled(sessions, first, last, withdrawn_from, ended_on)
        waived = tuple(sorted(
            int(item.session_number)
            for item in sessions
            if item.status == SessionStatus.COMPLETED.value
            and first <= int(item.session_number) <= last
            and (
                (withdrawn_from is not None and int(item.session_number) >= int(withdrawn_from))
                or (ended_on is not None and session_effective_date(item) > ended_on)
            )
            and not any(freeze.contains_session(item.session_number) for freeze in enrollment.freezes)
        ))
        return _RestorePlan(first, last, waived)

    def _require_absence_settled(
        self, sessions, first: int, last: int, withdrawn_from: Optional[int], ended_on: Optional[date]
    ) -> None:
        """Refuse a restore while a session of the absence is still open (BUG-037).

        If it was taught and is marked only after the restore, it would be billed.
        """
        today = get_clock().today()
        pending = [
            item for item in sessions
            if item.status not in (SessionStatus.COMPLETED.value, SessionStatus.CANCELLED.value)
            and first <= int(item.session_number) <= last
            and session_effective_date(item) < today
            and (
                session_effective_date(item) > ended_on if ended_on is not None
                else int(item.session_number) >= int(withdrawn_from)
            )
        ]
        if pending:
            names = ", ".join(
                f"#{item.session_number} ({session_effective_date(item):%d/%m/%Y})"
                for item in pending
            )
            raise EnrollmentValidationError(
                f"Trong thời gian nghỉ còn {len(pending)} buổi đã qua ngày mà chưa đánh dấu: {names}. "
                "Hãy đánh dấu hoàn thành, dời ngày hoặc hủy các buổi này trước, rồi khôi phục."
            )

    def preview_restore(self, enrollment_id: int) -> dict:
        """What ``restore`` would do now: the new range and the sessions it waives."""
        self._require_manage_capability(get_current_user())
        with self._session_factory() as session:
            enrollment = self._repository_provider.enrollments(session).get_by_id(enrollment_id)
            if enrollment is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            plan = self._restore_plan(session, enrollment)
            return {
                "enrollment_id": enrollment_id,
                "enrolled_from_session": plan.first_session,
                "enrolled_until_session": plan.last_session,
                "waived_sessions": list(plan.waived),
            }

    @staticmethod
    def _waive_sessions(enrollment: Enrollment, numbers, reason: str, actor) -> None:
        """Record each unbroken run of ``numbers`` as a tuition pause that is over."""
        username = getattr(actor, "username", None)
        text = f"Miễn học phí các buổi trong thời gian nghỉ do khôi phục ghi danh: {reason}"
        runs: list[list[int]] = []
        for number in numbers:
            if runs and number == runs[-1][1] + 1:
                runs[-1][1] = number
            else:
                runs.append([number, number])
        for start, end in runs:
            enrollment.freezes.append(EnrollmentFreeze(
                start_session=start, end_session=end, reason=text, created_by=username,
                resumed_at=get_clock().now(), resume_reason=text, resumed_by=username,
            ))

    def follow_cancelled_session(self, session, class_id: int, session_number: int) -> List[Enrollment]:
        """Give every open enrollment that covered the session a later one instead.

        Runs in the transaction that cancels the session. Only the last session of the
        range moves; the agreed fee, the discount, the unit fee and the number of
        sessions stay as agreed (D-021). The caller publishes the returned changes.
        """
        cancelled = cancelled_numbers(
            self._repository_provider.sessions(session).get_by_class(class_id)
        ) | {int(session_number)}
        moved = []
        for enrollment in self._repository_provider.enrollments(session).get_active_by_class(class_id):
            if not enrollment.has_tuition_contract or not (
                enrollment.enrolled_from_session <= session_number <= enrollment.enrolled_until_session
            ):
                continue
            previous = enrollment.enrolled_until_session
            last = last_session(
                enrollment.enrolled_from_session, enrollment.planned_sessions, cancelled
            )
            if last == previous:
                continue
            enrollment.enrolled_until_session = last
            moved.append(enrollment)
            self._audit_service.record_in_session(
                session,
                action="ENROLLMENT_RANGE_MOVED",
                module="enrollment",
                target_type="enrollment",
                target_id=enrollment.id,
                target_name=enrollment.class_name or f"Class #{class_id}",
                actor=get_current_user(),
                details={
                    "student_id": enrollment.student_id,
                    "class_id": class_id,
                    "cancelled_session": int(session_number),
                    "previous_until_session": previous,
                    "enrolled_until_session": last,
                },
                summary=f"Session {session_number} cancelled: Enrollment#{enrollment.id} until session {last}",
            )
            self._record_enrollment_change(session, enrollment, "RANGE_MOVED")
        return moved

    def withdraw_all_of_student(self, session, student_id: int, reason: str) -> List[Enrollment]:
        """End every open enrollment of a student by the rules of ``withdraw``.

        Runs in the transaction that archives the student, so either all of it is
        saved or nothing. The caller publishes the returned changes.
        """
        enrollments = self._repository_provider.enrollments(session).lock_active_of_student(student_id)
        frozen = [item for item in enrollments if item.has_open_freeze]
        if frozen:
            names = ", ".join(item.class_name or f"#{item.class_id}" for item in frozen)
            raise InvalidEnrollmentTransitionError(
                f"Học sinh đang bảo lưu ở lớp: {names}. "
                "Hãy kết thúc bảo lưu trước khi lưu trữ; chưa có gì thay đổi."
            )
        for enrollment in enrollments:
            boundary = self._resolve_withdrawn_from_session(
                enrollment,
                self._repository_provider.sessions(session).get_by_class(enrollment.class_id),
            )
            self._apply_transition(
                session, enrollment, EnrollmentStatus.WITHDRAWN, None,
                transition_reason=reason, actor=get_current_user(),
                withdrawn_from_session=boundary,
            )
        return enrollments

    @staticmethod
    def _record_enrollment_change(session, enrollment: Enrollment, action: str) -> None:
        record_for_active_write(
            session, module="enrollment", action=action,
            entity_type="Enrollment", entity_id=enrollment.id, entity_object=enrollment,
            summary_args={
                "enrollment_id": enrollment.id,
                "student_id": enrollment.student_id,
                "class_id": enrollment.class_id,
            },
        )

    def restore(
        self,
        enrollment_id: int,
        *,
        reason: str,
        actor=None,
    ) -> Enrollment:
        restore_reason = self._require_reason(reason, "Restore")
        resolved_actor = actor if actor is not None else get_current_user()
        self._require_manage_capability(resolved_actor)
        with self._session_factory() as session:
            repo = self._repository_provider.enrollments(session)
            repo.lock_scope_of(enrollment_id)
            enrollment = repo.get_by_id(enrollment_id)
            if enrollment is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            plan = self._restore_plan(session, enrollment)
            previous_status = enrollment.status
            previous_end_date = enrollment.end_date
            enrollment.status = EnrollmentStatus.ACTIVE.value
            enrollment.end_date = None
            enrollment.withdrawn_from_session = None
            previous_until = enrollment.enrolled_until_session
            enrollment.enrolled_until_session = plan.last_session
            self._waive_sessions(enrollment, plan.waived, restore_reason, resolved_actor)
            audit_factory = getattr(self._repository_provider, "audit_logs", None)
            if callable(audit_factory):
                self._audit_service.record_in_session(
                    session,
                    action="ENROLLMENT_RESTORED",
                    module="enrollment",
                    target_type="enrollment",
                    target_id=enrollment.id,
                    target_name=(
                        getattr(enrollment, "class_name", None)
                        or f"Class #{enrollment.class_id}"
                    ),
                    actor=resolved_actor,
                    details={
                        "student_id": enrollment.student_id,
                        "class_id": enrollment.class_id,
                        "previous_status": previous_status,
                        "current_status": enrollment.status,
                        "previous_end_date": previous_end_date.isoformat() if previous_end_date else None,
                        "previous_until_session": previous_until,
                        "enrolled_until_session": enrollment.enrolled_until_session,
                        "waived_sessions": list(plan.waived),
                        "reason": restore_reason,
                    },
                    summary=f"Restore Enrollment#{enrollment.id}",
                )
            record_for_active_write(
                session, module="enrollment", action="RESTORE",
                entity_type="Enrollment", entity_id=enrollment.id, entity_object=enrollment,
                summary_args={
                    "enrollment_id": enrollment.id,
                    "student_id": enrollment.student_id,
                    "class_id": enrollment.class_id,
                },
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(enrollment)
            self._publish_change(enrollment, "RESTORED", previous_status)
            return enrollment

    def _apply_transition(
        self,
        session,
        enrollment: Enrollment,
        target: EnrollmentStatus,
        end_date: Optional[date],
        *,
        transition_reason: str,
        actor,
        withdrawn_from_session: Optional[int],
    ) -> None:
        """Write one checked transition and its history in the caller's transaction."""
        previous_status = enrollment.status
        previous_end_date = enrollment.end_date
        enrollment.status = target.value
        enrollment.end_date = end_date or get_clock().today()
        if target == EnrollmentStatus.WITHDRAWN:
            enrollment.withdrawn_from_session = withdrawn_from_session
        action = (
            "ENROLLMENT_WITHDRAWN"
            if target == EnrollmentStatus.WITHDRAWN
            else "ENROLLMENT_COMPLETED"
        )
        audit_factory = getattr(self._repository_provider, "audit_logs", None)
        if callable(audit_factory):
            self._audit_service.record_in_session(
                session,
                action=action,
                module="enrollment",
                target_type="enrollment",
                target_id=enrollment.id,
                target_name=(
                    getattr(enrollment, "class_name", None)
                    or getattr(getattr(enrollment, "class_", None), "name", None)
                    or f"Class #{enrollment.class_id}"
                ),
                actor=actor,
                details={
                    "student_id": enrollment.student_id,
                    "class_id": enrollment.class_id,
                    "previous_status": previous_status,
                    "current_status": enrollment.status,
                    "previous_end_date": previous_end_date.isoformat() if previous_end_date else None,
                    "end_date": enrollment.end_date.isoformat(),
                    "withdrawn_from_session": enrollment.withdrawn_from_session,
                    "reason": transition_reason,
                },
                summary=f"{action}: Enrollment#{enrollment.id}",
            )
        self._record_enrollment_change(session, enrollment, "CHANGE_STATUS")

    def _transition(
        self,
        enrollment_id: int,
        target: EnrollmentStatus,
        end_date: Optional[date],
        *,
        reason: Optional[str] = None,
        actor=None,
        withdrawn_from_session: Optional[int] = None,
    ) -> Enrollment:
        resolved_actor = actor if actor is not None else get_current_user()
        transition_reason = (reason or "").strip() or (
            "Withdrawn from class" if target == EnrollmentStatus.WITHDRAWN else "Enrollment completed"
        )
        with self._session_factory() as session:
            repo = self._repository_provider.enrollments(session)
            lock_scope_of = getattr(repo, "lock_scope_of", None)
            if callable(lock_scope_of):
                lock_scope_of(enrollment_id)
            enrollment = repo.get_by_id(enrollment_id)
            if enrollment is None:
                raise EnrollmentNotFoundError(f"Enrollment {enrollment_id} not found.")
            class_obj = self._repository_provider.classes(session).get_by_id(enrollment.class_id)
            if class_obj is None or class_obj.deleted_at is not None:
                raise EnrollmentValidationError(
                    f"Archived class {enrollment.class_id} cannot change enrollments until restored."
                )
            if enrollment.status != EnrollmentStatus.ACTIVE.value:
                raise InvalidEnrollmentTransitionError(
                    f"Cannot transition {enrollment.status!r} enrollment to {target.value}."
                )
            freeze_factory = getattr(self._repository_provider, "enrollment_freezes", None)
            if callable(freeze_factory) and freeze_factory(session).get_open(enrollment_id) is not None:
                raise InvalidEnrollmentTransitionError(
                    "Resume the open tuition freeze before completing or withdrawing this enrollment."
                )
            previous_status = enrollment.status
            self._apply_transition(
                session, enrollment, target, end_date,
                transition_reason=transition_reason, actor=resolved_actor,
                withdrawn_from_session=withdrawn_from_session,
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(enrollment)
            self._publish_change(
                enrollment,
                "COMPLETED" if target == EnrollmentStatus.COMPLETED else "WITHDRAWN",
                previous_status,
            )
            return enrollment
    def get_student_history(self, student_id: int) -> List[Enrollment]:
        with self._session_factory() as session:
            return self._repository_provider.enrollments(session).get_by_student(student_id)

    def get_active_students(self, class_id: int):
        with self._session_factory() as session:
            return [
                e.student
                for e in self._repository_provider.enrollments(session).get_by_class_with_student(class_id)
                if e.status == EnrollmentStatus.ACTIVE.value and e.student
            ]