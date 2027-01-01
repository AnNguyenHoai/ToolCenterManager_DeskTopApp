# -*- coding: utf-8 -*-
"""ClassService - business logic for Class entity."""
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Optional, List, Any

from sqlalchemy.orm import Session, sessionmaker

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.core.clock import get_clock
from centermanager.services.timeline_actor import resolve_timeline_actor
from centermanager.models.class_ import Class
from centermanager.models.student import Student
from centermanager.models.class_timeline_event import ClassTimelineEventType
from centermanager.models.enrollment import Enrollment
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_assignment import TeacherAssignment
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.events.class_events import (
    ClassCreated, ClassUpdated, ClassArchived, ClassRestored,
)
from centermanager.services.exceptions import StudentServiceError, StudentValidationError
from centermanager.services.unset import UNSET


class ClassNotFoundError(StudentServiceError):
    pass


class ClassValidationError(StudentServiceError):
    pass


class ClassAlreadyDeletedError(StudentServiceError):
    pass


class ClassNotDeletedError(StudentServiceError):
    pass


class ClassFullError(StudentServiceError):
    pass


class ClassArchivedError(StudentServiceError):
    """Raised when a mutation targets an archived class."""
    pass


class StudentAlreadyEnrolledError(StudentServiceError):
    pass


class ClassService:
    def __init__(
        self,
        session_factory: sessionmaker,
        timeline_service: Optional[ClassTimelineService] = None,
        event_bus: Optional[EventDispatcherProtocol] = None,
        repository_provider: Optional[RepositoryProvider] = None,
    ) -> None:
        self._session_factory = session_factory
        self._timeline_service = timeline_service
        self._event_bus = event_bus
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()

    def _publish(self, event) -> None:
        if self._event_bus is not None:
            self._event_bus.publish(event)

    def _utc_now(self) -> datetime:
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def _normalize_text(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None

    def _validate_name(self, name: Optional[str]) -> str:
        normalized = self._normalize_text(name)
        if not normalized:
            raise ClassValidationError("Class name is required and cannot be blank.")
        return normalized

    @staticmethod
    def _validate_course_contract(
        *,
        start_date: Optional[date],
        course_fee: Optional[int],
        duration_months: Optional[int],
        planned_sessions: Optional[int],
        sessions_per_week: Optional[int],
        require_complete: bool,
    ) -> None:
        """Validate the course contract without inventing missing historical data.

        Legacy classes are allowed to remain unresolved while the UI migrates in
        TUITION-02. As soon as a caller supplies course-contract metadata, the
        contract must be complete and internally valid.
        """
        if course_fee is not None and course_fee < 0:
            raise ClassValidationError("Course fee cannot be negative.")

        if not require_complete:
            return

        if start_date is None:
            raise ClassValidationError("Start date is required for a course contract.")
        if course_fee is None:
            raise ClassValidationError("Course fee is required for a course contract.")
        if duration_months is None or duration_months <= 0:
            raise ClassValidationError("Duration months must be greater than zero.")
        if planned_sessions is None or planned_sessions <= 0:
            raise ClassValidationError("Planned sessions must be greater than zero.")
        if sessions_per_week is None or sessions_per_week <= 0:
            raise ClassValidationError("Sessions per week must be greater than zero.")

    @staticmethod
    def _repo_flush_if_supported(repo) -> None:
        flush = getattr(repo, "flush", None)
        if flush is not None:
            flush()

    @staticmethod
    def _record_fee_version_if_supported(
        repo,
        class_id: int,
        *,
        effective_from: date,
        fee: Optional[int],
        source: str,
    ) -> None:
        recorder = getattr(repo, "add_fee_version", None)
        if recorder is not None:
            recorder(
                class_id,
                effective_from=effective_from,
                fee=fee,
                source=source,
                changed_by=resolve_timeline_actor(),
            )

    def _require_active_class(self, class_obj: Optional[Class], class_id: int) -> Class:
        if class_obj is None:
            raise ClassNotFoundError(f"Class {class_id} not found.")
        if class_obj.deleted_at is not None:
            raise ClassArchivedError(
                f"Class {class_id} is archived and cannot be modified until restored."
            )
        return class_obj

    def _archive_snapshot(self, session: Session, class_id: int) -> dict:
        enrollment_repo = self._repository_provider.enrollments(session)
        assignment_repo = self._repository_provider.teacher_assignments(session)
        session_repo = self._repository_provider.sessions(session)

        active_enrollments = len(enrollment_repo.get_active_by_class(class_id))
        teacher_assignments = len(assignment_repo.get_by_class(class_id))
        total_sessions = len(session_repo.get_by_class(class_id))
        return {
            "active_enrollments": active_enrollments,
            "teacher_assignments": teacher_assignments,
            "sessions": total_sessions,
        }

    # ===== CRUD =====

    def create_class(
        self,
        name: str,
        course: Optional[str] = None,
        start_date: Optional[date] = None,
        end_date: Optional[date] = None,
        capacity: Optional[int] = None,
        status: str = "ACTIVE",
        fee: Optional[int] = None,
        course_fee: Optional[int] = None,
        duration_months: Optional[int] = None,
        planned_sessions: Optional[int] = None,
        sessions_per_week: Optional[int] = None,
    ) -> Class:
        norm_name = self._validate_name(name)
        norm_course = self._normalize_text(course)

        # ``fee`` is a temporary compatibility alias. New callers use
        # ``course_fee``. Keep the legacy shadow synchronized until #350.
        if course_fee is not None and fee is not None and course_fee != fee:
            raise ClassValidationError("Legacy fee and course fee cannot disagree.")
        resolved_course_fee = course_fee if course_fee is not None else fee
        has_new_contract_input = any(
            value is not None
            for value in (course_fee, duration_months, planned_sessions, sessions_per_week)
        )
        self._validate_course_contract(
            start_date=start_date,
            course_fee=resolved_course_fee,
            duration_months=duration_months,
            planned_sessions=planned_sessions,
            sessions_per_week=sessions_per_week,
            require_complete=has_new_contract_input,
        )

        with self._session_factory() as session:
            class_obj = Class(
                name=norm_name,
                course=norm_course,
                start_date=start_date,
                end_date=end_date,
                capacity=capacity,
                status=status,
                fee=resolved_course_fee,
                course_fee=resolved_course_fee,
                duration_months=duration_months,
                planned_sessions=planned_sessions,
                sessions_per_week=sessions_per_week,
            )
            repo = self._repository_provider.classes(session)
            repo.add(class_obj)
            self._repo_flush_if_supported(repo)
            if class_obj.id is not None:
                self._record_fee_version_if_supported(
                    repo,
                    class_obj.id,
                    effective_from=class_obj.start_date or get_clock().today(),
                    fee=class_obj.fee,
                    source="CLASS_CREATE",
                )
            record_for_active_write(
                session, module="class", action="CREATE",
                entity_type="Class", entity_id=class_obj.id, entity_object=class_obj,
                summary_args={"class_id": class_obj.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(class_obj)

            if self._timeline_service:
                self._timeline_service.log_event(
                    class_id=class_obj.id,
                    event_type=ClassTimelineEventType.CLASS_CREATED,
                    title="Class Created",
                    description=f"{class_obj.name} was created.",
                )
            self._publish(ClassCreated(
                class_id=class_obj.id,
                class_name=class_obj.name,
            ))
            return class_obj

    def get_class(self, class_id: int) -> Class:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            class_obj = repo.get_by_id(class_id)
            if class_obj is None or class_obj.deleted_at is not None:
                raise ClassNotFoundError(f"Class {class_id} not found or deleted.")
            return class_obj

    def get_class_with_details(self, class_id: int) -> Class:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            class_obj = repo.get_by_id_with_relations(class_id)
            if class_obj is None or class_obj.deleted_at is not None:
                raise ClassNotFoundError(f"Class {class_id} not found or deleted.")
            return class_obj

    def get_archived_class_with_details(self, class_id: int) -> Class:
        """Read-only historical detail access; mutation APIs still reject archived classes."""
        with self._session_factory() as session:
            class_obj = self._repository_provider.classes(session).get_by_id_with_relations(class_id)
            if class_obj is None or class_obj.deleted_at is None:
                raise ClassNotFoundError(f"Archived class {class_id} not found.")
            return class_obj

    def get_historical_enrolled_students(self, class_id: int) -> List[Student]:
        """Show historical students even though class archive withdrew ACTIVE enrollments."""
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            class_obj = repo.get_by_id(class_id)
            if class_obj is None:
                raise ClassNotFoundError(f"Class {class_id} not found.")
            if class_obj.deleted_at is None:
                return self.get_enrolled_students(class_id)
            enrollments = self._repository_provider.enrollments(session).get_by_class_with_student(class_id)
            students = {}
            for enrollment in enrollments:
                if enrollment.student is not None:
                    students[enrollment.student.id] = enrollment.student
            return sorted(students.values(), key=lambda student: (student.full_name or "").casefold())

    def list_classes(self, include_archived: bool = False) -> List[Class]:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            if include_archived:
                return repo.list_all()
            return repo.list_active()

    def list_archived_classes(self) -> List[Class]:
        with self._session_factory() as session:
            return self._repository_provider.classes(session).list_archived()

    def get_active_class_overview(self) -> list[dict]:
        """Read-only projection for the operational Class Overview page."""
        with self._session_factory() as session:
            classes = self._repository_provider.classes(session).list_active_with_students()
            overview = []
            for class_obj in classes:
                students = []
                for enrollment in class_obj.enrollments or []:
                    student = getattr(enrollment, "student", None)
                    if student is None:
                        continue
                    students.append(
                        {
                            "student_id": student.id,
                            "student_code": student.student_code or "",
                            "full_name": student.full_name or "",
                        }
                    )
                students.sort(
                    key=lambda item: (
                        item["full_name"].casefold(),
                        item["student_code"].casefold(),
                    )
                )
                overview.append(
                    {
                        "class_id": class_obj.id,
                        "class_name": class_obj.name,
                        "course": class_obj.course or "",
                        "capacity": class_obj.capacity,
                        "teachers": [
                            teacher.full_name
                            for teacher in (class_obj.teachers or [])
                            if getattr(teacher, "full_name", None)
                        ],
                        "students": students,
                        "active_student_count": len(students),
                    }
                )
            return overview

    def search_classes(self, query: str) -> List[Class]:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            return repo.search_classes(query)

    def update_class(
        self,
        class_id: int,
        name: Any = UNSET,
        course: Any = UNSET,
        start_date: Any = UNSET,
        end_date: Any = UNSET,
        capacity: Any = UNSET,
        status: Any = UNSET,
        fee: Any = UNSET,
        course_fee: Any = UNSET,
        duration_months: Any = UNSET,
        planned_sessions: Any = UNSET,
        sessions_per_week: Any = UNSET,
    ) -> Class:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            class_obj = repo.get_by_id(class_id)
            class_obj = self._require_active_class(class_obj, class_id)

            changes = []
            fee_changed = False

            if name is not UNSET:
                new_val = self._validate_name(name)
                old_val = class_obj.name
                if old_val != new_val:
                    changes.append(f"name: '{old_val}' -> '{new_val}'")
                class_obj.name = new_val

            if course is not UNSET:
                new_val = self._normalize_text(course)
                old_val = class_obj.course or "(none)"
                if old_val != (new_val or "(none)"):
                    changes.append(f"course: '{old_val}' -> '{new_val or '(none)'}'")
                class_obj.course = new_val

            candidate_start_date = class_obj.start_date if start_date is UNSET else start_date
            candidate_course_fee = class_obj.course_fee
            if course_fee is not UNSET:
                candidate_course_fee = course_fee
            elif fee is not UNSET:
                candidate_course_fee = fee
            candidate_duration = class_obj.duration_months if duration_months is UNSET else duration_months
            candidate_planned = class_obj.planned_sessions if planned_sessions is UNSET else planned_sessions
            candidate_weekly = class_obj.sessions_per_week if sessions_per_week is UNSET else sessions_per_week

            if fee is not UNSET and course_fee is not UNSET and fee != course_fee:
                raise ClassValidationError("Legacy fee and course fee cannot disagree.")

            course_contract_touched = any(
                value is not UNSET
                for value in (course_fee, duration_months, planned_sessions, sessions_per_week)
            )
            require_complete_contract = course_contract_touched or any(
                value is not None
                for value in (candidate_duration, candidate_planned, candidate_weekly)
            )
            self._validate_course_contract(
                start_date=candidate_start_date,
                course_fee=candidate_course_fee,
                duration_months=candidate_duration,
                planned_sessions=candidate_planned,
                sessions_per_week=candidate_weekly,
                require_complete=require_complete_contract,
            )

            if start_date is not UNSET:
                old = class_obj.start_date.strftime("%d/%m/%Y") if class_obj.start_date else "(none)"
                new = start_date.strftime("%d/%m/%Y") if start_date else "(none)"
                if old != new:
                    changes.append(f"start_date: '{old}' -> '{new}'")
                class_obj.start_date = start_date

            if end_date is not UNSET:
                old = class_obj.end_date.strftime("%d/%m/%Y") if class_obj.end_date else "(none)"
                new = end_date.strftime("%d/%m/%Y") if end_date else "(none)"
                if old != new:
                    changes.append(f"end_date: '{old}' -> '{new}'")
                class_obj.end_date = end_date

            if capacity is not UNSET:
                old = class_obj.capacity if class_obj.capacity is not None else "(none)"
                new = capacity if capacity is not None else "(none)"
                if str(old) != str(new):
                    changes.append(f"capacity: '{old}' -> '{new}'")
                class_obj.capacity = capacity

            if status is not UNSET:
                new_val = self._normalize_text(status) or "ACTIVE"
                old_val = class_obj.status
                if old_val != new_val:
                    changes.append(f"status: '{old_val}' -> '{new_val}'")
                class_obj.status = new_val

            if course_fee is not UNSET or fee is not UNSET:
                new_val = candidate_course_fee
                old_fee = class_obj.course_fee
                old_val = old_fee if old_fee is not None else "(none)"
                if str(old_val) != str(new_val if new_val is not None else "(none)"):
                    changes.append(
                        f"course_fee: '{old_val}' -> "
                        f"'{new_val if new_val is not None else '(none)'}'"
                    )
                    fee_changed = True
                class_obj.course_fee = new_val
                class_obj.fee = new_val

            if duration_months is not UNSET:
                if class_obj.duration_months != duration_months:
                    changes.append(
                        f"duration_months: '{class_obj.duration_months}' -> '{duration_months}'"
                    )
                class_obj.duration_months = duration_months

            if planned_sessions is not UNSET:
                if class_obj.planned_sessions != planned_sessions:
                    changes.append(
                        f"planned_sessions: '{class_obj.planned_sessions}' -> '{planned_sessions}'"
                    )
                class_obj.planned_sessions = planned_sessions

            if sessions_per_week is not UNSET:
                if class_obj.sessions_per_week != sessions_per_week:
                    changes.append(
                        f"sessions_per_week: '{class_obj.sessions_per_week}' -> '{sessions_per_week}'"
                    )
                class_obj.sessions_per_week = sessions_per_week

            if not changes:
                return class_obj

            if fee_changed:
                self._record_fee_version_if_supported(
                    repo,
                    class_obj.id,
                    effective_from=get_clock().today(),
                    fee=class_obj.fee,
                    source="CLASS_FEE_CHANGE",
                )

            record_for_active_write(
                session, module="class", action="UPDATE",
                entity_type="Class", entity_id=class_obj.id, entity_object=class_obj,
                summary_args={"class_id": class_obj.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(class_obj)

            if self._timeline_service:
                self._timeline_service.log_event(
                    class_id=class_obj.id,
                    event_type=ClassTimelineEventType.CLASS_UPDATED,
                    title="Class Updated",
                    description="Updated: " + "; ".join(changes),
                    metadata={"changes": changes},
                )
            self._publish(ClassUpdated(
                class_id=class_obj.id,
                class_name=class_obj.name,
                changes=changes,
            ))
            return class_obj

    def _archive_finance_impact(self, session: Session, class_id: int) -> dict:
        """Simulate withdrawal without modifying persistent Enrollment rows."""
        from centermanager.services.enrollment_service import EnrollmentService
        from centermanager.services.outstanding_service import OutstandingService

        enrollments = self._repository_provider.enrollments(session).get_active_by_class(class_id)
        if any(row.has_open_freeze for row in enrollments):
            raise ClassValidationError(
                "Open tuition freezes must be resolved before archive. No changes made."
            )
        sessions = self._repository_provider.sessions(session).get_by_class(class_id)
        outstanding = OutstandingService(
            self._session_factory, repository_provider=self._repository_provider
        )
        today = get_clock().today()
        before = Decimal("0")
        after = Decimal("0")
        owed_before = owed_after = Decimal("0")
        credit_before = credit_after = Decimal("0")
        changes = []
        for row in enrollments:
            current = outstanding._calculate_from_enrollment(session, row, as_of_date=today)
            # Avoid attaching a dirty ORM instance to the live Session.
            class WithdrawalProjection:
                def __init__(self, source, boundary, withdrawal_date):
                    self._source = source
                    self.status = "WITHDRAWN"
                    self.end_date = withdrawal_date
                    self.withdrawn_from_session = boundary

                def __getattr__(self, name):
                    return getattr(self._source, name)

            simulated = WithdrawalProjection(
                row,
                EnrollmentService._resolve_withdrawn_from_session(row, sessions),
                today,
            )
            projected = outstanding._calculate_from_enrollment(
                session, simulated, as_of_date=today
            )
            if current is None or projected is None:
                raise ClassValidationError("Cannot verify tuition for every active enrollment.")
            old_balance = Decimal(str(current.outstanding))
            new_balance = Decimal(str(projected.outstanding))
            before += old_balance
            after += new_balance
            owed_before += max(old_balance, Decimal("0"))
            owed_after += max(new_balance, Decimal("0"))
            credit_before += max(-old_balance, Decimal("0"))
            credit_after += max(-new_balance, Decimal("0"))
            changes.append({
                "enrollment_id": row.id,
                "student_name": current.student_name,
                "before": str(old_balance),
                "after": str(new_balance),
                "owed_before": str(max(old_balance, Decimal("0"))),
                "owed_after": str(max(new_balance, Decimal("0"))),
                "credit_before": str(max(-old_balance, Decimal("0"))),
                "credit_after": str(max(-new_balance, Decimal("0"))),
                "boundary": simulated.withdrawn_from_session,
            })
        return {
            "outstanding_before": str(before),
            "outstanding_after": str(after),
            "outstanding_change": str(after - before),
            "owed_before": str(owed_before),
            "owed_after": str(owed_after),
            "credit_before": str(credit_before),
            "credit_after": str(credit_after),
            "enrollment_finance_changes": changes,
        }

    def preview_archive_class(self, class_id: int) -> dict:
        """Read-only dependency summary used before a destructive lifecycle change."""
        with self._session_factory() as session:
            class_obj = self._repository_provider.classes(session).get_by_id(class_id)
            if class_obj is None:
                raise ClassNotFoundError(f"Class {class_id} not found.")
            if class_obj.deleted_at is not None:
                raise ClassAlreadyDeletedError(f"Class {class_id} already archived.")
            return {**self._archive_snapshot(session, class_id), **self._archive_finance_impact(session, class_id)}

    def archive_class(self, class_id: int, *, expected_finance_impact: Optional[dict] = None) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            repo.lock_ledger(get_clock().today())
            class_obj = repo.get_by_id(class_id)
            if class_obj is None:
                raise ClassNotFoundError(f"Class {class_id} not found.")
            if class_obj.deleted_at is not None:
                raise ClassAlreadyDeletedError(f"Class {class_id} already archived.")
            snapshot = self._archive_snapshot(session, class_id)
            if expected_finance_impact is not None:
                latest_impact = self._archive_finance_impact(session, class_id)
                if latest_impact != expected_finance_impact:
                    raise ClassValidationError(
                        "Class tuition changed since the preview. Review the updated amounts before archiving."
                    )
            # One database transaction: all active enrollments become WITHDRAWN
            # before the class is archived. Reject the entire archive if any
            # active tuition freeze needs a separate operator decision.
            from centermanager.services.enrollment_service import EnrollmentService
            active_enrollments = self._repository_provider.enrollments(session).get_active_by_class(class_id)
            if any(enrollment.has_open_freeze for enrollment in active_enrollments):
                raise ClassValidationError(
                    "Cannot archive a class with open tuition freezes. "
                    "Resolve the freezes first; no class or enrollment was changed."
                )
            all_sessions = self._repository_provider.sessions(session).get_by_class(class_id)
            withdrawal_date = get_clock().today()
            for enrollment in active_enrollments:
                enrollment.withdrawn_from_session = EnrollmentService._resolve_withdrawn_from_session(
                    enrollment, all_sessions
                )
                enrollment.status = "WITHDRAWN"
                enrollment.end_date = withdrawal_date
            class_obj.deleted_at = self._utc_now()
            record_for_active_write(
                session, module="class", action="ARCHIVE",
                entity_type="Class", entity_id=class_obj.id, entity_object=class_obj,
                summary_args={"class_id": class_obj.id, "changed_count": len(active_enrollments)},
            )
            session.commit()
            mirror_after_successful_commit(session)

            if self._timeline_service:
                self._timeline_service.log_event(
                    class_id=class_obj.id,
                    event_type=ClassTimelineEventType.CLASS_ARCHIVED,
                    title="Class Archived",
                    description=(
                        f"{class_obj.name} was archived. Historical teacher assignments, "
                        "sessions and attendance remain preserved. All ACTIVE enrollments "
                        "were withdrawn at the archive boundary; tuition balances remain payable."
                    ),
                    metadata={"dependency_snapshot": snapshot, "auto_withdrawn_count": len(active_enrollments), "withdrawal_reason": "CLASS_ARCHIVED"},
                )

            self._publish(ClassArchived(
                class_id=class_obj.id,
                class_name=class_obj.name,
            ))

    def restore_class(self, class_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.classes(session)
            class_obj = repo.get_by_id(class_id)
            if class_obj is None:
                raise ClassNotFoundError(f"Class {class_id} not found.")
            if class_obj.deleted_at is None:
                raise ClassNotDeletedError(f"Class {class_id} is not archived.")
            class_obj.deleted_at = None
            record_for_active_write(
                session, module="class", action="RESTORE",
                entity_type="Class", entity_id=class_obj.id, entity_object=class_obj,
                summary_args={"class_id": class_obj.id},
            )
            session.commit()
            mirror_after_successful_commit(session)

            if self._timeline_service:
                self._timeline_service.log_event(
                    class_id=class_obj.id,
                    event_type=ClassTimelineEventType.CLASS_RESTORED,
                    title="Class Restored",
                    description=f"{class_obj.name} was restored.",
                )

            self._publish(ClassRestored(
                class_id=class_obj.id,
                class_name=class_obj.name,
            ))

    def list_active_teachers(self) -> List[Teacher]:
        """Return active teachers for class assignment UI."""
        with self._session_factory() as session:
            return self._repository_provider.teachers(session).list_active()

    def list_active_students(self) -> List[Student]:
        """Return active students for class enrollment UI."""
        with self._session_factory() as session:
            return self._repository_provider.students(session).list_active()

    def get_active_enrollment(self, class_id: int, student_id: int) -> Optional[Enrollment]:
        """Return the student's active Enrollment for a class, if any."""
        with self._session_factory() as session:
            return self._repository_provider.enrollments(session).get_active(
                student_id,
                class_id,
            )

    def get_student_enrollments(self, student_id: int) -> List[Enrollment]:
        """Return Enrollment history for Class UI lifecycle dialogs."""
        with self._session_factory() as session:
            return self._repository_provider.enrollments(session).get_by_student(student_id)

    # ===== Enrollment =====

    def preview_enrollment_pricing(self, class_id: int, **pricing_kwargs) -> dict:
        """Expose the canonical Enrollment pricing/range preview to Class UI."""
        from centermanager.services.enrollment_service import EnrollmentService

        return EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        ).preview_enrollment_pricing(class_id, **pricing_kwargs)

    def find_legacy_enrollment_duplicates(self, class_id: int):
        """Return conservative legacy duplicate candidates for this class."""
        from centermanager.services.enrollment_reconciliation_service import (
            EnrollmentReconciliationService,
        )

        return EnrollmentReconciliationService(
            self._session_factory,
            self._repository_provider,
            event_bus=self._event_bus,
        ).find_candidates(class_id)

    def reconcile_legacy_enrollment_duplicate(
        self,
        class_id: int,
        duplicate_enrollment_id: int,
        canonical_enrollment_id: int,
        *,
        reason: str,
    ):
        """Reconcile a reviewed accidental duplicate into its active contract."""
        from centermanager.services.enrollment_reconciliation_service import (
            EnrollmentReconciliationService,
        )

        with self._session_factory() as session:
            duplicate = self._repository_provider.enrollments(session).get_by_id(
                duplicate_enrollment_id
            )
            canonical = self._repository_provider.enrollments(session).get_by_id(
                canonical_enrollment_id
            )
            if (
                duplicate is None
                or canonical is None
                or duplicate.class_id != class_id
                or canonical.class_id != class_id
            ):
                raise ClassNotFoundError(
                    "Enrollment reconciliation does not belong to this class."
                )

        return EnrollmentReconciliationService(
            self._session_factory,
            self._repository_provider,
            event_bus=self._event_bus,
        ).reconcile(
            duplicate_enrollment_id,
            canonical_enrollment_id,
            reason=reason,
        )

    def mark_legacy_enrollment_legitimate(
        self,
        class_id: int,
        enrollment_id: int,
        *,
        reason: str,
    ) -> None:
        """Record operator confirmation that a suspected duplicate is legitimate."""
        from centermanager.services.enrollment_reconciliation_service import (
            EnrollmentReconciliationService,
        )

        with self._session_factory() as session:
            enrollment = self._repository_provider.enrollments(session).get_by_id(
                enrollment_id
            )
            if enrollment is None or enrollment.class_id != class_id:
                raise ClassNotFoundError(
                    "Enrollment reconciliation does not belong to this class."
                )

        EnrollmentReconciliationService(
            self._session_factory,
            self._repository_provider,
            event_bus=self._event_bus,
        ).mark_legitimate(enrollment_id, reason=reason)

    def get_latest_restorable_enrollment(
        self,
        class_id: int,
        student_id: int,
    ) -> Optional[Enrollment]:
        """Return the latest withdrawn Enrollment that can be restored."""
        from centermanager.services.enrollment_service import EnrollmentService

        return EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        ).get_latest_restorable(student_id, class_id)

    def preview_restore_student(self, class_id: int, student_id: int, enrollment_id: int) -> dict:
        """The sessions that restoring this Enrollment waives, for the confirmation."""
        from centermanager.services.enrollment_service import EnrollmentService

        with self._session_factory() as session:
            candidate = self._repository_provider.enrollments(session).get_by_id(enrollment_id)
            if (
                candidate is None
                or candidate.student_id != student_id
                or candidate.class_id != class_id
            ):
                raise ClassNotFoundError("Enrollment does not belong to this student/class.")
        return EnrollmentService(
            self._session_factory,
            repository_provider=self._repository_provider,
        ).preview_restore(enrollment_id)

    def restore_student(
        self,
        class_id: int,
        student_id: int,
        enrollment_id: int,
        *,
        reason: str,
    ) -> Enrollment:
        """Restore a mistakenly withdrawn Enrollment without creating a new contract."""
        from centermanager.services.enrollment_service import EnrollmentService

        with self._session_factory() as session:
            candidate = self._repository_provider.enrollments(session).get_by_id(enrollment_id)
            if (
                candidate is None
                or candidate.student_id != student_id
                or candidate.class_id != class_id
            ):
                raise ClassNotFoundError("Enrollment does not belong to this student/class.")

        enrollment = EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        ).restore(enrollment_id, reason=reason)

        if self._timeline_service:
            with self._session_factory() as session:
                student = self._repository_provider.students(session).get_by_id(student_id)
            self._timeline_service.log_event(
                class_id=class_id,
                event_type=ClassTimelineEventType.STUDENT_ENROLLED,
                title="Enrollment Restored",
                description=f"{student.full_name if student else 'Student'} restored to class.",
                metadata={
                    "student_id": student_id,
                    "enrollment_id": enrollment_id,
                    "reason": reason,
                    "action": "RESTORED",
                },
            )
        return enrollment

    def preview_renewals(self, class_id: int, **terms) -> List[dict]:
        """What renewing each open contract of the class would do; see EnrollmentService."""
        from centermanager.services.enrollment_service import EnrollmentService

        return EnrollmentService(
            self._session_factory, repository_provider=self._repository_provider
        ).preview_renewals(class_id, **terms)

    def get_contract_alerts(self, class_ids: List[int]) -> dict:
        """Students close to the end of their contract, by class; see EnrollmentService."""
        from centermanager.services.enrollment_service import EnrollmentService

        return EnrollmentService(
            self._session_factory, repository_provider=self._repository_provider
        ).get_contract_alerts(class_ids)

    def renew_student(self, class_id: int, enrollment_id: int, **terms) -> Enrollment:
        """Complete a contract that ran out and open the next one (BUG-042)."""
        from centermanager.services.enrollment_service import EnrollmentService

        with self._session_factory() as session:
            old = self._repository_provider.enrollments(session).get_by_id(enrollment_id)
            if old is None or old.class_id != class_id:
                raise ClassNotFoundError("Enrollment does not belong to this class.")
        enrollment = EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        ).renew(enrollment_id, **terms)
        if self._timeline_service:
            with self._session_factory() as session:
                student = self._repository_provider.students(session).get_by_id(enrollment.student_id)
            self._timeline_service.log_event(
                class_id=class_id,
                event_type=ClassTimelineEventType.STUDENT_ENROLLED,
                title="Gia hạn hợp đồng",
                description=(
                    f"{student.full_name if student else 'Học sinh'}: buổi "
                    f"{enrollment.enrolled_from_session}–{enrollment.enrolled_until_session}."
                ),
                metadata={
                    "student_id": enrollment.student_id, "enrollment_id": enrollment.id,
                    "previous_enrollment_id": enrollment_id, "action": "RENEWED",
                },
            )
        return enrollment

    def enroll_student(
        self,
        class_id: int,
        student_id: int,
        **enrollment_kwargs,
    ) -> Enrollment:
        """Compatibility facade. EnrollmentService owns the canonical lifecycle."""
        from centermanager.services.enrollment_service import (
            EnrollmentService, EnrollmentAlreadyActiveError, EnrollmentCapacityError
        )
        try:
            enrollment = EnrollmentService(
                self._session_factory,
                event_bus=self._event_bus,
                repository_provider=self._repository_provider,
            ).enroll(student_id, class_id, **enrollment_kwargs)
        except EnrollmentAlreadyActiveError as exc:
            raise StudentAlreadyEnrolledError(str(exc)) from exc
        except EnrollmentCapacityError as exc:
            raise ClassFullError(str(exc)) from exc

        if self._timeline_service:
            with self._session_factory() as session:
                student = self._repository_provider.students(session).get_by_id(student_id)
            self._timeline_service.log_event(
                class_id=class_id,
                event_type=ClassTimelineEventType.STUDENT_ENROLLED,
                title="Student Enrolled",
                description=f"{student.full_name if student else 'Student'} enrolled in class.",
                metadata={"student_id": student_id},
            )
        return enrollment

    def withdraw_student(
        self,
        class_id: int,
        student_id: int,
        *,
        reason: Optional[str] = None,
    ) -> None:
        """Withdraw a student while preserving the Enrollment financial contract."""
        from centermanager.services.enrollment_service import EnrollmentService, EnrollmentNotFoundError
        service = EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        )
        with self._session_factory() as session:
            enrollment = self._repository_provider.enrollments(session).get_active(student_id, class_id)
            if enrollment is None:
                raise ClassNotFoundError("Active enrollment not found.")
            enrollment_id = enrollment.id
        try:
            if reason is None:
                withdrawn = service.withdraw(enrollment_id)
            else:
                withdrawn = service.withdraw(enrollment_id, reason=reason)
        except EnrollmentNotFoundError as exc:
            raise ClassNotFoundError("Enrollment not found.") from exc

        if self._timeline_service:
            self._timeline_service.log_event(
                class_id=class_id,
                event_type=ClassTimelineEventType.STUDENT_REMOVED,
                title="Student Withdrawn",
                description="Student withdrawn from class.",
                metadata={
                    "student_id": student_id,
                    "enrollment_id": enrollment_id,
                    "reason": reason or "Withdrawn from class",
                    "withdrawn_from_session": getattr(
                        withdrawn, "withdrawn_from_session", None
                    ),
                    "action": "WITHDRAWN",
                },
            )

    def remove_student(
        self,
        class_id: int,
        student_id: int,
        *,
        reason: Optional[str] = None,
    ) -> None:
        """Compatibility alias for legacy callers; use withdraw_student()."""
        return self.withdraw_student(class_id, student_id, reason=reason)

    def get_enrolled_students(self, class_id: int) -> List[Student]:
        with self._session_factory() as session:
            enroll_repo = self._repository_provider.enrollments(session)
            enrollments = enroll_repo.get_by_class_with_student(class_id)
            return [e.student for e in enrollments if e.student and e.status == "ACTIVE"]

    # ===== Teacher Assignment (using existing TeacherAssignmentService) =====

    def assign_teacher(self, class_id: int, teacher_id: int) -> TeacherAssignment:
        from centermanager.services.teacher_assignment_service import TeacherAssignmentService
        from centermanager.services.teacher_timeline_service import TeacherTimelineService

        timeline_service = TeacherTimelineService(self._session_factory)
        assignment_service = TeacherAssignmentService(
            self._session_factory,
            timeline_service,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        )

        assignment = assignment_service.assign_teacher_to_class(teacher_id, class_id)

        if self._timeline_service:
            with self._session_factory() as session:
                teacher = self._repository_provider.teachers(session).get_by_id(teacher_id)
                teacher_name = teacher.full_name if teacher else f"Teacher #{teacher_id}"

            self._timeline_service.log_event(
                class_id=class_id,
                event_type=ClassTimelineEventType.TEACHER_ASSIGNED,
                title="Teacher Assigned",
                description=f"{teacher_name} assigned to class.",
                metadata={"teacher_id": teacher_id},
            )
        return assignment

    def remove_teacher(self, class_id: int, teacher_id: int) -> None:
        from centermanager.services.teacher_assignment_service import TeacherAssignmentService
        from centermanager.services.teacher_timeline_service import TeacherTimelineService

        timeline_service = TeacherTimelineService(self._session_factory)
        assignment_service = TeacherAssignmentService(
            self._session_factory,
            timeline_service,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        )

        with self._session_factory() as session:
            teacher = self._repository_provider.teachers(session).get_by_id(teacher_id)
            teacher_name = teacher.full_name if teacher else f"Teacher #{teacher_id}"

        assignment_service.unassign_teacher_from_class(teacher_id, class_id)

        if self._timeline_service:
            self._timeline_service.log_event(
                class_id=class_id,
                event_type=ClassTimelineEventType.TEACHER_REMOVED,
                title="Teacher Removed",
                description=f"{teacher_name} removed from class.",
                metadata={"teacher_id": teacher_id},
            )

    def get_assigned_teachers(self, class_id: int) -> List[Teacher]:
        with self._session_factory() as session:
            class_obj = self._repository_provider.classes(session).get_by_id_with_relations(class_id)
            if class_obj is None or class_obj.deleted_at is not None:
                raise ClassNotFoundError(f"Class {class_id} not found or deleted.")
            return class_obj.teachers