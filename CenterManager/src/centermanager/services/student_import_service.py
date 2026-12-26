# -*- coding: utf-8 -*-
"""
StudentImportService - imports students from Excel.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, List, Optional, Tuple

from sqlalchemy.orm import sessionmaker

from centermanager.models.student import Student
from centermanager.models.timeline_event import TimelineEvent, TimelineEventType
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.services.recovery_change_outbox import mirror_after_successful_commit
from centermanager.services.student_service import StudentService
from centermanager.services.exceptions import StudentValidationError
from centermanager.services.timeline_actor import resolve_timeline_actor

logger = logging.getLogger(__name__)

IMPORT_HEADERS = (
    "Code", "Full Name", "Preferred Name", "Date of Birth",
    "Gender", "Status", "Level", "Notes",
)
# One import on the server is one request and one transaction.
MAX_IMPORT_ROWS = 1000
_STATUSES = ("ACTIVE", "ARCHIVED")


@dataclass(frozen=True)
class StudentImportRow:
    """One row of the file. ``number`` is its line in Excel; empty cells are None."""

    number: int
    student_code: Optional[str]
    full_name: Optional[str]
    preferred_name: Optional[str]
    date_of_birth: Optional[date]
    gender: Optional[str]
    status: str
    current_level: Optional[str]
    notes: Optional[str]


@dataclass(frozen=True)
class StudentImportPreview:
    already_there: int  # rows whose code exists; they are skipped
    same_person: List[int]  # the other rows with the name and birth date of a student


@dataclass(frozen=True)
class StudentImportResult:
    created: int
    skipped: List[str]


# The text columns with the heading that a message names, and their longest value.
_TEXTS = {
    "student_code": ("Code", Student.student_code.type.length),
    "full_name": ("Full Name", Student.full_name.type.length),
    "preferred_name": ("Preferred Name", Student.preferred_name.type.length),
    "gender": ("Gender", Student.gender.type.length),
    "current_level": ("Level", Student.current_level.type.length),
    "notes": ("Notes", None),
}


def read_student_excel(file_path: Path) -> Tuple[List[StudentImportRow], List[str]]:
    """The rows of an import file, and what is wrong with them."""
    import openpyxl  # the server uses this module without it

    path = Path(file_path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError("Chỉ nhập được file Excel dạng .xlsx.")
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    try:
        ws = wb.active
        headers = tuple(str(cell or "").strip() for cell in next(
            ws.iter_rows(min_row=1, max_row=1, values_only=True), ()
        )[:8])
        if headers != IMPORT_HEADERS:
            raise ValueError(
                "File không đúng mẫu nhập học sinh. Dòng đầu phải có các cột: "
                + ", ".join(IMPORT_HEADERS)
            )
        rows: List[StudentImportRow] = []
        errors: List[str] = []
        for number, cells in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
            if not cells or not any(cell is not None and str(cell).strip() for cell in cells):
                continue
            if len(cells) < 8:
                errors.append(f"Dòng {number}: thiếu cột, cần đủ {len(IMPORT_HEADERS)} cột như file mẫu")
                cells = (*cells, *[None] * (8 - len(cells)))
            code, name, preferred, born, gender, status, level, notes = map(_text, cells[:8])
            try:
                born = _birth_date(cells[3], born)
            except ValueError:
                errors.append(_wrong_date(number))
                born = None
            rows.append(StudentImportRow(
                number, code.upper() if code else None, name, preferred, born, gender,
                (status or "ACTIVE").upper(), level, notes,
            ))
        return rows, errors + _row_errors(rows)
    finally:
        wb.close()


def check_import_rows(rows: List[StudentImportRow]) -> List[str]:
    """What the server refuses; the client asks before it sends the rows."""
    if len(rows) > MAX_IMPORT_ROWS:
        return [
            f"Mỗi lần chỉ nhập được tối đa {MAX_IMPORT_ROWS} học sinh; file này có {len(rows)}."
        ]
    errors = _row_errors(rows)
    for row in rows:
        for field, (heading, longest) in _TEXTS.items():
            value = getattr(row, field)
            if value is None:
                continue
            if longest is not None and len(value) > longest:
                errors.append(f"Dòng {row.number}: {heading} dài quá {longest} ký tự")
            if "\0" in value:
                errors.append(f"Dòng {row.number}: {heading} có ký tự không hợp lệ")
    return errors


def _row_errors(rows: List[StudentImportRow]) -> List[str]:
    errors, seen = [], set()
    for row in rows:
        if not (row.full_name or "").strip():
            errors.append(_without_name(row.number))
        code = row.student_code
        if code is not None:
            if not re.fullmatch(r"HS[0-9]+", code):
                errors.append(
                    f"Dòng {row.number}: Code “{code}” không hợp lệ, cần HS và các chữ số, ví dụ HS001"
                )
            if code in seen:
                errors.append(f"Dòng {row.number}: Code “{code}” bị trùng trong file")
            seen.add(code)
        if row.status not in _STATUSES:
            errors.append(
                f"Dòng {row.number}: Status “{row.status}” không hợp lệ, cần {' hoặc '.join(_STATUSES)}"
            )
    return errors


def _without_name(number: int) -> str:
    return f"Dòng {number}: Full Name không được để trống"


def _wrong_date(number: int) -> str:
    return f"Dòng {number}: Date of Birth không đúng dạng ngày YYYY-MM-DD, ví dụ 2015-09-30"


def _known_code(number: int, code: str) -> str:
    return f"Dòng {number}: Code “{code}” đã có trong danh sách học sinh"


def _is_row(row: Any) -> bool:
    return (
        isinstance(row, StudentImportRow)
        and type(row.number) is int
        and (row.date_of_birth is None or type(row.date_of_birth) is date)
        and isinstance(row.status, str)
        and all(isinstance(getattr(row, field), (str, type(None))) for field in _TEXTS)
    )


def _text(cell: Any) -> Optional[str]:
    return (str(cell).strip() or None) if cell else None


def _birth_date(cell: Any, text: Optional[str]) -> Optional[date]:
    if isinstance(cell, datetime):
        return cell.date()
    if isinstance(cell, date):
        return cell
    return datetime.strptime(text, "%Y-%m-%d").date() if text else None


def _person(name: Optional[str], born: Optional[date]) -> Tuple[str, Optional[date]]:
    """Equal for the same name in other capitals, spaces or Unicode composition."""
    return " ".join(unicodedata.normalize("NFC", name or "").casefold().split()), born


class StudentImportService:
    """Service to import students from Excel file."""

    def __init__(
        self,
        session_factory: sessionmaker,
        student_service: Optional[StudentService] = None,
        repository_provider: Optional[RepositoryProvider] = None,
    ) -> None:
        if student_service is None and isinstance(session_factory, StudentService):
            student_service = session_factory
            session_factory = student_service._session_factory
        if student_service is None:
            raise ValueError("student_service is required")
        self._session_factory = session_factory
        self._student_service = student_service
        self._repository_provider = repository_provider or create_default_repository_provider()

    IMPORT_HEADERS = IMPORT_HEADERS

    def preview_from_excel(self, file_path: Path) -> tuple[int, List[str]]:
        """Read-only validation before operator explicitly starts importing."""
        rows, errors = read_student_excel(file_path)
        return len(rows), errors

    # --- Import on the server ---------------------------------------------------------
    # The client reads the file and sends the rows; both sides check them the same way.

    def preview_rows(self, rows: List[StudentImportRow]) -> StudentImportPreview:
        """What an import of these rows would do, for the question before it."""
        self._require_importable(rows)
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            codes = set(repo.get_all_student_codes())
            people = {
                _person(name, born) for _code, name, born in repo.list_names_and_birth_dates()
            }
        new = [row for row in rows if row.student_code not in codes]
        return StudentImportPreview(
            already_there=len(rows) - len(new),
            same_person=[
                row.number for row in new if _person(row.full_name, row.date_of_birth) in people
            ],
        )

    def import_rows(self, rows: List[StudentImportRow]) -> StudentImportResult:
        """Add the students of all rows in one transaction, or none.

        A row whose code exists is skipped and named, as in ``import_from_excel``.
        """
        self._require_importable(rows)
        with self._session_factory() as session:
            repo = self._repository_provider.students(session)
            # Held until the commit, so nobody else can assign one of these codes.
            repo.lock_student_codes()
            codes = set(repo.get_all_student_codes())
            new = [row for row in rows if row.student_code not in codes]
            highest = max(
                repo.get_highest_hs_number() or 0,
                *(int(row.student_code[2:]) for row in new if row.student_code),
                0,
            )
            students = []
            for row in new:
                if row.student_code is None:
                    highest += 1
                students.append(repo.add(Student(
                    student_code=row.student_code or f"HS{highest:03d}",
                    full_name=row.full_name,
                    preferred_name=row.preferred_name,
                    date_of_birth=row.date_of_birth,
                    gender=row.gender,
                    status=row.status,
                    current_level=row.current_level,
                    notes=row.notes,
                )))
            repo.flush()
            timeline = self._repository_provider.timeline(session)
            actor = resolve_timeline_actor()
            for student in students:
                timeline.add(TimelineEvent(
                    student_id=student.id,
                    event_type=TimelineEventType.STUDENT_CREATED.value,
                    title="Student Created",
                    description=f"{student.full_name} ({student.student_code}) was added.",
                    metadata_json=json.dumps({"student_code": student.student_code}),
                    created_by=actor,
                ))
                self._student_service._record_recovery_change(session, student, "CREATE")
            session.commit()
            mirror_after_successful_commit(session)
        return StudentImportResult(
            created=len(new),
            skipped=[
                _known_code(row.number, row.student_code)
                for row in rows if row.student_code in codes
            ],
        )

    @staticmethod
    def _require_importable(rows: List[StudentImportRow]) -> None:
        if not isinstance(rows, list) or not all(map(_is_row, rows)):
            raise TypeError("rows must be a list of StudentImportRow.")
        errors = check_import_rows(rows)
        if errors:
            raise StudentValidationError("\n".join(errors[:15]))

    def import_from_excel(self, file_path: Path) -> Tuple[int, int, List[str]]:
        """Import students from a confirmed, validated Excel file."""
        count, validation_errors = self.preview_from_excel(file_path)
        if validation_errors:
            return 0, len(validation_errors), validation_errors
        import openpyxl
        wb = openpyxl.load_workbook(file_path, read_only=True, data_only=True)
        ws = wb.active
        errors: List[str] = []
        success = 0

        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
            if not row or (not row[0] and not row[1]):
                continue

            try:
                code = str(row[0]).strip().upper() if row[0] else None
                full_name = row[1]
                if not full_name:
                    errors.append(_without_name(row_idx))
                    continue

                if code:
                    with self._session_factory() as session:
                        repo = self._repository_provider.students(session)
                        existing = repo.get_by_code(str(code))
                    if existing:
                        errors.append(_known_code(row_idx, code))
                        continue

                dob = None
                if row[3]:
                    try:
                        if isinstance(row[3], datetime):
                            dob = row[3].date()
                        else:
                            dob = datetime.strptime(str(row[3]), "%Y-%m-%d").date()
                    except ValueError:
                        errors.append(_wrong_date(row_idx))
                        continue

                student = self._student_service.create_student(
                    full_name=str(full_name).strip(),
                    student_code=str(code).strip() if code else None,
                    preferred_name=str(row[2]).strip() if row[2] else None,
                    date_of_birth=dob,
                    gender=str(row[4]).strip() if row[4] else None,
                    status=str(row[5]).strip().upper() if row[5] else "ACTIVE",
                    current_level=str(row[6]).strip() if row[6] else None,
                    notes=str(row[7]).strip() if row[7] else None,
                )
                success += 1
                logger.info("Imported student %s: %s", student.student_code, student.full_name)
            except StudentValidationError as e:
                errors.append(f"Dòng {row_idx}: {e}")
            except Exception as e:
                logger.exception("Error importing row %s", row_idx)
                errors.append(f"Dòng {row_idx}: {e}")

        wb.close()
        return success, len(errors), errors
