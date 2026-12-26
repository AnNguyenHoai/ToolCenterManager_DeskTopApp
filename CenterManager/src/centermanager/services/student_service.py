# -*- coding: utf-8 -*-
"""
StudentService - business logic for Student entity.
Now with ReportPolicy integration and event publishing.
"""
import logging
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import List, Optional, Any
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from centermanager.core.stored_files import (
    StoredFile,
    Upload,
    discard_file,
    open_stored_file,
    undo_upload_on_error,
)
from centermanager.models.student import Student
from centermanager.models.timeline_event import TimelineEventType
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.exceptions import (
    StudentNotFoundError,
    StudentValidationError,
    StudentAlreadyDeletedError,
    StudentNotDeletedError,
)
from centermanager.services.timeline_service import TimelineService
from centermanager.services.recovery_change_outbox import mirror_after_successful_commit
from centermanager.events.student_events import (
    StudentActivated,
    StudentArchived,
    StudentDeleted,
    StudentEnrollmentChanged,
    StudentUpdated,
)
from centermanager.services.unset import UNSET
from centermanager.events.dispatcher import EventDispatcherProtocol
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from centermanager.services.report_policy import ReportPolicy
    from centermanager.services.report_service import ReportService

logger = logging.getLogger(__name__)


class StudentService:
    """Application service for Student lifecycle operations."""

    def __init__(
        self,
        session_factory: sessionmaker,
        timeline_service: Optional[TimelineService] = None,
        report_policy: Optional["ReportPolicy"] = None,
        report_service: Optional["ReportService"] = None,
        event_bus: Optional[EventDispatcherProtocol] = None,
        repository_provider: Optional[RepositoryProvider] = None,
        *,
        attachments_root: Path,
    ) -> None:
        self._session_factory = session_factory
        self._attachments_root = Path(attachments_root)
        self._timeline_service = timeline_service
        self._report_policy = report_policy
        self._report_service = report_service
        self._event_bus = event_bus
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()

    def _utc_now(self) -> datetime:
        return datetime.now(timezone.utc).replace(tzinfo=None)

    def _normalize_text(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        stripped = value.strip()
        return stripped if stripped else None

    def _validate_full_name(self, full_name: Optional[str]) -> str:
        normalized = self._normalize_text(full_name)
        if not normalized:
            raise StudentValidationError("full_name is required and cannot be blank.")
        return normalized

    def _generate_student_code(self, repo) -> str:
        # Preserve compatibility for legacy callers that pass a Session directly.
        # The lookup still crosses the RepositoryProvider boundary; the service
        # never performs persistence/query operations on the Session itself.
        if isinstance(repo, Session):
            repo = self._repository_provider.students(repo)
        highest = repo.get_highest_hs_number()
        next_num = (highest or 0) + 1
        return f"HS{next_num:03d}"

    def _trigger_report_policy(self, student_id: int, event_type: str, event_data: Optional[dict] = None) -> None:
        if self._report_policy:
            triggers = self._report_policy.check_and_trigger(student_id, event_type, event_data)
            logger.debug(
                "Report policy evaluated for student %s: %s (generation deferred to publish lifecycle)",
                student_id,
                triggers,
            )

    @staticmethod
    def _record_recovery_change(session, student, action: str) -> None:
        from centermanager.services.recovery_change_outbox import record_for_active_write
        record_for_active_write(
            session, module="student", action=action,
            entity_type="Student", entity_id=student.id, entity_object=student,
            summary_args={"student_id": student.id} if student.id is not None else None,
        )

    def create_student(
        self,
        full_name: str,
        preferred_name: Optional[str] = None,
        date_of_birth: Optional[date] = None,
        gender: Optional[str] = None,
        status: Optional[str] = None,
        current_level: Optional[str] = None,
        enrollment_date: Optional[date] = None,
        notes: Optional[str] = None,
        student_code: Optional[str] = None,
    ) -> Student:
        normalized_full_name = self._validate_full_name(full_name)
        normalized_preferred = self._normalize_text(preferred_name)
        normalized_gender = self._normalize_text(gender)
        normalized_level = self._normalize_text(current_level)
        normalized_notes = self._normalize_text(notes)
        normalized_status = self._normalize_text(status) or "ACTIVE"

        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            try:
                if student_code is not None:
                    import re
                    supplied = str(student_code).strip().upper()
                    if not re.fullmatch(r"HS[0-9]+", supplied):
                        raise StudentValidationError("Student code must use HS followed by digits.")
                    repo.lock_student_codes()
                    if repo.get_by_code_including_deleted(supplied) is not None:
                        raise StudentValidationError(f"Student code {supplied} already exists.")
                    assigned_code = supplied
                else:
                    repo.lock_student_codes()
                    assigned_code = self._generate_student_code(repo)
                student = Student(
                    student_code=assigned_code,
                    full_name=normalized_full_name,
                    preferred_name=normalized_preferred,
                    date_of_birth=date_of_birth,
                    gender=normalized_gender,
                    status=normalized_status,
                    current_level=normalized_level,
                    enrollment_date=enrollment_date,
                    notes=normalized_notes,
                )
                repo.add(student)
                self._record_recovery_change(session, student, "CREATE")
                session.commit()
                mirror_after_successful_commit(session)
                repo.refresh(student)

                if self._timeline_service:
                    self._timeline_service.log_event(
                        student_id=student.id,
                        event_type=TimelineEventType.STUDENT_CREATED,
                        title="Student Created",
                        description=f"{student.full_name} ({student.student_code}) was added.",
                        metadata={"student_code": student.student_code},
                    )
                return student
            except Exception:
                session.rollback()
                raise

    def get_student(self, student_id: int) -> Student:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            student = repo.get_by_id(student_id)
            if student is None or student.deleted_at is not None:
                raise StudentNotFoundError(f"Student id {student_id} not found or deleted.")
            return student

    def get_student_by_code(self, student_code: str) -> Student:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            student = repo.get_by_code(student_code)
            if student is None or student.deleted_at is not None:
                raise StudentNotFoundError(f"Student code {student_code} not found or deleted.")
            return student

    def get_student_including_deleted(self, student_id: int) -> Optional[Student]:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            return repo.get_by_id_including_deleted(student_id)

    def list_students(self) -> List[Student]:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            return repo.list_active()

    def list_active_non_archived_students(self) -> List[Student]:
        """Return operational Students, excluding soft-deleted and ARCHIVED rows."""
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            return repo.list_active_non_archived()

    def preview_archive_student(self, student_id: int) -> dict:
        """The enrollments that archiving ends, for the confirmation.

        ``balance`` is what the student owes (above 0) or has left (below 0) in the
        class. It is None without finance.view (D-016) and when it is not known.
        """
        from centermanager.core.capabilities import Capability
        from centermanager.core.current_user import get_current_user
        from centermanager.services.authorization_service import AuthorizationService
        from centermanager.services.outstanding_service import OutstandingService

        amounts_visible = AuthorizationService.allows(get_current_user(), Capability.FINANCE_VIEW)
        outstanding = OutstandingService(
            self._session_factory, repository_provider=self._repository_provider
        )
        with self._session_factory() as session:
            student = self._repository_provider.students(session).get_by_id(student_id)
            if student is None or student.deleted_at is not None:
                raise StudentNotFoundError(f"Student {student_id} not found.")
            enrollments = []
            for item in self._repository_provider.enrollments(session).list_active_of_student(student_id):
                balance = None
                if amounts_visible and item.has_tuition_contract:
                    row = outstanding._calculate_from_enrollment(session, item)
                    balance = None if row is None else Decimal(str(row.outstanding))
                enrollments.append({
                    "enrollment_id": item.id,
                    "class_name": item.class_name or f"#{item.class_id}",
                    "open_freeze": item.has_open_freeze,
                    "balance": balance,
                })
            return {
                "student_name": student.full_name,
                "amounts_visible": amounts_visible,
                "enrollments": enrollments,
            }

    def _enrollment_service(self):
        from centermanager.services.enrollment_service import EnrollmentService

        return EnrollmentService(
            self._session_factory,
            event_bus=self._event_bus,
            repository_provider=self._repository_provider,
        )

    def archive_student(self, student_id: int) -> None:
        """Archive the student and end every open enrollment, or change nothing.

        What the student owes or has left stays with the ended enrollments (BUG-027).
        """
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            # Before the student is read: it keeps a new enrollment out until the commit.
            self._repository_provider.enrollments(session).lock_scope(student_id=student_id)
            student = repo.get_by_id_including_deleted(student_id)
            if student is None:
                raise StudentNotFoundError(f"Student {student_id} not found.")
            if student.deleted_at is not None:
                raise StudentAlreadyDeletedError("Student already archived.")

            previous_status = student.status
            ended = self._enrollment_service().withdraw_all_of_student(
                session, student_id, "Lưu trữ học sinh"
            )
            student.status = "ARCHIVED"
            self._record_recovery_change(session, student, "ARCHIVE")
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(student)

            if self._timeline_service:
                self._timeline_service.log_event(
                    student_id=student.id,
                    event_type=TimelineEventType.STUDENT_UPDATED,
                    title="Student Archived",
                    description=(
                        f"{student.full_name} ({student.student_code}) was archived."
                        + (
                            " Ended enrollments: "
                            + ", ".join(item.class_name or f"#{item.class_id}" for item in ended) + "."
                            if ended else ""
                        )
                    ),
                    metadata={"previous_status": previous_status},
                )

            if self._event_bus:
                self._event_bus.publish(StudentArchived(
                    student_id=student.id,
                    student_code=student.student_code,
                    student_name=student.full_name,
                    previous_status=previous_status,
                ))
                logger.info(f"StudentArchived event published for student {student.id}")
                for item in ended:
                    self._event_bus.publish(StudentEnrollmentChanged(
                        student_id=student.id,
                        enrollment_id=item.id,
                        class_id=item.class_id,
                        action="WITHDRAWN",
                        previous_status="ACTIVE",
                        current_status=item.status,
                    ))

    def activate_student(self, student_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            student = repo.get_by_id_including_deleted(student_id)
            if student is None:
                raise StudentNotFoundError(f"Student {student_id} not found.")
            if student.deleted_at is not None:
                raise StudentAlreadyDeletedError("Student is archived, cannot activate.")

            previous_status = student.status
            student.status = "ACTIVE"
            self._record_recovery_change(session, student, "ACTIVATE")
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(student)

            if self._timeline_service:
                self._timeline_service.log_event(
                    student_id=student.id,
                    event_type=TimelineEventType.STUDENT_UPDATED,
                    title="Student Activated",
                    description=f"{student.full_name} ({student.student_code}) was activated.",
                    metadata={"previous_status": previous_status},
                )

            if self._event_bus:
                self._event_bus.publish(StudentActivated(
                    student_id=student.id,
                    student_code=student.student_code,
                    student_name=student.full_name,
                    previous_status=previous_status,
                ))
                logger.info(f"StudentActivated event published for student {student.id}")

    def open_profile_image(self, student_id: int) -> StoredFile:
        return self.open_photo_of(self.get_student(student_id))

    def open_photo_of(self, student: Student) -> StoredFile:
        """The photo of a student that the caller has just read."""
        stored = student.profile_image_path or ""
        return open_stored_file(
            self._attachments_root, stored, f"{student.student_code}{Path(stored).suffix}"
        )

    def remove_profile_image(self, student_id: int) -> None:
        self.set_profile_image(student_id, None)

    def set_profile_image(
        self, student_id: int, image_path: Optional[Path], *,
        file_name: Optional[str] = None, upload_id: Optional[str] = None,
    ) -> Student:
        """Replace the photo, or remove it with ``image_path`` None.

        The server passes ``upload_id``: each photo is then a file of its own, and
        a repetition finds the one the first try has set. ``file_name`` is then the
        name the user chose, because the source is a temporary file.
        """
        upload = None
        if upload_id is not None:
            upload = Upload("Photos", upload_id, image_path, file_name or image_path.name)
        with undo_upload_on_error(
            upload, self._session_factory, self._repository_provider.students, self._attachments_root
        ), self._session_factory() as session:
            repo = self._repository_provider.students(session)
            if upload is not None:
                earlier = upload.earlier_row(
                    repo, self._attachments_root, same_owner=lambda row: row.id == student_id
                )
                if earlier is not None:
                    return earlier
            repo.lock_profile_image(student_id)
            student = repo.get_by_id(student_id)
            if student is None:
                raise StudentNotFoundError(f"Student {student_id} not found.")
            replaced = None
            if upload is not None:
                upload.store(self._attachments_root)
                replaced = student.profile_image_path
                student.profile_image_path = upload.stored_path
            elif image_path:
                import shutil
                student_code = student.student_code
                target_dir = self._attachments_root / student_code
                target_dir.mkdir(parents=True, exist_ok=True)
                ext = image_path.suffix
                dest = target_dir / f"profile{ext}"
                shutil.copy2(image_path, dest)
                student.profile_image_path = f"{student_code}/profile{ext}"
            else:
                replaced = student.profile_image_path
                student.profile_image_path = None
            self._record_recovery_change(session, student, "PROFILE_IMAGE")
            session.commit()
            mirror_after_successful_commit(session)
            repo.refresh(student)
            if replaced:
                discard_file(self._attachments_root, replaced)
            if self._event_bus:
                self._event_bus.publish(StudentUpdated(
                    student_id=student.id,
                    student_code=student.student_code,
                    student_name=student.full_name,
                    changes=["profile_image_path"],
                ))
                logger.info("StudentUpdated event published for profile image change: %s", student.id)
            return student

    def update_student(
        self,
        student_id: int,
        full_name: Any = UNSET,
        preferred_name: Any = UNSET,
        date_of_birth: Any = UNSET,
        gender: Any = UNSET,
        status: Any = UNSET,
        current_level: Any = UNSET,
        enrollment_date: Any = UNSET,
        notes: Any = UNSET,
    ) -> Student:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            if status is not UNSET:
                self._repository_provider.enrollments(session).lock_scope(student_id=student_id)
            student = repo.get_by_id_including_deleted(student_id)
            if student is None:
                raise StudentNotFoundError(f"Student id {student_id} not found.")

            changes = []

            if full_name is not UNSET:
                new_val = self._normalize_text(full_name)
                if new_val is None:
                    raise StudentValidationError("full_name cannot be cleared.")
                old_val = student.full_name
                if old_val != new_val:
                    changes.append(f"full_name: '{old_val}' -> '{new_val}'")
                student.full_name = new_val

            if preferred_name is not UNSET:
                new_val = self._normalize_text(preferred_name)
                old_val = student.preferred_name or "(none)"
                if old_val != (new_val or "(none)"):
                    changes.append(f"preferred_name: '{old_val}' -> '{new_val or '(none)'}'")
                student.preferred_name = new_val

            if date_of_birth is not UNSET:
                old_val = student.date_of_birth.strftime("%d/%m/%Y") if student.date_of_birth else "(none)"
                new_val = date_of_birth
                new_str = new_val.strftime("%d/%m/%Y") if new_val else "(none)"
                if old_val != new_str:
                    changes.append(f"date_of_birth: '{old_val}' -> '{new_str}'")
                student.date_of_birth = new_val

            if gender is not UNSET:
                new_val = self._normalize_text(gender)
                old_val = student.gender or "(none)"
                if old_val != (new_val or "(none)"):
                    changes.append(f"gender: '{old_val}' -> '{new_val or '(none)'}'")
                student.gender = new_val

            if status is not UNSET:
                new_val = self._normalize_text(status) or "ACTIVE"
                old_val = student.status
                if old_val != new_val:
                    enrollments = self._repository_provider.enrollments(session)
                    if new_val == "ARCHIVED" and enrollments.list_active_of_student(student_id):
                        raise StudentValidationError(
                            "Học sinh còn ghi danh đang mở. Hãy dùng lệnh Lưu trữ học sinh để "
                            "kết thúc các ghi danh đó."
                        )
                    changes.append(f"status: '{old_val}' -> '{new_val}'")
                student.status = new_val

            if current_level is not UNSET:
                new_val = self._normalize_text(current_level)
                old_val = student.current_level or "(none)"
                if old_val != (new_val or "(none)"):
                    changes.append(f"current_level: '{old_val}' -> '{new_val or '(none)'}'")
                student.current_level = new_val

            if enrollment_date is not UNSET:
                old = student.enrollment_date.strftime("%d/%m/%Y") if student.enrollment_date else "(none)"
                new = enrollment_date.strftime("%d/%m/%Y") if enrollment_date else "(none)"
                if old != new:
                    changes.append(f"enrollment_date: '{old}' -> '{new}'")
                student.enrollment_date = enrollment_date

            if notes is not UNSET:
                new_val = self._normalize_text(notes)
                old_val = student.notes or "(none)"
                if old_val != (new_val or "(none)"):
                    changes.append(f"notes: '{old_val}' -> '{new_val or '(none)'}'")
                student.notes = new_val

            if not changes:
                return student

            try:
                self._record_recovery_change(session, student, "UPDATE")
                session.commit()
                mirror_after_successful_commit(session)
                repo.refresh(student)

                if self._timeline_service:
                    description = "Updated: " + "; ".join(changes)
                    self._timeline_service.log_event(
                        student_id=student.id,
                        event_type=TimelineEventType.STUDENT_UPDATED,
                        title="Student Updated",
                        description=description,
                        metadata={"changes": changes},
                    )

                self._trigger_report_policy(student.id, "student_updated", {"changes": changes})

                if self._event_bus:
                    self._event_bus.publish(StudentUpdated(
                        student_id=student.id,
                        student_code=student.student_code,
                        student_name=student.full_name,
                        changes=changes,
                    ))
                    logger.info(
                        "StudentUpdated event published for student %s with %d change(s)",
                        student.id,
                        len(changes),
                    )
                return student
            except Exception:
                session.rollback()
                raise

    def delete_student(self, student_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            student = repo.get_by_id_including_deleted(student_id)
            if student is None:
                raise StudentNotFoundError(f"Student id {student_id} not found.")
            if student.deleted_at is not None:
                raise StudentAlreadyDeletedError(f"Student id {student_id} is already deleted.")

            student.deleted_at = self._utc_now()
            try:
                self._record_recovery_change(session, student, "DELETE")
                session.commit()
                mirror_after_successful_commit(session)
                repo.refresh(student)

                if self._timeline_service:
                    self._timeline_service.log_event(
                        student_id=student.id,
                        event_type=TimelineEventType.STUDENT_UPDATED,
                        title="Student Deleted",
                        description=f"{student.full_name} ({student.student_code}) was soft-deleted.",
                        metadata={"deleted": True},
                    )

                if self._event_bus:
                    self._event_bus.publish(StudentDeleted(
                        student_id=student.id,
                        student_code=student.student_code,
                        student_name=student.full_name,
                    ))
                    logger.info(f"StudentDeleted event published for student {student.id}")
            except Exception:
                session.rollback()
                raise

    def restore_student(self, student_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            student = repo.get_by_id_including_deleted(student_id)
            if student is None:
                raise StudentNotFoundError(f"Student id {student_id} not found.")
            if student.deleted_at is None:
                raise StudentNotDeletedError(f"Student id {student_id} is not deleted.")
            student.deleted_at = None
            try:
                self._record_recovery_change(session, student, "RESTORE")
                session.commit()
                mirror_after_successful_commit(session)
                if self._timeline_service:
                    self._timeline_service.log_event(
                        student_id=student.id,
                        event_type=TimelineEventType.STUDENT_UPDATED,
                        title="Student Restored",
                        description=f"{student.full_name} ({student.student_code}) was restored.",
                        metadata={"restored": True},
                    )
            except Exception:
                session.rollback()
                raise

    def search_students(self, query: str) -> List[Student]:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            return repo.search_students(query)

    def search_students_page(
        self,
        *,
        search_text: str = "",
        status: Optional[str] = None,
        enrollment_status: Optional[str] = None,
        assessment_status: Optional[str] = None,
        page: int = 1,
        per_page: int = 20,
        sort_by: str = "student_code",
        ascending: bool = True,
    ):
        """Return one server-side Student page for the operational list."""
        page = max(1, int(page))
        per_page = max(1, int(per_page))
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            return repo.search_page(
                search_text=search_text,
                status=status,
                enrollment_status=enrollment_status,
                assessment_status=assessment_status,
                offset=(page - 1) * per_page,
                limit=per_page,
                sort_by=sort_by,
                ascending=ascending,
            )

    def get_student_with_relations(self, student_id: int) -> Student:
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            student = repo.get_with_relations(student_id)
            if not student:
                raise StudentNotFoundError(f"Student {student_id} not found")
            return student
