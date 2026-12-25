# -*- coding: utf-8 -*-
"""
StudentExportService - exports student data to Excel and CSV.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, fields
from datetime import date
from pathlib import Path
from typing import Iterable, List, Optional, Union

from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.core.paths import get_paths
from centermanager.core.permission_guard import require_permission
from centermanager.core.spreadsheet_text import text_cell
from centermanager.models.student import Student
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.exceptions import StudentNotFoundError
from centermanager.services.student_service import StudentService

EXPORT_HEADERS = (
    "Code", "Full Name", "Preferred Name", "Date of Birth",
    "Gender", "Status", "Level", "Notes",
)


@dataclass(frozen=True)
class StudentExportRow:
    """The exported columns of a student, under the names they have in ``Student``."""

    student_code: str
    full_name: str
    preferred_name: Optional[str]
    date_of_birth: Optional[date]
    gender: Optional[str]
    status: Optional[str]
    current_level: Optional[str]
    notes: Optional[str]


ExportedStudent = Union[Student, StudentExportRow]
_FIELDS = tuple(field.name for field in fields(StudentExportRow))


class StudentExportService:
    """Service to export student list to Excel and CSV."""

    def __init__(self, session_factory: sessionmaker, repository_provider: Optional[RepositoryProvider] = None) -> None:
        if isinstance(session_factory, StudentService):
            self._session_factory = session_factory._session_factory
        else:
            self._session_factory = session_factory
        self._repository_provider = repository_provider or create_default_repository_provider()

    @require_permission("student.export")
    def export_all_active(self, file_path: Optional[Path] = None) -> Path:
        """Export all active students to Excel."""
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            # Repository list_active() only excludes soft-deleted students.
            students = [student for student in repo.list_active()
                        if student.status == "ACTIVE" and student.deleted_at is None]
        return self.export_excel(students, file_path)

    @require_permission("student.export")
    def export_excel(self, students: List[Student], file_path: Optional[Path] = None) -> Path:
        """Export students to Excel."""
        if file_path is None:
            export_dir = get_paths().excel_export_dir
            export_dir.mkdir(parents=True, exist_ok=True)
            timestamp = get_clock().now().strftime("%Y%m%d_%H%M%S")
            file_path = export_dir / f"students_{timestamp}.xlsx"
        write_students_excel(students, file_path)
        return file_path

    @require_permission("student.export")
    def export_csv(self, students: List[Student], file_path: Optional[Path] = None) -> Path:
        """Export students to CSV."""
        if file_path is None:
            export_dir = get_paths().excel_export_dir
            export_dir.mkdir(parents=True, exist_ok=True)
            timestamp = get_clock().now().strftime("%Y%m%d_%H%M%S")
            file_path = export_dir / f"students_{timestamp}.csv"
        write_students_csv(students, file_path)
        return file_path

    def list_rows(
        self,
        *,
        student_ids: Optional[List[int]] = None,
        search_text: str = "",
        status: Optional[str] = None,
        enrollment_status: Optional[str] = None,
        assessment_status: Optional[str] = None,
        sort_by: str = "student_code",
        ascending: bool = True,
    ) -> List[StudentExportRow]:
        """What an export writes of each student, from one read and without any file.

        Either the students with these ids, in this order, or all that the list page
        finds with the other parameters.
        """
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            if student_ids is None:
                rows = repo.list_for_export(
                    _FIELDS, search_text=search_text, status=status,
                    enrollment_status=enrollment_status, assessment_status=assessment_status,
                    sort_by=sort_by, ascending=ascending,
                )
            else:
                found = repo.list_for_export_by_ids(_FIELDS, student_ids)
                missing = [item for item in student_ids if item not in found]
                if missing:
                    raise StudentNotFoundError(f"Student id {missing[0]} not found or deleted.")
                rows = [found[item] for item in student_ids]
            return [
                StudentExportRow(**{name: getattr(row, name) for name in _FIELDS}) for row in rows
            ]


def write_students_excel(students: Iterable[ExportedStudent], file_path: Path) -> None:
    # The server uses this module without openpyxl.
    import openpyxl
    from openpyxl.styles import Alignment, Font

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(list(EXPORT_HEADERS))
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')
    for student in students:
        ws.append(_cells(student))
    for col in ws.columns:
        longest = max(len(str(cell.value)) for cell in col)
        ws.column_dimensions[col[0].column_letter].width = min(longest + 2, 30)
    wb.save(file_path)


def write_students_csv(students: Iterable[ExportedStudent], file_path: Path) -> None:
    with open(file_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(EXPORT_HEADERS)
        writer.writerows(_cells(student) for student in students)


def _cells(student: ExportedStudent) -> List[str]:
    born = student.date_of_birth
    return [
        text_cell(student.student_code),
        text_cell(student.full_name),
        text_cell(student.preferred_name or ""),
        born.strftime("%Y-%m-%d") if born else "",
        text_cell(student.gender or ""),
        text_cell(student.status or ""),
        text_cell(student.current_level or ""),
        text_cell(student.notes or ""),
    ]


__all__ = [
    "EXPORT_HEADERS", "StudentExportRow", "StudentExportService", "write_students_csv",
    "write_students_excel",
]
