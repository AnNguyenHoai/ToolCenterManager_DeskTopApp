"""TECH-110c: what the PDF reports and spreadsheets hold. Runs on Windows as well.

The text is read back from the PDF, so a font without Vietnamese letters is found.
"""
from __future__ import annotations

import csv
import io
import os
import re
import sys
import threading
import unicodedata
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtPdf import QPdfDocument
from PySide6.QtWidgets import QApplication

from centermanager.core.spreadsheet_text import text_cell
from centermanager.dto.session_report_dto import (
    HighlightedStudent, ReportedClass, ReportedHighlight, ReportedNote, ReportedSession,
)
from centermanager.dto.student_report_dto import (
    ReportAssessment, ReportAttendance, ReportClass, ReportEnrollment, ReportNote, ReportParent,
    ReportStudent, ReportTuition, ReportTuitionLine, StudentReportData,
)
from centermanager.export.pdf import session_report_generator, student_report_generator
from centermanager.export.pdf.session_report_generator import SessionReportGenerator
from centermanager.export.pdf.student_report_generator import (
    register_vietnamese_font, write_student_report,
)
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.student_export_service import (
    EXPORT_HEADERS, StudentExportRow, write_students_csv, write_students_excel,
)
from centermanager.ui.finance_workspace.tuition_period_movement_dialog import (
    TuitionPeriodMovementDialog,
)

TUITION_WORDS = ("HỌC PHÍ", "Học phí", "VND", "đã đóng", "Đóng học phí", "Còn nợ", "Trả trước", "1,234,567")

DATA = StudentReportData(
    student=ReportStudent(
        student_code="HS9001", full_name="Nguyễn Thị Bưởi Đặng", gender="Nữ",
        date_of_birth=date(2015, 2, 3), status="ACTIVE", enrollment_date=date(2024, 9, 1),
        profile_image_path=None, id=1,
    ),
    parents=[ReportParent("Trần Văn Ướt", "Bố", "0900000000", "bo@example.com", True)],
    current_class=ReportClass("Lớp Rô-bốt", "Cô Quỳnh"),
    active_enrollments=[ReportEnrollment("Lớp Rô-bốt", "Khóa Lập trình", date(2024, 9, 1), None, "Active")],
    completed_enrollments=[], withdrawn_enrollments=[],
    latest_assessment=ReportAssessment(
        date(2025, 1, 2), "Giữa kỳ", 9, "Giải <b>nhanh & gọn", "x < y", None, "Rất chăm chỉ"),
    total_sessions=4, present_count=3,
    latest_attendances=[ReportAttendance(date(2025, 1, 3), "Buổi 4", "Có mặt", "Cô Quỳnh", "Đúng giờ")],
    latest_notes=[ReportNote("Học tập", datetime(2025, 1, 4), "Thích vẽ <img src='x'/> & đọc")],
    tuition=ReportTuition(
        [
            ReportTuitionLine(
                "Lớp Rô-bốt", date(2024, 9, 1), "ACTIVE", Decimal("1234567"), Decimal("900000"),
                Decimal("150000"), Decimal("50000"), Decimal(0), Decimal("234567"), Decimal(0),
            ),
            ReportTuitionLine(
                "Lớp <Vẽ>", date(2024, 1, 1), "WITHDRAWN", None, Decimal("70000"),
                Decimal(0), Decimal(0), Decimal(0), None, None,
            ),
        ],
        Decimal("234567"), Decimal("80000"), date(2025, 1, 5), "CASH",
    ),
)


@pytest.fixture(scope="module", autouse=True)
def _app():
    yield QApplication.instance() or QApplication([])


def _text(path: Path) -> str:
    document = QPdfDocument()
    assert document.load(str(path)) == QPdfDocument.Error.None_
    text = "\n".join(document.getAllText(n).text() for n in range(document.pageCount()))
    document.close()
    text = unicodedata.normalize("NFC", text)
    return re.sub(r"\s+", " ", re.sub(r"\d\d/\d\d/\d{4} \d\d:\d\d", "", text))


def _vietnamese_font() -> bool:
    found = register_vietnamese_font() == "VietnameseFont"
    assert found or sys.platform != "win32", "Windows always has Arial"
    return found


def test_the_student_report_can_be_read_in_vietnamese(tmp_path) -> None:
    if not _vietnamese_font():
        pytest.skip("this computer has no font with Vietnamese letters")
    write_student_report(tmp_path / "r.pdf", DATA)
    text = _text(tmp_path / "r.pdf")
    for expected in (
        "HỒ SƠ HỌC SINH", "Nguyễn Thị Bưởi Đặng", "Trần Văn Ướt", "Lớp Rô-bốt", "Khóa Lập trình",
        "Rất chăm chỉ", "THÔNG TIN HỌC PHÍ",
        # Every contract on a line of its own, then two sums.
        "Lớp Rô-bốt (Đang học từ 01/09/2024) 1,234,567 900,000 150,000 50,000 0 234,567 0",
        "Lớp <Vẽ> (Đã nghỉ từ 01/01/2024) Chưa xác định 70,000 0 0 0 Chưa xác định Chưa xác định",
        "Có 1 ghi danh chưa xác định học phí", "Tổng còn nợ: 234,567 VND", "Tổng trả trước: 80,000 VND",
        "Đóng học phí gần nhất: 05/01/2025 (CASH)",
        "ĐIỂM DANH GẦN ĐÂY", "Đúng giờ", "75.0%",
        # What people typed is printed, not taken for markup.
        "Giải <b>nhanh & gọn", "x < y", "<img src='x'/> & đọc",
    ):
        assert expected in text, expected


def test_a_report_without_tuition_does_not_even_hint_at_it(tmp_path) -> None:
    write_student_report(tmp_path / "all.pdf", DATA)
    write_student_report(tmp_path / "none.pdf", replace(DATA, tuition=None))
    text, complete = _text(tmp_path / "none.pdf"), _text(tmp_path / "all.pdf")
    assert "HS9001" in text and "75.0%" in text
    assert "VND" in complete and "1,234,567" in complete
    if _vietnamese_font():
        assert [word for word in TUITION_WORDS if word not in complete] == []
        assert "—" not in text
    assert [word for word in TUITION_WORDS if word in text] == []


def test_the_lesson_report_can_be_read_in_vietnamese(tmp_path) -> None:
    if not _vietnamese_font():
        pytest.skip("this computer has no font with Vietnamese letters")
    SessionReportGenerator().generate(tmp_path / "s.pdf", {
        "session": ReportedSession(
            7, "Đèn & <còi>", None, date(2025, 1, 3), None, None, None, "Completed"),
        "class": ReportedClass("Lớp Rô-bốt", "Khóa Lập trình"),
        "note": ReportedNote("Nối dây <đỏ> & đen", "Đúng tiến độ", "Sôi nổi", None, None, "Vẽ sơ đồ"),
        "attendance_summary": {"Present": 3, "Absent": 1}, "teacher_name": "Cô Quỳnh",
        "highlights": [ReportedHighlight(HighlightedStudent("Bưởi Đặng"), "PRAISE", "Giỏi <3", "Tự lắp")],
    })
    text = _text(tmp_path / "s.pdf")
    for expected in ("Lớp Rô-bốt", "Đèn & <còi>", "Nối dây <đỏ> & đen", "Cô Quỳnh", "Bưởi Đặng", "Giỏi <3"):
        assert expected in text, expected


@pytest.mark.parametrize("content", [None, b"", b"\x89PNG\r\n\x1a\nbroken", "cut"])
def test_a_missing_or_damaged_photo_does_not_prevent_the_report(tmp_path, content) -> None:
    photo = tmp_path / "me.png"
    if content == "cut":
        Image.effect_noise((200, 200), 90).save(photo)
        photo.write_bytes(photo.read_bytes()[:3000])
    elif content is not None:
        photo.write_bytes(content)
    write_student_report(tmp_path / "r.pdf", DATA, photo)
    assert "HS9001" in _text(tmp_path / "r.pdf")
    assert b"/Subtype /Image" not in (tmp_path / "r.pdf").read_bytes()


def test_two_reports_at_once_do_not_mix(tmp_path) -> None:
    """ReportLab keeps its fonts in module globals, so the reports take turns."""
    running, most, guard = [], [], threading.Lock()

    def watched(build):
        def run(*args):
            with guard:
                running.append(1)
                most.append(len(running))
            try:
                return build(*args)
            finally:
                running.pop()
        return run

    originals = student_report_generator._build_pdf, SessionReportGenerator._build
    errors = []

    def make(number: int) -> None:
        try:
            for turn in range(3):
                student = replace(DATA.student, student_code=f"HS{number}000{turn}")
                write_student_report(
                    tmp_path / f"{number}-{turn}.pdf", replace(DATA, student=student))
                SessionReportGenerator().generate(tmp_path / f"{number}-{turn}-s.pdf", {
                    "session": ReportedSession(
                        number, "x", None, date(2025, 1, 3), None, None, None, "Completed"),
                    "class": ReportedClass(f"Class{number}", None), "note": None,
                    "attendance_summary": {}, "teacher_name": "", "highlights": [],
                })
        except Exception as exc:
            errors.append(exc)

    student_report_generator._build_pdf = watched(originals[0])
    SessionReportGenerator._build = staticmethod(watched(originals[1]))
    try:
        threads = [threading.Thread(target=make, args=(number,)) for number in range(1, 5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(60)
    finally:
        student_report_generator._build_pdf = originals[0]
        SessionReportGenerator._build = staticmethod(originals[1])
    assert errors == [] and max(most) == 1 and len(most) == 24
    for number in range(1, 5):
        for turn in range(3):
            assert f"HS{number}000{turn}" in _text(tmp_path / f"{number}-{turn}.pdf")
            assert f"Class{number}" in _text(tmp_path / f"{number}-{turn}-s.pdf")
    assert session_report_generator.PDF_BUILD_LOCK is student_report_generator.PDF_BUILD_LOCK


# --- Spreadsheets ------------------------------------------------------------------------


@pytest.mark.parametrize(("value", "cell"), [
    ("=1+1", "'=1+1"), ("+84900", "'+84900"), ("-x", "'-x"), ("@SUM(A1)", "'@SUM(A1)"),
    ("  =1", "'  =1"), ("\t=1", "'\t=1"), ("Bưởi - Đặng", "Bưởi - Đặng"), ("", ""),
    (-5, -5), (Decimal("-1.5"), Decimal("-1.5")), (None, None),
])
def test_a_text_cell_never_starts_a_formula(value, cell) -> None:
    assert text_cell(value) == cell


FORMULA = "=HYPERLINK(1)"


def _row_of_formulas() -> StudentExportRow:
    return StudentExportRow(**{
        name: date(2015, 1, 2) if name == "date_of_birth" else FORMULA
        for name in StudentExportRow.__dataclass_fields__
    })


def test_no_text_of_a_student_list_starts_a_formula(tmp_path) -> None:
    write_students_excel([_row_of_formulas()], tmp_path / "s.xlsx")
    write_students_csv([_row_of_formulas()], tmp_path / "s.csv")
    sheet = openpyxl.load_workbook(tmp_path / "s.xlsx").active
    from_excel = [cell.value for cell in sheet[2]]
    assert all(cell.data_type != "f" for cell in sheet[2])
    with (tmp_path / "s.csv").open(encoding="utf-8-sig", newline="") as file:
        from_csv = list(csv.reader(file))[1]
    for row in (from_excel, from_csv):
        assert len(row) == len(EXPORT_HEADERS)
        assert row.count("'" + FORMULA) == len(EXPORT_HEADERS) - 1 and "2015-01-02" in row


def test_no_text_of_the_attendance_list_starts_a_formula() -> None:
    row = dict(
        student_code=FORMULA, student_name=FORMULA, class_name=FORMULA, required=4, present=1,
        absent=3, missing=0, attendance_rate=25.0, recording_rate=100.0,
    )
    text = MonthlyAttendanceExceptionService.to_csv([_AnyKey(row)])
    cells = list(csv.reader(io.StringIO(text)))[1]
    assert cells.count("'" + FORMULA) == 3 and FORMULA not in cells


class _AnyKey(dict):
    def __missing__(self, _key):
        return ""


def test_no_text_of_the_tuition_movements_starts_a_formula() -> None:
    zero = Decimal(0)
    dialog = SimpleNamespace(
        HEADERS=TuitionPeriodMovementDialog.HEADERS,
        report=SimpleNamespace(
            period_start=date(2025, 1, 1), period_end=date(2025, 1, 31), totals={},
            rows=[SimpleNamespace(
                enrollment_id=1, student_name=FORMULA, student_code="HS1", class_name=FORMULA,
                opening=zero, accrued=zero, received=zero, adjustments=Decimal("-5"), closing=None,
            )],
        ),
    )
    cells = list(csv.reader(io.StringIO(TuitionPeriodMovementDialog.to_csv(dialog))))[2]
    assert cells[1:3] == [f"'{FORMULA} (HS1)", "'" + FORMULA]
    assert "-5" in cells  # an amount stays a number
