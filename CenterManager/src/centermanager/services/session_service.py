# -*- coding: utf-8 -*-
"""
SessionService - business logic for Session entity (Academic Aggregate Root).
"""
from datetime import date, time
from typing import Dict, List, Optional

from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.models.session import EARLIEST_ACTUAL_DATE, Session, SessionStatus
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.events.class_events import ClassSessionChanged
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.audit_service import AuditService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.services.unset import UNSET
from centermanager.core.permission_guard import require_permission

class SessionServiceError(Exception):
    pass


class SessionNotFoundError(SessionServiceError):
    pass


class SessionValidationError(SessionServiceError):
    pass


class SessionService:
    def __init__(
        self,
        session_factory: sessionmaker,
        event_bus: Optional[EventDispatcherProtocol] = None,
        repository_provider: Optional[RepositoryProvider] = None,
    ) -> None:
        self._session_factory = session_factory
        self._event_bus = event_bus
        self._repository_provider = repository_provider or create_default_repository_provider()

    def _publish_class_session_changed(self, session_obj: Session, action: str) -> None:
        if self._event_bus is not None:
            self._event_bus.publish(ClassSessionChanged(
                class_id=session_obj.class_id,
                session_id=session_obj.id,
                action=action,
            ))

    # ----- Helpers -----

    def _normalize_text(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None

    def _validate_title(self, title: Optional[str]) -> str:
        norm = self._normalize_text(title)
        if not norm:
            raise SessionValidationError("Title is required.")
        return norm

    def _validate_date(self, date_val: Optional[date]) -> date:
        if date_val is None:
            raise SessionValidationError("Lesson date is required.")
        return date_val

    def _validate_time(self, start_time: Optional[time], end_time: Optional[time]) -> tuple:
        if start_time is None or end_time is None:
            raise SessionValidationError("Start time and end time are required.")
        if start_time >= end_time:
            raise SessionValidationError("Start time must be before end time.")
        return start_time, end_time

    def _validate_status(self, status: str) -> str:
        valid = SessionStatus.choices()
        if status not in valid:
            raise SessionValidationError(f"Status must be one of: {', '.join(valid)}")
        return status

    @staticmethod
    def _require_day_reached(scheduled_date: date) -> None:
        if scheduled_date > get_clock().today():
            raise SessionValidationError(
                f"Buổi học có lịch ngày {scheduled_date:%d/%m/%Y} chưa tới nên chưa thể hoàn "
                "thành. Nếu đã dạy sớm hơn, hãy dời ngày theo lịch trước."
            )

    @staticmethod
    def _validate_actual_date(actual_date: date) -> date:
        if actual_date > get_clock().today():
            raise SessionValidationError("Ngày dạy thực tế không được ở tương lai.")
        if actual_date < EARLIEST_ACTUAL_DATE:
            raise SessionValidationError(
                f"Ngày dạy thực tế không được trước {EARLIEST_ACTUAL_DATE:%d/%m/%Y}."
            )
        return actual_date

    @staticmethod
    def _refuse_actual_date(actual_date: Optional[date]) -> None:
        if actual_date is not None:
            raise SessionValidationError(
                "Chỉ buổi đã hoàn thành (Completed) mới có ngày dạy thực tế."
            )

    def _taught_on(self, scheduled_date: date, actual_date: Optional[date]) -> date:
        """The actual date to store when a session becomes Completed (BUG-039)."""
        self._require_day_reached(scheduled_date)
        return self._validate_actual_date(actual_date or scheduled_date)

    def _lock_class(self, db_session, class_id: int) -> None:
        """Keep the status of sessions still while enrollments of the class are priced."""
        self._repository_provider.enrollments(db_session).lock_scope(class_ids=[class_id])

    def _lock_sheet(self, db_session, session_id: int) -> None:
        """Wait for a sheet being saved right now, so that its students count as marked."""
        self._repository_provider.attendance(db_session).lock_sheet(session_id)

    def _enrollment_service(self):
        from centermanager.services.enrollment_service import EnrollmentService

        return EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        )

    def _cancel(self, db_session, session_obj: Session) -> list:
        """Cancel for good and move the contracts that covered the session (BUG-028)."""
        session_obj.status = SessionStatus.CANCELLED.value
        return self._enrollment_service().follow_cancelled_session(
            db_session, session_obj.class_id, session_obj.session_number
        )

    def _record_missing_attendance(self, db_session, session_obj: Session) -> None:
        """Log a session completed before every student was marked (D-021, FEAT-006).

        Part of the transaction that completes the session. Marking the students
        later keeps the entry. It holds no names.
        """
        attendance = self._repository_provider.attendance(db_session)
        missing = len(AttendanceService.students_without_record(
            self._repository_provider.enrollments(db_session).get_by_class_with_student(
                session_obj.class_id
            ),
            session_obj,
            {item.student_id for item in attendance.list_for_session_ids([session_obj.id])},
        ))
        if not missing:
            return
        class_name = self._repository_provider.classes(db_session).get_by_id(
            session_obj.class_id
        ).name
        AuditService(self._session_factory, self._repository_provider).record_in_session(
            db_session,
            action="SESSION_COMPLETED_WITHOUT_ATTENDANCE",
            module="session",
            target_type="session",
            target_id=session_obj.id,
            target_name=f"{class_name} · #{session_obj.session_number}",
            details={
                "session_id": session_obj.id,
                "session_number": session_obj.session_number,
                "class_id": session_obj.class_id,
                "class_name": class_name,
                "missing_attendance": missing,
            },
            summary=(
                f"Session#{session_obj.id} completed: "
                f"{missing} student(s) without attendance"
            ),
        )

    def _publish_moved_enrollments(self, enrollments: list) -> None:
        for enrollment in enrollments:
            self._enrollment_service()._publish_change(enrollment, "RANGE_MOVED", enrollment.status)

    def _require_active_class(self, db_session, class_id: int):
        class_obj = self._repository_provider.classes(db_session).get_by_id(class_id)
        if class_obj is None:
            raise SessionValidationError(f"Class with id {class_id} not found.")
        if class_obj.deleted_at is not None:
            raise SessionValidationError(
                f"Archived class {class_id} cannot change sessions until restored."
            )
        return class_obj

    # ----- CRUD -----

    @require_permission("lesson.create")
    def create_session(
        self,
        class_id: int,
        title: str,
        scheduled_date: date,
        start_time: Optional[time] = None,
        end_time: Optional[time] = None,
        lesson_topic: Optional[str] = None,
        status: str = SessionStatus.SCHEDULED.value,
        actual_date: Optional[date] = None,
        teacher_id: Optional[int] = None,
        note: Optional[str] = None,
    ) -> Session:
        norm_title = self._validate_title(title)
        norm_topic = self._normalize_text(lesson_topic)
        norm_note = self._normalize_text(note)
        scheduled_date = self._validate_date(scheduled_date)
        start_time, end_time = self._validate_time(start_time, end_time) if start_time and end_time else (None, None)
        status = self._validate_status(status)

        cancelled = status == SessionStatus.CANCELLED.value
        completed = status == SessionStatus.COMPLETED.value
        if completed:
            actual_date = self._taught_on(scheduled_date, actual_date)
        else:
            self._refuse_actual_date(actual_date)
        with self._session_factory() as db_session:
            if cancelled or completed:
                self._lock_class(db_session, class_id)
            self._require_active_class(db_session, class_id)

            # The number is read and saved in one transaction, under the lock.
            repo = self._repository_provider.sessions(db_session)
            repo.lock_session_numbers(class_id)
            session_number = (repo.get_latest_session_number(class_id) or 0) + 1
            session_obj = Session(
                class_id=class_id,
                session_number=session_number,
                title=norm_title,
                lesson_topic=norm_topic,
                scheduled_date=scheduled_date,
                actual_date=actual_date,
                start_time=start_time,
                end_time=end_time,
                status=status,
                teacher_id=teacher_id,
                note=norm_note,
            )
            repo.add(session_obj)
            moved = self._cancel(db_session, session_obj) if cancelled else []
            if completed:
                self._record_missing_attendance(db_session, session_obj)
            record_for_active_write(
                db_session, module="session", action="CREATE",
                entity_type="TeachingSession", entity_id=session_obj.id, entity_object=session_obj,
                summary_args={"session_id": session_obj.id, "class_id": session_obj.class_id},
            )
            db_session.commit()
            mirror_after_successful_commit(db_session)
            repo.refresh(session_obj)

            timeline_service = ClassTimelineService(self._session_factory)
            timeline_service.log_event(
                class_id=class_id,
                event_type="SessionCreated",
                title=f"Session {session_number} Created",
                description=f"Title: {norm_title}, Date: {scheduled_date}",
                metadata={"session_id": session_obj.id}
            )
            self._publish_class_session_changed(session_obj, action="created")
            self._publish_moved_enrollments(moved)
            return session_obj

    @require_permission("lesson.view")
    def get_session(self, session_id: int) -> Session:
        with self._session_factory() as db_session:
            repo = self._repository_provider.sessions(db_session)
            session_obj = repo.get_by_id(session_id)
            if session_obj is None:
                raise SessionNotFoundError(f"Session {session_id} not found.")
            return session_obj

    @require_permission("lesson.view")
    def get_sessions_for_class(self, class_id: int) -> List[Session]:
        with self._session_factory() as db_session:
            repo = self._repository_provider.sessions(db_session)
            return repo.get_by_class_ordered_desc(class_id)

    @require_permission("lesson.view")
    def get_sessions_for_classes(self, class_ids: List[int]) -> Dict[int, List[Session]]:
        """Sessions of every given class, latest session number first, keyed by class id."""
        result: Dict[int, List[Session]] = {class_id: [] for class_id in class_ids}
        if not result:
            return result
        with self._session_factory() as db_session:
            for lesson in self._repository_provider.sessions(db_session).list_by_classes(class_ids):
                result[lesson.class_id].append(lesson)
        return result

    @require_permission("lesson.update")
    def complete_scheduled_session(self, session_id: int) -> Session:
        """Explicit completion after Attendance save; never auto-complete on Save.

        Recheck the persisted lifecycle inside the same WRITE transaction so a
        stale dialog cannot complete a cancelled, postponed or edited session.
        The existing mutation journal, permission guard and event publication
        contracts remain owned by SessionService.
        """
        with self._session_factory() as db_session:
            repo = self._repository_provider.sessions(db_session)
            self._lock_class(db_session, repo.get_class_id(session_id))
            self._lock_sheet(db_session, session_id)
            session_obj = repo.get_by_id(session_id)
            if session_obj is None:
                raise SessionNotFoundError(f"Session {session_id} not found.")
            self._require_active_class(db_session, session_obj.class_id)
            if session_obj.status != SessionStatus.SCHEDULED.value:
                raise SessionValidationError(
                    "The session is no longer Scheduled. Refresh before completing."
                )
            # What the row held before it was taught means nothing, so it is replaced.
            session_obj.actual_date = self._taught_on(session_obj.scheduled_date, None)
            session_obj.status = SessionStatus.COMPLETED.value
            self._record_missing_attendance(db_session, session_obj)
            record_for_active_write(
                db_session, module="session", action="UPDATE",
                entity_type="TeachingSession", entity_id=session_obj.id,
                entity_object=session_obj,
                summary_args={"session_id": session_obj.id, "class_id": session_obj.class_id},
            )
            db_session.commit()
            mirror_after_successful_commit(db_session)
            repo.refresh(session_obj)

            timeline_service = ClassTimelineService(self._session_factory)
            timeline_service.log_event(
                class_id=session_obj.class_id,
                event_type="SessionUpdated",
                title=f"Session {session_obj.session_number} Updated",
                description="status: 'Scheduled' -> 'Completed'",
                metadata={"session_id": session_obj.id},
            )
            self._publish_class_session_changed(session_obj, action="updated")
            return session_obj

    @require_permission("lesson.update")
    def update_session(
        self,
        session_id: int,
        title: Optional[str] = None,
        lesson_topic: Optional[str] = UNSET,
        scheduled_date: Optional[date] = None,
        start_time: Optional[time] = None,
        end_time: Optional[time] = None,
        actual_date: Optional[date] = None,
        status: Optional[str] = None,
        teacher_id: Optional[int] = None,
        note: Optional[str] = UNSET,
    ) -> Session:
        """Change what is passed; None empties the topic or the note (BUG-031).

        ``actual_date`` belongs to a Completed session only. Completing one without it
        stores the scheduled date (BUG-039).
        """
        with self._session_factory() as db_session:
            repo = self._repository_provider.sessions(db_session)
            if status is not None:
                self._lock_class(db_session, repo.get_class_id(session_id))
            if status == SessionStatus.COMPLETED.value:
                self._lock_sheet(db_session, session_id)
            session_obj = repo.get_by_id(session_id)
            if session_obj is None:
                raise SessionNotFoundError(f"Session {session_id} not found.")
            self._require_active_class(db_session, session_obj.class_id)

            changes = []
            moved = []
            completed = False
            rescheduled = False

            if title is not None:
                new_title = self._validate_title(title)
                if session_obj.title != new_title:
                    changes.append(f"title: '{session_obj.title}' -> '{new_title}'")
                session_obj.title = new_title

            if lesson_topic is not UNSET:
                new_topic = self._normalize_text(lesson_topic)
                old = session_obj.lesson_topic or "(none)"
                new = new_topic or "(none)"
                if old != new:
                    changes.append(f"topic: '{old}' -> '{new}'")
                session_obj.lesson_topic = new_topic

            if scheduled_date is not None:
                self._validate_date(scheduled_date)
                old = session_obj.scheduled_date.strftime("%d/%m/%Y")
                new = scheduled_date.strftime("%d/%m/%Y")
                if old != new:
                    changes.append(f"date: {old} -> {new}")
                    rescheduled = True
                session_obj.scheduled_date = scheduled_date

            if start_time is not None and end_time is not None:
                self._validate_time(start_time, end_time)
                old = f"{session_obj.start_time}-{session_obj.end_time}" if session_obj.start_time else "None"
                new = f"{start_time}-{end_time}"
                if old != new:
                    changes.append(f"time: {old} -> {new}")
                session_obj.start_time = start_time
                session_obj.end_time = end_time
            elif start_time is not None:
                if session_obj.start_time != start_time:
                    changes.append(f"start_time: {session_obj.start_time} -> {start_time}")
                session_obj.start_time = start_time
            elif end_time is not None:
                if session_obj.end_time != end_time:
                    changes.append(f"end_time: {session_obj.end_time} -> {end_time}")
                session_obj.end_time = end_time

            if status is not None:
                new_status = self._validate_status(status)
                if session_obj.status != new_status:
                    if session_obj.status == SessionStatus.CANCELLED.value:
                        raise SessionValidationError(
                            "Buổi đã hủy không mở lại được. Muốn dạy lại, hãy tạo buổi mới."
                        )
                    changes.append(f"status: '{session_obj.status}' -> '{new_status}'")
                    if new_status == SessionStatus.CANCELLED.value:
                        moved = self._cancel(db_session, session_obj)
                    session_obj.status = new_status
                    completed = new_status == SessionStatus.COMPLETED.value

            if completed:
                actual_date = self._taught_on(session_obj.scheduled_date, actual_date)
            elif session_obj.status != SessionStatus.COMPLETED.value:
                self._refuse_actual_date(actual_date)
            elif rescheduled:
                self._require_day_reached(session_obj.scheduled_date)
            if actual_date is not None and actual_date != session_obj.actual_date:
                self._validate_actual_date(actual_date)
                old = session_obj.actual_date.strftime("%d/%m/%Y") if session_obj.actual_date else "(none)"
                changes.append(f"actual_date: '{old}' -> '{actual_date:%d/%m/%Y}'")
                session_obj.actual_date = actual_date

            if teacher_id is not None:
                old = session_obj.teacher_id or "(none)"
                new = str(teacher_id) if teacher_id else "(none)"
                if old != new:
                    changes.append(f"teacher: {old} -> {new}")
                session_obj.teacher_id = teacher_id

            if note is not UNSET:
                new_note = self._normalize_text(note)
                old = session_obj.note or "(none)"
                new = new_note or "(none)"
                if old != new:
                    changes.append(f"note: '{old}' -> '{new}'")
                session_obj.note = new_note

            if not changes:
                return session_obj
            if completed:
                self._record_missing_attendance(db_session, session_obj)

            record_for_active_write(
                db_session, module="session", action="UPDATE",
                entity_type="TeachingSession", entity_id=session_obj.id, entity_object=session_obj,
                summary_args={"session_id": session_obj.id, "class_id": session_obj.class_id},
            )
            db_session.commit()
            mirror_after_successful_commit(db_session)
            repo.refresh(session_obj)

            timeline_service = ClassTimelineService(self._session_factory)
            timeline_service.log_event(
                class_id=session_obj.class_id,
                event_type="SessionUpdated",
                title=f"Session {session_obj.session_number} Updated",
                description="; ".join(changes),
                metadata={"session_id": session_obj.id}
            )
            self._publish_class_session_changed(session_obj, action="updated")
            self._publish_moved_enrollments(moved)
            return session_obj

    @require_permission("lesson.cancel")
    def cancel_session(self, session_id: int) -> Session:
        with self._session_factory() as db_session:
            repo = self._repository_provider.sessions(db_session)
            self._lock_class(db_session, repo.get_class_id(session_id))
            session_obj = repo.get_by_id(session_id)
            if session_obj is None:
                raise SessionNotFoundError(f"Session {session_id} not found.")
            self._require_active_class(db_session, session_obj.class_id)
            if session_obj.status == SessionStatus.CANCELLED.value:
                raise SessionValidationError("Session already cancelled.")
            moved = self._cancel(db_session, session_obj)
            record_for_active_write(
                db_session, module="session", action="CANCEL",
                entity_type="TeachingSession", entity_id=session_obj.id, entity_object=session_obj,
                summary_args={"session_id": session_obj.id, "class_id": session_obj.class_id},
            )
            db_session.commit()
            mirror_after_successful_commit(db_session)
            repo.refresh(session_obj)

            timeline_service = ClassTimelineService(self._session_factory)
            timeline_service.log_event(
                class_id=session_obj.class_id,
                event_type="SessionCancelled",
                title=f"Session {session_obj.session_number} Cancelled",
                description=f"Session '{session_obj.title}' was cancelled.",
                metadata={"session_id": session_obj.id}
            )
            self._publish_class_session_changed(session_obj, action="cancelled")
            self._publish_moved_enrollments(moved)
            return session_obj

    @require_permission("lesson.delete")
    def delete_session(self, session_id: int) -> None:
        with self._session_factory() as db_session:
            repo = self._repository_provider.sessions(db_session)
            session_obj = repo.get_by_id(session_id)
            if session_obj is None:
                raise SessionNotFoundError(f"Session {session_id} not found.")

            self._require_active_class(db_session, session_obj.class_id)
            class_id = session_obj.class_id
            deleted_session_id = session_obj.id

            repo.delete(session_obj)
            record_for_active_write(
                db_session, module="session", action="DELETE",
                entity_type="TeachingSession", entity_id=session_obj.id, entity_object=session_obj,
                summary_args={"session_id": session_obj.id, "class_id": session_obj.class_id},
            )
            db_session.commit()
            mirror_after_successful_commit(db_session)

            if self._event_bus is not None:
                self._event_bus.publish(ClassSessionChanged(
                    class_id=class_id,
                    session_id=deleted_session_id,
                    action="deleted",
                ))
