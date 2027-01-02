"""
Enrollment repository - data access for Enrollment entity.
"""
from datetime import date
from decimal import Decimal
from typing import Collection, Iterable, List, Optional, Tuple

from sqlalchemy.orm import Session, joinedload
from sqlalchemy import and_, case, desc, func, or_, select

from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.models.class_ import Class
from centermanager.models.parent import Parent
from centermanager.models.session import Session as TeachingSession, SessionStatus
from centermanager.repositories.allocation_lock import (
    AllocationLock,
    has_advisory_locks,
    lock_allocation,
)
from centermanager.repositories.base import BaseRepository


class EnrollmentRepository(BaseRepository[Enrollment]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Enrollment)

    def lock_scope(
        self, *, student_id: Optional[int] = None, class_ids: Iterable[Optional[int]] = ()
    ) -> None:
        """Keep others from opening or ending these enrollments, or changing the status
        of a session of these classes, until this transaction ends.

        Call it before the reads the write depends on.
        """
        if student_id is not None:
            lock_allocation(self._session, AllocationLock.ENROLLMENTS_OF_STUDENT, student_id)
        for class_id in sorted({item for item in class_ids if item is not None}):
            lock_allocation(self._session, AllocationLock.ENROLLMENTS_OF_CLASS, class_id)

    def lock_scope_of(self, enrollment_id: int, *, other_class_id: Optional[int] = None) -> None:
        """``lock_scope`` for the student and the class of one enrollment."""
        if not has_advisory_locks(self._session):
            return
        # Columns only: a row loaded here would hide what others save before the lock.
        owner = self._session.execute(
            select(Enrollment.student_id, Enrollment.class_id).where(Enrollment.id == enrollment_id)
        ).first()
        if owner is not None:
            self.lock_scope(
                student_id=owner.student_id, class_ids=(owner.class_id, other_class_id)
            )

    def list_active_of_student(self, student_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.student_id == student_id,
            Enrollment.status == "ACTIVE",
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).order_by(Enrollment.id).all()

    def lock_active_of_student(self, student_id: int) -> List[Enrollment]:
        """Every open enrollment of the student, with its student and classes locked."""
        self.lock_scope(student_id=student_id)
        class_ids = self._session.scalars(
            select(Enrollment.class_id).where(
                Enrollment.student_id == student_id, Enrollment.status == "ACTIVE"
            )
        ).all()
        self.lock_scope(class_ids=class_ids)
        return self.list_active_of_student(student_id)

    def _diagnostic_query(self, rule_id: str):
        """Scalar evidence about enrollments as they are now; D11 and D12 look at open ones."""
        if rule_id == "D13":
            return self._refunded_beyond_money_query()
        query = self._session.query(
            Enrollment.id.label("enrollment_id"),
            Enrollment.student_id.label("student_id"),
            Enrollment.class_id.label("class_id"),
            Enrollment.planned_sessions.label("planned_sessions"),
            Enrollment.enrolled_from_session.label("first_session"),
            Enrollment.enrolled_until_session.label("last_session"),
        ).filter(
            Enrollment.status == "ACTIVE",
            Enrollment.reconciled_into_enrollment_id.is_(None),
        )
        if rule_id == "D11":
            return query.join(Student, Student.id == Enrollment.student_id).filter(
                Student.status == "ARCHIVED"
            )
        if rule_id != "D12":
            raise ValueError("Unsupported enrollment diagnostics rule.")
        cancelled = (
            select(func.count(TeachingSession.id))
            .where(
                TeachingSession.class_id == Enrollment.class_id,
                TeachingSession.status == SessionStatus.CANCELLED.value,
                TeachingSession.session_number >= Enrollment.enrolled_from_session,
                TeachingSession.session_number <= Enrollment.enrolled_until_session,
            )
            .correlate(Enrollment)
            .scalar_subquery()
        )
        last_is_cancelled = (
            select(TeachingSession.id)
            .where(
                TeachingSession.class_id == Enrollment.class_id,
                TeachingSession.status == SessionStatus.CANCELLED.value,
                TeachingSession.session_number == Enrollment.enrolled_until_session,
            )
            .correlate(Enrollment)
            .exists()
        )
        covered = (
            Enrollment.enrolled_until_session - Enrollment.enrolled_from_session + 1 - cancelled
        )
        return query.filter(
            Enrollment.class_id.is_not(None),
            and_(
                Enrollment.planned_sessions.is_not(None),
                Enrollment.enrolled_from_session.is_not(None),
                Enrollment.enrolled_until_session.is_not(None),
            ),
            or_(covered != Enrollment.planned_sessions, last_is_cancelled),
        ).add_columns(covered.label("covered_sessions"))

    def _refunded_beyond_money_query(self):
        """Refunds above the real money received (BUG-036), also of ended enrollments.

        A transfer whose share of money is unknown counts in favour of the refund.
        """
        def total(column, *conditions):
            return (
                select(func.coalesce(func.sum(column), 0)).where(*conditions)
                .correlate(Enrollment).scalar_subquery()
            )

        tuition = (
            Income.enrollment_id == Enrollment.id,
            Income.income_type == "Tuition",
            Income.status == Income.STATUS_ACTIVE,
            Income.deleted_at.is_(None),
        )
        money = EnrollmentTransfer.transferred_cash
        remaining = (
            total(Income.amount, *tuition)
            + total(func.coalesce(money, EnrollmentTransfer.transferred_credit),
                    EnrollmentTransfer.target_enrollment_id == Enrollment.id)
            - total(func.coalesce(money, 0),
                    EnrollmentTransfer.source_enrollment_id == Enrollment.id)
        )
        return self._session.query(
            Enrollment.id.label("enrollment_id"),
            Enrollment.student_id.label("student_id"),
            Enrollment.class_id.label("class_id"),
            (-remaining).label("excess"),
        ).filter(
            Enrollment.reconciled_into_enrollment_id.is_(None),
            select(Income.id).where(*tuition, Income.amount < 0).correlate(Enrollment).exists(),
            # Less than the smallest amount is rounding.
            remaining <= Decimal("-0.01"),
        )

    def count_diagnostic_cases(self, rule_id: str) -> int:
        return self._diagnostic_query(rule_id).count()

    def list_diagnostic_cases(self, rule_id: str, *, offset: int, limit: int):
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Invalid diagnostics page bounds.")
        return (
            self._diagnostic_query(rule_id)
            .order_by(Enrollment.id).offset(offset).limit(limit).all()
        )

    def exists(self, student_id: int, class_id: int, active_only: bool = True) -> bool:
        query = self._session.query(Enrollment).filter(
            Enrollment.student_id == student_id,
            Enrollment.class_id == class_id,
            Enrollment.reconciled_into_enrollment_id.is_(None),
        )
        if active_only:
            query = query.filter(Enrollment.status == "ACTIVE")
        return query.first() is not None

    def exists_on_date(self, student_id: int, class_id: int, on_date: date) -> bool:
        return (
            self._session.query(Enrollment.id)
            .filter(
                Enrollment.student_id == student_id,
                Enrollment.class_id == class_id,
                Enrollment.reconciled_into_enrollment_id.is_(None),
                or_(Enrollment.start_date.is_(None), Enrollment.start_date <= on_date),
                or_(Enrollment.end_date.is_(None), Enrollment.end_date >= on_date),
            )
            .first()
            is not None
        )

    def get_active(self, student_id: int, class_id: int) -> Optional[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.student_id == student_id,
            Enrollment.class_id == class_id,
            Enrollment.status == "ACTIVE",
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).first()

    def get_active_by_class(self, class_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.class_id == class_id,
            Enrollment.status == "ACTIVE",
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).order_by(Enrollment.id).all()

    def get_by_student_and_class(self, student_id: int, class_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.student_id == student_id,
            Enrollment.class_id == class_id,
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).order_by(desc(Enrollment.created_at)).all()

    def get_by_student_and_class_including_reconciled(
        self, student_id: int, class_id: int
    ) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.student_id == student_id,
            Enrollment.class_id == class_id,
        ).order_by(desc(Enrollment.created_at), desc(Enrollment.id)).all()

    def get_by_student(self, student_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.student_id == student_id
        ).order_by(desc(Enrollment.created_at)).all()

    def search_tuition_payment_candidates(
        self,
        query: str = "",
        *,
        mode: str = "ACTIVE",
        limit: int = 20,
    ) -> List[Enrollment]:
        """Search Enrollment identities for tuition payment entry.

        Modes:
        - ACTIVE: current operational contracts only; archived Students/Classes hidden.
        - OLD_DEBT: historical contracts; archived Students/Classes remain eligible
          because archival must not erase outstanding financial obligations.
        - ALL: all canonical contracts for non-deleted Students.

        Debt itself is calculated by IncomeService from the canonical tuition
        accrual/settlement policy; this repository only scopes candidate identities.
        """
        normalized_mode = (mode or "ACTIVE").upper()
        if normalized_mode not in {"ACTIVE", "OLD_DEBT", "ALL"}:
            raise ValueError(f"Unsupported tuition picker mode: {mode}")

        q = (
            self._session.query(Enrollment)
            .options(
                joinedload(Enrollment.student),
                joinedload(Enrollment.class_),
                joinedload(Enrollment.freezes),
            )
            .join(Enrollment.student)
            .join(Enrollment.class_)
            .outerjoin(Student.parents)
            .filter(
                Enrollment.reconciled_into_enrollment_id.is_(None),
                Student.deleted_at.is_(None),
            )
        )

        if normalized_mode == "ACTIVE":
            q = q.filter(
                Enrollment.status == "ACTIVE",
                Student.status != "ARCHIVED",
                Class.deleted_at.is_(None),
            )
        elif normalized_mode == "OLD_DEBT":
            q = q.filter(Enrollment.status.in_(("WITHDRAWN", "COMPLETED")))

        term = (query or "").strip()
        if term:
            like = f"%{term}%"
            q = q.filter(
                or_(
                    Student.student_code.ilike(like),
                    Student.full_name.ilike(like),
                    Student.preferred_name.ilike(like),
                    Parent.name.ilike(like),
                    Parent.phone.ilike(like),
                    Class.name.ilike(like),
                    Class.course.ilike(like),
                    Enrollment.class_name.ilike(like),
                    Enrollment.course_name.ilike(like),
                )
            )

        active_first = case((Enrollment.status == "ACTIVE", 0), else_=1)
        archived_student_last = case((Student.status == "ARCHIVED", 1), else_=0)
        archived_class_last = case((Class.deleted_at.is_not(None), 1), else_=0)
        return (
            q.distinct()
            .order_by(
                active_first,
                archived_student_last,
                archived_class_last,
                Student.full_name.asc(),
                Class.name.asc(),
                Enrollment.id.desc(),
            )
            .limit(max(1, min(int(limit or 20), 100)))
            .all()
        )

    def list_for_outstanding(
        self,
        class_id: Optional[int] = None,
        search_text: Optional[str] = None,
        offset: int = 0,
        limit: Optional[int] = 100,
        course_name: Optional[str] = None,
        student_id: Optional[int] = None,
        period_start=None,
        period_end=None,
    ) -> Tuple[List[Enrollment], int]:
        query = (
            self._session.query(Enrollment)
            .options(
                joinedload(Enrollment.student),
                joinedload(Enrollment.class_),
                joinedload(Enrollment.freezes),
            )
            .join(Enrollment.student)
            .filter(
                Enrollment.class_id.isnot(None),
                Enrollment.reconciled_into_enrollment_id.is_(None),
            )
        )
        if class_id is not None:
            query = query.filter(Enrollment.class_id == class_id)
        if course_name:
            search_course = f"%{course_name.strip()}%"
            query = query.join(Enrollment.class_).filter(
                or_(Enrollment.course_name.ilike(search_course), Class.course.ilike(search_course))
            )
        if student_id is not None:
            query = query.filter(Enrollment.student_id == student_id)
        if period_start is not None:
            query = query.filter(or_(Enrollment.end_date.is_(None), Enrollment.end_date >= period_start))
        if period_end is not None:
            query = query.filter(or_(Enrollment.start_date.is_(None), Enrollment.start_date <= period_end))
        if search_text:
            search = f"%{search_text.strip()}%"
            query = query.filter(
                or_(
                    Student.full_name.ilike(search),
                    Student.student_code.ilike(search),
                    Enrollment.course_name.ilike(search),
                    Enrollment.class_name.ilike(search),
                )
            )
        total = query.count()
        query = query.order_by(desc(Enrollment.created_at), desc(Enrollment.id)).offset(max(0, offset))
        if limit is not None:
            query = query.limit(max(1, limit))
        return query.all(), total

    def list_monthly_roster_candidates(self, class_ids: set[int]) -> List[Enrollment]:
        if not class_ids:
            return []
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.student),
            joinedload(Enrollment.freezes),
        ).filter(
            Enrollment.class_id.in_(class_ids),
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).all()

    def list_of_students(self, student_ids: Collection[int]) -> List[Enrollment]:
        """Every contract of these students that counts for tuition, ended ones included."""
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.student),
            joinedload(Enrollment.class_).lazyload(Class.teachers),
            joinedload(Enrollment.freezes),
        ).filter(
            Enrollment.student_id.in_(student_ids),
            Enrollment.class_id.isnot(None),
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).order_by(Enrollment.id).all()

    def get_by_class(self, class_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.freezes)
        ).filter(
            Enrollment.class_id == class_id,
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).order_by(Enrollment.id).all()

    def get_by_class_with_student(self, class_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.student),
            joinedload(Enrollment.freezes),
        ).filter(
            Enrollment.class_id == class_id,
            Enrollment.reconciled_into_enrollment_id.is_(None),
        ).order_by(Enrollment.id).all()

    def get_by_class_with_student_including_reconciled(self, class_id: int) -> List[Enrollment]:
        return self._session.query(Enrollment).options(
            joinedload(Enrollment.student),
            joinedload(Enrollment.freezes),
        ).filter(
            Enrollment.class_id == class_id,
        ).order_by(Enrollment.id).all()

    def add(self, enrollment: Enrollment) -> Enrollment:
        self._session.add(enrollment)
        return enrollment

    def flush(self) -> None:
        self._session.flush()

    def delete(self, enrollment: Enrollment) -> None:
        self._session.delete(enrollment)
