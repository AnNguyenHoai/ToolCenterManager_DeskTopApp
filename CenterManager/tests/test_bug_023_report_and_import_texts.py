"""BUG-023: the relationship in the student report, and import errors in Vietnamese."""
from __future__ import annotations

from types import SimpleNamespace

import openpyxl
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.database.base import Base
from centermanager.models.parent import Parent
from centermanager.models.student import Student
from centermanager.services.parent_service import ParentService
from centermanager.services.student_import_service import (
    IMPORT_HEADERS,
    MAX_IMPORT_ROWS,
    StudentImportRow,
    StudentImportService,
    check_import_rows,
    read_student_excel,
)
from centermanager.services.student_report_data import StudentReportDataService
from centermanager.services.student_service import StudentService


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'center.db'}")
    Base.metadata.create_all(engine)
    yield sessionmaker(bind=engine, expire_on_commit=False)
    engine.dispose()


def test_the_report_names_the_relationship(factory, tmp_path) -> None:
    with factory.begin() as db:
        student = Student(student_code="HS1", full_name="Student", status="ACTIVE")
        db.add(student)
        db.flush()
        student_id = student.id
        db.add_all([
            Parent(student_id=student_id, name="Mẹ", relation_type="Mother"),
            Parent(student_id=student_id, name="Ai đó"),
        ])
    nothing = SimpleNamespace(
        get_attendance_for_student=lambda _id: [], get_notes_for_student=lambda _id: [],
        get_student_summary=lambda _id: None, list_incomes=lambda **_kwargs: ([], 0),
    )
    report = StudentReportDataService(
        StudentService(factory, attachments_root=tmp_path), ParentService(factory), nothing, nothing, nothing, nothing,
        nothing,
    ).get_student_report_data(student_id)
    assert {item.name: item.relationship for item in report.parents} == {
        "Mẹ": "Mother", "Ai đó": ""}


def _file(path, *rows, headers=IMPORT_HEADERS):
    book = openpyxl.Workbook()
    book.active.append(list(headers))
    for row in rows:
        book.active.append(list(row))
    book.save(path)
    return path


def test_errors_name_the_line_in_excel_and_the_heading(tmp_path) -> None:
    path = _file(
        tmp_path / "wrong.xlsx",
        ("HS1", "An", None, "31/12/2015"),
        (None,) * 8,  # skipped, but it counts as a line
        ("X1", None, "Bi", None, None, "GONE"),
        ("HS1", "Cúc"),
    )
    _rows, errors = read_student_excel(path)
    assert errors == [
        "Dòng 2: Date of Birth không đúng dạng ngày YYYY-MM-DD, ví dụ 2015-09-30",
        "Dòng 4: Full Name không được để trống",
        "Dòng 4: Code “X1” không hợp lệ, cần HS và các chữ số, ví dụ HS001",
        "Dòng 4: Status “GONE” không hợp lệ, cần ACTIVE hoặc ARCHIVED",
        "Dòng 5: Code “HS1” bị trùng trong file",
    ]


def test_errors_about_the_whole_file(tmp_path) -> None:
    with pytest.raises(ValueError, match="^Chỉ nhập được file Excel dạng .xlsx.$"):
        read_student_excel(tmp_path / "students.csv")
    with pytest.raises(ValueError, match="không đúng mẫu.*Code, Full Name, .*, Notes$"):
        read_student_excel(_file(tmp_path / "other.xlsx", headers=["X"] * 8))


def _row(number: int, **values) -> StudentImportRow:
    return StudentImportRow(**{
        **dict.fromkeys(StudentImportRow.__dataclass_fields__), "number": number,
        "full_name": "An", "status": "ACTIVE", **values,
    })


def test_errors_of_the_server(tmp_path) -> None:
    assert check_import_rows([_row(7, gender="x" * 21, notes="a\0b")]) == [
        "Dòng 7: Gender dài quá 20 ký tự", "Dòng 7: Notes có ký tự không hợp lệ"]
    assert check_import_rows([_row(n) for n in range(MAX_IMPORT_ROWS + 1)]) == [
        "Mỗi lần chỉ nhập được tối đa 1000 học sinh; file này có 1001."]


def test_the_local_import_names_the_code_that_exists(factory, tmp_path) -> None:
    with factory.begin() as db:
        db.add(Student(student_code="HS1", full_name="An", status="ACTIVE"))
    service = StudentImportService(factory, StudentService(factory, attachments_root=tmp_path))
    path = _file(tmp_path / "again.xlsx", ("HS1", "An") + (None,) * 6, ("HS2", "Bi") + (None,) * 6)
    assert service.import_from_excel(path) == (
        1, 1, ["Dòng 2: Code “HS1” đã có trong danh sách học sinh"])
