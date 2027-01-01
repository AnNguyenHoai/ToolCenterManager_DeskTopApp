# -*- coding: utf-8 -*-
import logging
from datetime import datetime, time
from typing import List, Dict, Optional, TYPE_CHECKING, Any, Collection, Iterable, Tuple

if TYPE_CHECKING:
    from centermanager.services.report_policy import ReportPolicy

from sqlalchemy.orm import sessionmaker

from centermanager.services.recovery_change_outbox import mirror_after_successful_commit
from centermanager.models.attendance import Attendance, AttendanceStatus
from centermanager.models.session import SessionStatus, session_effective_date
from centermanager.models.student import Student
from centermanager.models.timeline_event import TimelineEventType
from centermanager.services.timeline_service import TimelineService
from centermanager.services.permission_service import PermissionService
from centermanager.core.permission_guard import require_permission
from centermanager.events.student_events import StudentUpdated
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider

logger = logging.getLogger(__name__)


class AttendanceService:
    EDITABLE_SESSION_STATUSES = frozenset(
        {
            SessionStatus.SCHEDULED.value,
            SessionStatus.COMPLETED.value,
        }
    )

    def __init__(
        self,
        session_factory: sessionmaker,
        timeline_service: TimelineService,
        permission_service: PermissionService,
        report_policy: Optional[Any] = None,
        report_service: Optional[Any] = None,
        event_bus: Optional[Any] = None,
        repository_provider: Optional[RepositoryProvider] = None,
    ):
        self._session_factory = session_factory
        self._timeline_service = timeline_service
        self._permission_service = permission_service
        self._report_policy = report_policy
        self._report_service = report_service
        self._event_bus = event_bus
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()

    def _validate_status(self, status: str) -> str:
        valid = [e.value for e in AttendanceStatus]
        if status not in valid:
            raise ValueError(f"Invalid status. Must be one of: {', '.join(valid)}")
        return status

    @staticmethod
    def _normalize_arrival_time(value: Any) -> Optional[time]:
        """Normalize UI/service input to the model's canonical ``datetime.time`` type."""
        if value is None:
            return None
        if isinstance(value, time):
            return value
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            for fmt in ("%H:%M", "%H:%M:%S"):
                try:
                    return datetime.strptime(text, fmt).time()
                except ValueError:
                    continue
        raise ValueError("Arrival time must use HH:MM or HH:MM:SS.")

    # Why an Enrollment does not cover a Session.
    GAP_BEFORE_START = "BEFORE_START"
    GAP_AFTER_LAST = "AFTER_LAST"
    GAP_WITHDRAWN = "WITHDRAWN"
    GAP_JOINED_LATER = "JOINED_LATER"
    GAP_ENDED = "ENDED"
    GAP_UNRESOLVED = "UNRESOLVED"

    @classmethod
    def _date_gap(cls, enrollment: Any, scheduled_date: Any) -> Optional[str]:
        if scheduled_date is None:
            return None if getattr(enrollment, "status", None) == "ACTIVE" else cls.GAP_ENDED
        if enrollment.start_date is not None and enrollment.start_date > scheduled_date:
            return cls.GAP_JOINED_LATER
        if enrollment.end_date is not None and enrollment.end_date < scheduled_date:
            return cls.GAP_ENDED
        return None

    @classmethod
    def _enrollment_covers_session_date(cls, enrollment: Any, scheduled_date: Any) -> bool:
        """Legacy date-range eligibility fallback for unresolved Enrollment rows."""
        return cls._date_gap(enrollment, scheduled_date) is None

    @classmethod
    def _enrollment_covers_session(cls, enrollment: Any, session_obj: Any) -> bool:
        """Whether the Session belongs to the Enrollment; see ``_coverage_gap``."""
        return cls._coverage_gap(enrollment, session_obj) is None

    @classmethod
    def _coverage_gap(cls, enrollment: Any, session_obj: Any) -> Optional[str]:
        """Why the Enrollment does not cover the Session; None when it does.

        Resolve historical roster using the canonical Enrollment session range.

        Tuition-aware Enrollment rows own an effective session range. Attendance
        must use that same range so a genuine mid-course join cannot be marked
        for earlier sessions, while an explicit historical correction can
        include them. Legacy unresolved rows retain date-based behavior.
        """
        session_number = getattr(session_obj, "session_number", None)
        enrolled_from = getattr(enrollment, "enrolled_from_session", None)
        enrolled_until = getattr(enrollment, "enrolled_until_session", None)

        if (
            session_number is not None
            and enrolled_from is not None
            and enrolled_until is not None
        ):
            try:
                number = int(session_number)
                if number < int(enrolled_from):
                    return cls.GAP_BEFORE_START
                withdrawn_from = getattr(enrollment, "withdrawn_from_session", None)
                if withdrawn_from is not None and number >= int(withdrawn_from):
                    return cls.GAP_WITHDRAWN
                if number > int(enrolled_until):
                    return cls.GAP_AFTER_LAST
                enrollment_end = getattr(enrollment, "end_date", None)
                session_date = session_effective_date(session_obj)
                if (
                    enrollment_end is not None
                    and session_date is not None
                    and session_date > enrollment_end
                ):
                    return cls.GAP_ENDED
                return None
            except (TypeError, ValueError):
                return cls.GAP_UNRESOLVED

        return cls._date_gap(
            enrollment,
            getattr(session_obj, "scheduled_date", None),
        )

    def _is_student_eligible_for_session(
        self,
        enrollment_repo: Any,
        student_id: int,
        session_or_class_id: Any,
        scheduled_date: Any = None,
    ) -> bool:
        """Use canonical Enrollment range without breaking the legacy helper seam.

        Production callers pass a Session object so tuition-aware Enrollment
        session ranges are authoritative. Older tests/injected providers call
        this helper with class_id and scheduled_date; preserve that contract and
        keep its historical date-range behavior.
        """
        if hasattr(session_or_class_id, "class_id"):
            session_obj = session_or_class_id
            class_id = getattr(session_obj, "class_id", None)
        else:
            session_obj = None
            class_id = session_or_class_id

        history_getter = getattr(enrollment_repo, "get_by_student_and_class", None)
        if class_id is not None and callable(history_getter):
            enrollments = history_getter(student_id, class_id)
            if session_obj is not None:
                return any(
                    self._enrollment_covers_session(enrollment, session_obj)
                    for enrollment in enrollments
                )
            return any(
                self._enrollment_covers_session_date(enrollment, scheduled_date)
                for enrollment in enrollments
            )

        # Compatibility for lightweight injected providers that expose the older
        # exists seam only. Production repositories take the historical path.
        exists = getattr(enrollment_repo, "exists", None)
        return bool(callable(exists) and exists(student_id, class_id))

    @classmethod
    def _session_allows_attendance_write(cls, session_obj: Any) -> bool:
        status = getattr(session_obj, "status", None)
        if status is None:
            # Compatibility seam for lightweight legacy/test providers. The
            # production Session model owns a non-null lifecycle status.
            return True
        return status in cls.EDITABLE_SESSION_STATUSES

    @classmethod
    def _require_attendance_writeable(cls, session_obj: Any) -> None:
        status = getattr(session_obj, "status", None)
        if not cls._session_allows_attendance_write(session_obj):
            raise ValueError(
                f"Attendance is read-only while the session status is {status or 'unknown'}. "
                "Only Scheduled or Completed sessions can be edited."
            )

    def _check_student_enrolled(self, student_id: int, session_id: int) -> bool:
        with self._session_factory() as session:
            session_repo = self._repository_provider.sessions(session)
            session_obj = session_repo.get_by_id(session_id)
            if not session_obj:
                return False
            enroll_repo = self._repository_provider.enrollments(session)
            return self._is_student_eligible_for_session(
                enroll_repo,
                student_id,
                session_obj,
            )

    @require_permission("attendance.create")
    def create_or_update_attendance(
        self,
        session_id: int,
        student_id: int,
        status: str,
        arrival_time: Optional[str] = None,
        teacher_note: Optional[str] = None,
    ) -> Attendance:
        """Backward-compatible single-row API routed through the atomic mutation boundary."""
        saved = self._save_session_attendance_atomic(
            session_id,
            {
                student_id: {
                    "status": status,
                    "arrival_time": arrival_time,
                    "teacher_note": teacher_note,
                }
            },
            preserve_existing_optional_fields=True,
        )
        if not saved:
            raise RuntimeError("Attendance save did not return a record.")
        return saved[0]

    def _trigger_report_policy(self, student_id: int, session_id: int, status: str) -> None:
        return None

    def _normalize_session_rows(
        self,
        attendance_rows: Dict[int, Dict[str, Any]],
    ) -> Dict[int, Dict[str, Any]]:
        normalized: Dict[int, Dict[str, Any]] = {}
        for raw_student_id, raw in attendance_rows.items():
            student_id = int(raw_student_id)
            if not isinstance(raw, dict):
                raise ValueError(f"Attendance row for student {student_id} must be a mapping.")
            status = self._validate_status(str(raw.get("status", "")))
            note = raw.get("teacher_note")
            if note is not None:
                note = str(note).strip() or None
            normalized[student_id] = {
                "status": status,
                "arrival_time": self._normalize_arrival_time(raw.get("arrival_time")),
                "teacher_note": note,
            }
        return normalized

    def _publish_session_save_side_effects(
        self,
        session_id: int,
        changes: List[Tuple[int, Optional[str], str, bool]],
    ) -> None:
        """Publish timeline/report/event side effects only after the atomic commit."""
        for student_id, old_status, new_status, row_changed in changes:
            if old_status is None:
                self._timeline_service.log_event(
                    student_id=student_id,
                    event_type=TimelineEventType.ATTENDANCE_CREATED,
                    title="Attendance Recorded",
                    description=f"Session {session_id}: {new_status}",
                    metadata={"session_id": session_id, "status": new_status},
                )
                self._publish_student_attendance_updated(student_id)
                continue

            if old_status != new_status:
                self._timeline_service.log_event(
                    student_id=student_id,
                    event_type=TimelineEventType.ATTENDANCE_UPDATED,
                    title="Attendance Updated",
                    description=f"Session {session_id}: status changed from {old_status} to {new_status}",
                    metadata={
                        "session_id": session_id,
                        "old_status": old_status,
                        "new_status": new_status,
                    },
                )
            self._trigger_report_policy(student_id, session_id, new_status)
            if row_changed:
                self._publish_student_attendance_updated(student_id)

    def _publish_student_attendance_updated(self, student_id: int) -> None:
        if self._event_bus is None:
            return
        self._event_bus.publish(
            StudentUpdated(
                student_id=student_id,
                student_code="",
                student_name="",
                changes=["attendance"],
            )
        )

    def _save_session_attendance_atomic(
        self,
        session_id: int,
        attendance_rows: Dict[int, Dict[str, Any]],
        preserve_existing_optional_fields: bool = False,
    ) -> List[Attendance]:
        """Persist attendance rows with exactly one database commit.

        Session-sheet callers are authoritative and may clear optional values.
        The legacy single-row API can preserve existing optional fields when its
        historical ``None`` defaults mean "not supplied" rather than "clear".
        """
        normalized_rows = self._normalize_session_rows(attendance_rows)
        if not normalized_rows:
            return []

        side_effects: List[Tuple[int, Optional[str], str, bool]] = []
        results: List[Attendance] = []

        with self._session_factory() as session:
            session_repo = self._repository_provider.sessions(session)
            enrollment_repo = self._repository_provider.enrollments(session)
            attendance_repo = self._repository_provider.attendance(session)

            try:
                attendance_repo.lock_sheet(session_id)
                session_obj = session_repo.get_by_id(session_id)
                if not session_obj:
                    raise ValueError("Session not found.")
                self._require_attendance_writeable(session_obj)

                # Validate every requested row against the roster that belonged to
                # this class on the Session date, not only today's ACTIVE roster.
                for student_id in normalized_rows:
                    if not self._is_student_eligible_for_session(
                        enrollment_repo,
                        student_id,
                        session_obj,
                    ):
                        raise ValueError(
                            f"Student {student_id} is not enrolled in this class for this session."
                        )

                existing_by_student = {
                    attendance.student_id: attendance
                    for attendance in attendance_repo.get_by_session(session_id)
                }

                for student_id, row in normalized_rows.items():
                    existing = existing_by_student.get(student_id)
                    if existing is not None:
                        old_status = existing.status
                        if preserve_existing_optional_fields:
                            new_arrival_time = (
                                existing.arrival_time
                                if row["arrival_time"] is None
                                else row["arrival_time"]
                            )
                            new_teacher_note = (
                                existing.teacher_note
                                if row["teacher_note"] is None
                                else row["teacher_note"]
                            )
                        else:
                            # The Session sheet is authoritative: blank UI values clear old values.
                            new_arrival_time = row["arrival_time"]
                            new_teacher_note = row["teacher_note"]

                        row_changed = (
                            existing.status != row["status"]
                            or existing.arrival_time != new_arrival_time
                            or existing.teacher_note != new_teacher_note
                        )
                        existing.status = row["status"]
                        existing.arrival_time = new_arrival_time
                        existing.teacher_note = new_teacher_note
                        results.append(existing)
                        side_effects.append(
                            (student_id, old_status, row["status"], row_changed)
                        )
                        continue

                    attendance = Attendance(
                        session_id=session_id,
                        student_id=student_id,
                        status=row["status"],
                        arrival_time=row["arrival_time"],
                        teacher_note=row["teacher_note"],
                    )
                    attendance_repo.add(attendance)
                    results.append(attendance)
                    side_effects.append((student_id, None, row["status"], True))

                # One business operation per committed session sheet. Teacher notes
                # and student names are not copied into recovery metadata.
                changed_count = sum(1 for _, old, _, changed in side_effects if old is None or changed)
                if changed_count:
                    from centermanager.services.recovery_change_outbox import record_for_active_write
                    record_for_active_write(
                        session, module="attendance", action="SAVE_SHEET",
                        entity_type="AttendanceSheet", entity_id=session_id,
                        summary_args={
                            "session_id": session_id,
                            "class_id": session_obj.class_id,
                            "changed_count": changed_count,
                        },
                    )
                session.commit()
                mirror_after_successful_commit(session)
            except Exception:
                session.rollback()
                raise

            for attendance in results:
                attendance_repo.refresh(attendance)

        self._publish_session_save_side_effects(session_id, side_effects)
        return results

    @require_permission("attendance.create")
    def save_session_attendance(
        self,
        session_id: int,
        attendance_rows: Dict[int, Dict[str, Any]],
    ) -> List[Attendance]:
        """Save a complete Session attendance sheet as one atomic unit."""
        roster_ids = {student.id for student in self._get_roster_for_session(session_id)}
        payload_ids = {int(student_id) for student_id in attendance_rows}
        if payload_ids != roster_ids:
            missing_ids = sorted(roster_ids - payload_ids)
            unexpected_ids = sorted(payload_ids - roster_ids)
            details = []
            if missing_ids:
                details.append(f"missing student(s): {', '.join(map(str, missing_ids))}")
            if unexpected_ids:
                details.append(f"unexpected student(s): {', '.join(map(str, unexpected_ids))}")
            raise ValueError(
                "Attendance sheet must contain exactly one marked row for every student in the session roster"
                + (f" ({'; '.join(details)})" if details else "")
                + "."
            )
        return self._save_session_attendance_atomic(session_id, attendance_rows)

    @require_permission("attendance.create")
    def batch_update_attendance(
        self,
        session_id: int,
        student_statuses: Dict[int, str],
        arrival_time: Optional[str] = None,
        teacher_note: Optional[str] = None,
    ) -> List[Attendance]:
        # Backward-compatible API: translate the legacy shared values into the
        # canonical per-student sheet and use the same atomic transaction.
        attendance_rows = {
            student_id: {
                "status": status,
                "arrival_time": arrival_time,
                "teacher_note": teacher_note,
            }
            for student_id, status in student_statuses.items()
        }
        return self._save_session_attendance_atomic(session_id, attendance_rows)

    @classmethod
    def _roster_students_for_session(cls, enrollments: List[Any], session_obj: Any) -> List[Student]:
        """Canonical per-session roster; never use the current class headcount.

        COMPLETED sessions preserve historical enrollment eligibility even if a
        student was archived later. For not-yet-completed sessions, an archived
        student is no longer an operational attendance obligation. The schema
        does not record a student archive effective date; this intentionally
        avoids rewriting historical completed attendance.
        """
        completed = getattr(session_obj, "status", None) == SessionStatus.COMPLETED.value
        students = []
        seen = set()
        for enrollment in enrollments:
            student = getattr(enrollment, "student", None)
            if student is None or getattr(student, "id", None) is None:
                continue
            if student.id in seen or not cls._enrollment_covers_session(enrollment, session_obj):
                continue
            if not completed and getattr(student, "status", None) == "ARCHIVED":
                continue
            seen.add(student.id)
            students.append(student)
        return students

    @classmethod
    def students_without_record(
        cls, enrollments: Iterable[Any], session_obj: Any, recorded: Collection[int]
    ) -> List[Student]:
        """Roster students whose attendance was forgotten (FEAT-006)."""
        return [
            student for student in cls.students_due(enrollments, session_obj, recorded)
            if student.id not in recorded
        ]

    @classmethod
    def students_due(
        cls, enrollments: Iterable[Any], session_obj: Any, recorded: Collection[int]
    ) -> List[Student]:
        """Roster students whose attendance counts for this session (BUG-041).

        A tuition pause leaves nothing to record, so paused enrollments do not count,
        unless the student was marked all the same.
        """
        enrollments = list(enrollments)
        number = session_obj.session_number
        attending = {
            student.id for student in cls._roster_students_for_session([
                item for item in enrollments
                if not any(freeze.contains_session(number) for freeze in item.freezes)
            ], session_obj)
        }
        return [
            student for student in cls._roster_students_for_session(enrollments, session_obj)
            if student.id in attending or student.id in recorded
        ]

    @staticmethod
    def _summary_for_roster(roster: List[Student], attendances: List[Attendance]) -> Dict[str, Any]:
        """Numerator, recorded and denominator all use the exact same roster IDs."""
        ids = {student.id for student in roster}
        summary: Dict[str, int] = {}
        counted = set()
        excluded = 0
        for attendance in attendances:
            student_id = getattr(attendance, "student_id", None)
            if student_id not in ids or student_id in counted:
                excluded += 1
                continue
            counted.add(student_id)
            status = attendance.status
            summary[status] = summary.get(status, 0) + 1
        roster_total = len(ids)
        present = summary.get(AttendanceStatus.PRESENT.value, 0)
        return {
            **summary,
            "RosterTotal": roster_total,
            "Recorded": len(counted),
            "Unmarked": roster_total - len(counted),
            "AttendanceRate": (present / roster_total * 100) if roster_total else 0.0,
            "ExcludedRecords": excluded,
        }

    def _get_roster_for_session(self, session_id: int) -> List[Student]:
        """Resolve canonical attendance obligation for this session."""
        with self._session_factory() as session:
            session_obj = self._repository_provider.sessions(session).get_by_id(session_id)
            if not session_obj:
                raise ValueError("Session not found.")
            enrollments = self._repository_provider.enrollments(session).get_by_class_with_student(
                session_obj.class_id
            )
            return self._roster_students_for_session(enrollments, session_obj)

    @require_permission("attendance.view")
    def get_roster_for_session(self, session_id: int) -> List[Student]:
        """Return students whose canonical Enrollment range covers the Session."""
        return self._get_roster_for_session(session_id)

    @classmethod
    def _absence_from_roster(cls, contracts: List[Any], session_obj: Any) -> Tuple[str, bool]:
        """Why none of a student's contracts covers the session, and if that needs a look."""
        gaps = [(item, cls._coverage_gap(item, session_obj)) for item in contracts]
        number = session_obj.session_number
        later = [item for item, gap in gaps if gap == cls.GAP_BEFORE_START]
        joined = min(int(item.enrolled_from_session) for item in later) if later else None
        # The contract before the session that reached furthest explains a gap between two.
        ended = [
            (int(item.withdrawn_from_session) - 1 if gap == cls.GAP_WITHDRAWN
             else int(item.enrolled_until_session), gap)
            for item, gap in gaps if gap in (cls.GAP_WITHDRAWN, cls.GAP_AFTER_LAST)
        ]
        ended += [
            (number - 1, item.end_date) for item, gap in gaps if gap == cls.GAP_ENDED
        ]
        if ended:
            last, how = max(ended, key=lambda entry: entry[0])
            if how == cls.GAP_AFTER_LAST:
                text, warning = f"Hết hợp đồng ở buổi {last}", True
            elif how == cls.GAP_WITHDRAWN:
                text, warning = f"Đã nghỉ từ buổi {last + 1}", joined is None
            else:
                day = f" ngày {how:%d/%m/%Y}" if how is not None else ""
                text, warning = f"Ghi danh đã kết thúc{day}", True
            if joined is not None:
                text += f", học tiếp từ buổi {joined}"
            return text, warning
        if joined is not None:
            return f"Vào học từ buổi {joined}", False
        if any(gap == cls.GAP_JOINED_LATER for _, gap in gaps):
            return "Vào lớp sau ngày học", False
        return "Ghi danh thiếu thông tin buổi học", True

    @require_permission("attendance.view")
    def get_students_outside_session(self, session_id: int) -> List[Dict[str, Any]]:
        """Students of the class today who are not in the roster of the session, and why.

        ``warning`` is False where it is normal, such as a session before they joined.
        """
        with self._session_factory() as session:
            session_obj = self._repository_provider.sessions(session).get_by_id(session_id)
            if not session_obj:
                raise ValueError("Session not found.")
            enrollments = self._repository_provider.enrollments(session).get_by_class_with_student(
                session_obj.class_id
            )
            return self._students_outside(enrollments, session_obj)

    @classmethod
    def _students_outside(cls, enrollments: List[Any], session_obj: Any) -> List[Dict[str, Any]]:
        if session_obj.status == SessionStatus.CANCELLED.value:
            return []
        listed = {
            student.id for student in cls._roster_students_for_session(enrollments, session_obj)
        }
        contracts: Dict[int, List[Any]] = {}
        for item in enrollments:
            contracts.setdefault(item.student_id, []).append(item)
        rows = []
        for item in enrollments:
            student = item.student
            if (
                item.status != "ACTIVE" or student is None or student.id in listed
                or student.status == "ARCHIVED" or student.deleted_at is not None
            ):
                continue
            listed.add(student.id)
            reason, warning = cls._absence_from_roster(contracts[student.id], session_obj)
            rows.append({
                "student_id": student.id, "student_code": student.student_code or "",
                "student_name": student.full_name, "enrollment_id": item.id,
                "reason": reason, "warning": warning,
                # The open contract ended before this session, so renewing it helps.
                "ran_out": cls._coverage_gap(item, session_obj) == cls.GAP_AFTER_LAST,
            })
        return rows

    @require_permission("attendance.view")
    def get_session_sheet(self, session_id: int) -> Dict[str, Any]:
        """All that the attendance sheet of a session shows, read in one transaction.

        ``students`` is the roster, ``attendances`` the saved rows, ``outside`` as in
        ``get_students_outside_session``, and ``editable`` whether the status of the
        session permits changes of the attendance.
        """
        with self._session_factory() as session:
            session_obj = self._repository_provider.sessions(session).get_by_id(session_id)
            if not session_obj:
                raise ValueError("Session not found.")
            enrollments = self._repository_provider.enrollments(session).get_by_class_with_student(
                session_obj.class_id
            )
            return {
                "students": self._roster_students_for_session(enrollments, session_obj),
                "attendances": self._repository_provider.attendance(session).get_by_session(
                    session_id
                ),
                "outside": self._students_outside(enrollments, session_obj),
                "editable": self._session_allows_attendance_write(session_obj),
            }

    @require_permission("attendance.view")
    def can_edit_session_attendance(self, session_id: int) -> bool:
        """Return whether Session lifecycle permits Attendance mutations."""
        with self._session_factory() as session:
            session_obj = self._repository_provider.sessions(session).get_by_id(session_id)
            if not session_obj:
                raise ValueError("Session not found.")
            return self._session_allows_attendance_write(session_obj)

    @require_permission("attendance.view")
    def get_attendance_for_session(self, session_id: int) -> List[Attendance]:
        with self._session_factory() as session:
            return self._repository_provider.attendance(session).get_by_session(session_id)

    @require_permission("attendance.view")
    def get_attendance_for_student(self, student_id: int) -> List[Attendance]:
        with self._session_factory() as session:
            return self._repository_provider.attendance(session).get_by_student(student_id)

    @require_permission("attendance.view")
    def get_summary_for_session(self, session_id: int) -> Dict[str, int]:
        """Legacy status summary with the same eligibility as the detailed view."""
        overview = self._attendance_overview(session_id)
        return {
            status.value: overview.get(status.value, 0)
            for status in AttendanceStatus
            if overview.get(status.value, 0)
        }

    def _attendance_overview(self, session_id: int) -> Dict[str, Any]:
        with self._session_factory() as session:
            session_obj = self._repository_provider.sessions(session).get_by_id(session_id)
            if session_obj is None:
                raise ValueError("Session not found.")
            enrollments = self._repository_provider.enrollments(session).get_by_class_with_student(
                session_obj.class_id
            )
            roster = self._roster_students_for_session(enrollments, session_obj)
            attendances = self._repository_provider.attendance(session).get_by_session(session_id)
            return self._summary_for_roster(roster, attendances)

    @require_permission("attendance.view")
    def get_session_attendance_overview(self, session_id: int) -> Dict[str, Any]:
        """One canonical, roster-scoped numerator/denominator for every status."""
        return self._attendance_overview(session_id)

    @require_permission("attendance.view")
    def get_missing_attendance_counts(self, class_id: int) -> Dict[int, int]:
        """How many students each completed session of the class has no record for.

        Sessions with a complete sheet are left out.
        """
        with self._session_factory() as session:
            lessons = [
                item for item in self._repository_provider.sessions(session).get_by_class(class_id)
                if item.status == SessionStatus.COMPLETED.value
            ]
            enrollments = self._repository_provider.enrollments(session).get_by_class_with_student(
                class_id
            )
            recorded: Dict[int, set] = {item.id: set() for item in lessons}
            for row in self._repository_provider.attendance(session).list_for_session_ids(
                list(recorded)
            ):
                recorded[row.session_id].add(row.student_id)
            counts = {
                item.id: len(self.students_without_record(enrollments, item, recorded[item.id]))
                for item in lessons
            }
            return {session_id: count for session_id, count in counts.items() if count}

    @require_permission("attendance.view")
    def get_attendance_rate_for_student(self, student_id: int) -> float:
        with self._session_factory() as session:
            attendances = self._repository_provider.attendance(session).get_by_student(student_id)
            if not attendances:
                return 0.0
            present_count = sum(1 for a in attendances if a.status == AttendanceStatus.PRESENT.value)
            return (present_count / len(attendances)) * 100
