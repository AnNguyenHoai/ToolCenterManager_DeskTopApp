"""A-02: read-only monthly attendance exception projection.

Recorded coverage and student presence are distinct measures.
Historical eligibility is delegated to the A-01 session roster contract.
"""
from __future__ import annotations

import csv
import io
import calendar
from collections import defaultdict
from datetime import date
from typing import Optional

from centermanager.core.clock import get_clock
from centermanager.core.spreadsheet_text import text_cell
from centermanager.models.session import SessionStatus, session_effective_date, session_title
from centermanager.models.attendance import AttendanceStatus
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.attendance_service import AttendanceService


class MonthlyAttendanceExceptionService:
    """Read-only view; never creates attendance or changes historical records."""

    def __init__(self, session_factory, repository_provider: RepositoryProvider | None = None):
        self._session_factory = session_factory
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()

    @staticmethod
    def _is_due(session_obj, cutoff: date) -> bool:
        if session_obj.status in (SessionStatus.CANCELLED.value, SessionStatus.POSTPONED.value):
            return False
        occurred = session_effective_date(session_obj)
        return occurred is not None and occurred <= cutoff

    @staticmethod
    def _month(year: int, month: int) -> tuple[date, date]:
        if not 1 <= month <= 12 or not 2000 <= year <= 2100:
            raise ValueError("Invalid reporting month")
        return date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])

    def _due_lessons(self, db, first: date, last: date, cutoff: date, class_id: Optional[int]):
        """Each session due by ``cutoff`` with its students and their recorded statuses.

        A session inside a tuition pause is not due, unless it was recorded (BUG-041).
        """
        sessions = self._repository_provider.sessions(db).list_monthly_for_attendance(
            first, last, class_id=class_id
        )
        class_ids = {item.class_id for item in sessions}
        if not class_ids:
            return
        by_class = defaultdict(list)
        for item in self._repository_provider.enrollments(db).list_monthly_roster_candidates(class_ids):
            by_class[item.class_id].append(item)
        recorded = defaultdict(dict)
        for entry in self._repository_provider.attendance(db).list_for_session_ids(
            [item.id for item in sessions]
        ):
            recorded[entry.session_id][entry.student_id] = entry.status
        for lesson in sessions:
            if self._is_due(lesson, cutoff):
                due = AttendanceService.students_due(
                    by_class[lesson.class_id], lesson, recorded[lesson.id]
                )
                yield lesson, due, recorded[lesson.id]

    def list_student_sessions(
        self, *, year: int, month: int, class_id: int, student_id: int,
        as_of_date: Optional[date] = None,
    ) -> list[dict]:
        """The sessions one row of ``list_rows`` counts; ``status`` is None without a record."""
        first, last = self._month(year, month)
        cutoff = min(last, as_of_date or get_clock().today())
        if cutoff < first:
            return []
        with self._session_factory() as db:
            return sorted(({
                "session_id": lesson.id, "date": session_effective_date(lesson),
                "session_number": lesson.session_number, "title": session_title(lesson),
                "status": recorded.get(student_id),
            } for lesson, roster, recorded in self._due_lessons(db, first, last, cutoff, class_id)
                if any(student.id == student_id for student in roster)
            ), key=lambda row: (row["date"], row["session_number"]))

    def list_rows(
        self, *, year: int, month: int, class_id: Optional[int] = None,
        minimum_rate: float = 80.0, as_of_date: Optional[date] = None,
        issue: str = "ALL", include_all: bool = False,
    ) -> list[dict]:
        first, last = self._month(year, month)
        if not 0 <= minimum_rate <= 100:
            raise ValueError("Rate threshold must be 0..100")
        if issue not in {"ALL", "LOW_ATTENDANCE", "MISSING_RECORDS"}:
            raise ValueError("Unsupported exception filter")
        cutoff = min(last, as_of_date or get_clock().today())
        if cutoff < first:
            return []

        with self._session_factory() as db:
            aggregates = {}
            for lesson, roster, recorded in self._due_lessons(db, first, last, cutoff, class_id):
                for student in roster:
                    key = (lesson.class_id, student.id)
                    row = aggregates.setdefault(key, {
                        "student_id": student.id, "student_code": student.student_code or "",
                        "student_name": student.full_name or "",
                        "class_id": lesson.class_id,
                        "class_name": lesson.class_.name if lesson.class_ is not None else "",
                        "required": 0, "recorded": 0, "present": 0,
                        "late": 0, "absent": 0, "excused": 0,
                    })
                    row["required"] += 1
                    status = recorded.get(student.id)
                    if status is None:
                        continue
                    row["recorded"] += 1
                    if status == AttendanceStatus.PRESENT.value:
                        row["present"] += 1
                    elif status == AttendanceStatus.LATE.value:
                        row["late"] += 1
                    elif status == AttendanceStatus.ABSENT.value:
                        row["absent"] += 1
                    elif status == AttendanceStatus.EXCUSED.value:
                        row["excused"] += 1

        results = []
        for row in aggregates.values():
            due = row["required"]
            row["missing"] = due - row["recorded"]
            row["attendance_rate"] = round(row["present"] / due * 100, 2)
            row["recording_rate"] = round(row["recorded"] / due * 100, 2)
            is_low = row["attendance_rate"] < minimum_rate
            is_missing = row["missing"] > 0
            if not include_all and (issue == "ALL" and not (is_low or is_missing)
                    or issue == "LOW_ATTENDANCE" and not is_low
                    or issue == "MISSING_RECORDS" and not is_missing):
                continue
            results.append(row)
        return sorted(results, key=lambda row: (row["class_name"].casefold(), row["student_name"].casefold(), row["student_id"]))

    def list_sessions(
        self, *, year: int, month: int, class_id: Optional[int] = None
    ) -> list[dict]:
        """Completed sessions of the month that lack attendance records (FEAT-006)."""
        first, last = self._month(year, month)
        with self._session_factory() as db:
            lessons = [
                item for item in self._repository_provider.sessions(db).list_monthly_for_attendance(
                    first, last, class_id=class_id
                )
                if item.status == SessionStatus.COMPLETED.value
            ]
            by_class = defaultdict(list)
            for item in self._repository_provider.enrollments(db).list_monthly_roster_candidates(
                {lesson.class_id for lesson in lessons}
            ):
                by_class[item.class_id].append(item)
            recorded = defaultdict(set)
            for entry in self._repository_provider.attendance(db).list_for_session_ids(
                [lesson.id for lesson in lessons]
            ):
                recorded[entry.session_id].add(entry.student_id)
            teachers = self._repository_provider.teachers(db).get_names(
                {lesson.teacher_id for lesson in lessons if lesson.teacher_id is not None}
            )
            results = []
            for lesson in lessons:
                missing = len(AttendanceService.students_without_record(
                    by_class[lesson.class_id], lesson, recorded[lesson.id]
                ))
                if not missing:
                    continue
                results.append({
                    "session_id": lesson.id, "class_id": lesson.class_id,
                    "date": session_effective_date(lesson),
                    "class_name": lesson.class_.name,
                    "session_number": lesson.session_number, "title": session_title(lesson),
                    # The teacher of the lesson, else those of the class today.
                    "teacher_name": teachers.get(lesson.teacher_id)
                    or ", ".join(item.full_name for item in lesson.class_.teachers),
                    "missing": missing,
                })
        return sorted(results, key=lambda row: (
            row["date"], row["class_name"].casefold(), row["session_number"]
        ))

    @staticmethod
    def to_csv(rows: list[dict], sessions: Optional[list[dict]] = None) -> str:
        """The student rows and, below them, the sessions of ``list_sessions``."""
        stream = io.StringIO(newline="")
        columns = [
            ("student_code", "Student Code"), ("student_name", "Student"),
            ("class_name", "Class"), ("required", "Due Sessions"),
            ("recorded", "Recorded"), ("present", "Present"),
            ("late", "Late"), ("absent", "Absent"), ("excused", "Excused"),
            ("missing", "Missing Records"), ("attendance_rate", "Attendance Rate (%)"),
            ("recording_rate", "Recording Completeness (%)"),
        ]
        writer = csv.writer(stream)
        writer.writerow([header for _, header in columns])
        for row in rows:
            writer.writerow([text_cell(row[key]) for key, _ in columns])
        if sessions is not None:
            columns = [
                ("date", "Date"), ("class_name", "Class"), ("session_number", "Session"),
                ("title", "Title"), ("teacher_name", "Teacher"), ("missing", "Missing Records"),
            ]
            writer.writerow([])
            writer.writerow(["Completed Sessions With Missing Attendance"])
            writer.writerow([header for _, header in columns])
            for row in sessions:
                writer.writerow([text_cell(row[key]) for key, _ in columns])
        return stream.getvalue()
