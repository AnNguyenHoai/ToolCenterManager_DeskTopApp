"""TECH-110c: exports, PDF reports and the Excel import in the window, on a real server.

What server mode writes is compared with what the services of the local app write from
the same database.
"""

from __future__ import annotations

import csv
import io
import re
import threading
import zipfile
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import httpx
import openpyxl
import pytest
from PySide6.QtCore import QDate, QEvent, Qt
from PySide6.QtGui import QCloseEvent, QImage
from PySide6.QtPdf import QPdfDocument
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QPushButton,
)
from sqlalchemy import func, select

from centermanager.core.current_user import set_current_user
from centermanager.export.pdf.session_report_generator import SessionReportGenerator
from centermanager.export.pdf.student_report_generator import StudentReportGenerator
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.services.expense_service import ExpenseService, ExpenseTimelineService
from centermanager.services.income_service import IncomeService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionService
from centermanager.services.session_note_service import SessionNoteService
from centermanager.services.session_report_service import SessionReportService
from centermanager.services.session_service import SessionService
from centermanager.services.student_export_service import StudentExportService
from centermanager.services.student_highlight_service import StudentHighlightService
from centermanager.services.student_import_service import IMPORT_HEADERS
from centermanager.services.student_note_service import StudentNoteService
from centermanager.services.student_service import StudentService
from centermanager.services.timeline_service import TimelineService
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT, UNSUPPORTED_TEXT
from centermanager.ui.file_transfer import RETRY_LABEL
from centermanager.ui.students.student_import_dialog import StudentImportDialog
from test_files import PDF

RPC = "/api/v1/rpc"
EXPORTS = "/api/v1/exports/"


def _until(condition, seconds: float = 20) -> None:
    for _ in range(int(seconds * 100)):
        if condition():
            return
        QTest.qWait(10)
    raise AssertionError("it did not happen")


def _by_text(widget, text: str) -> QPushButton:
    return next(button for button in widget.findChildren(QPushButton) if button.text() == text)


def pdf_text(path: Path) -> str:
    document = QPdfDocument()
    assert document.load(str(path)) == QPdfDocument.Error.None_
    text = "\n".join(
        document.getAllText(page).text() for page in range(document.pageCount())
    )
    document.close()
    return re.sub(r"\d\d/\d\d/\d{4} \d\d:\d\d", "<now>", text)


@pytest.fixture
def open_as(desktop, monkeypatch, tmp_path):
    """The window of a role. ``on_request`` can act in place of the server for one name."""

    def open_window(role: str = "admin"):
        opened = desktop(role)
        send = opened.transport.request
        opened.on_request, opened.calls, opened.unknown, opened.asked = {}, [], [], []
        opened.target = tmp_path / "out"

        def request(method, path, **kwargs):
            if path == RPC:
                name = "{service}.{method}".format(**kwargs["json"])
            else:
                name = path.removeprefix(EXPORTS)
            opened.calls.append(name)
            answer = opened.on_request.get(name)
            if answer is not None:
                return answer(lambda: send(method, path, **kwargs))
            return send(method, path, **kwargs)

        def choose_target(_parent, _title, proposed, *_args):
            opened.asked.append(proposed)
            return str(opened.target), ""

        monkeypatch.setattr(opened.transport, "request", request)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(choose_target))
        monkeypatch.setattr(
            type(opened.window), "show_outcome_unknown",
            lambda _window, text: opened.unknown.append(text),
        )
        return opened

    return open_window


def _export_students(opened, monkeypatch, mode: int):
    page = opened.student.list_page
    opened.window._on_workspace_selected("student")
    opened.student.navigate_to("students")
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(
        lambda _parent, _title, _label, modes, *_args: (modes[mode], True)))
    page.export_btn.click()
    return page


def _saved(line) -> bool:
    return not line.busy and line.text().startswith("Đã lưu")


def _local(factory, tmp_path) -> SimpleNamespace:
    """The services of the local app on the database of the server."""
    permissions, timeline = PermissionService(factory), TimelineService(factory)
    students = StudentService(factory, timeline, attachments_root=tmp_path)
    classes = ClassService(factory)
    sessions = SessionService(factory)
    attendance = AttendanceService(factory, timeline, permissions)
    incomes = IncomeService(factory, students, classes, timeline, permissions)
    return SimpleNamespace(
        students=students, incomes=incomes,
        expenses=ExpenseService(factory, ExpenseTimelineService(factory), permissions),
        exports=StudentExportService(factory),
        attendance_rows=MonthlyAttendanceExceptionService(factory),
        student_report=StudentReportGenerator(
            students, ParentService(factory), attendance, sessions,
            StudentNoteService(factory), OutstandingService(factory), incomes,
        ),
        session_report=SessionReportService(
            sessions, SessionNoteService(factory, sessions), attendance, classes,
            StudentHighlightService(factory, sessions, None), SessionReportGenerator(),
        ),
    )


def _students_matching(local, selection: dict) -> list[Student]:
    """The students as the local list page collects them."""
    rows, total = [], 1
    while len(rows) < total:
        page, total = local.students.search_students_page(
            page=len(rows) // 250 + 1, per_page=250, **selection)
        rows += page
    return rows


def _cells(path: Path) -> list[tuple]:
    book = openpyxl.load_workbook(path)
    return [tuple(cell.value for cell in row) for row in book.active.iter_rows()]


# --- Buttons by permission ------------------------------------------------------------


REPORT_ROLES = {"admin", "manager", "teacher"}


@pytest.mark.parametrize("role", ["admin", "manager", "teacher", "reception"])
def test_the_buttons_follow_the_permissions(open_as, role: str) -> None:
    opened = open_as(role)
    student, class_ = opened.student, opened.class_
    page = opened.open_student(opened.ids.student)
    buttons = {
        student.dashboard_page.import_btn: {"admin", "manager"},
        student.dashboard_page.export_btn: {"admin", "manager"},
        student.list_page.import_btn: {"admin", "manager"},
        student.list_page.export_btn: {"admin", "manager"},
        page.quick_actions.export_pdf_btn: REPORT_ROLES,
        page.report_list_widget.export_btn: REPORT_ROLES,
    }
    if role in REPORT_ROLES:
        schedule = opened.open_class(opened.ids.class_).schedule_widget
        buttons[_by_text(schedule, "Export PDF")] = REPORT_ROLES
        buttons[class_.monthly_attendance_page.export_btn] = REPORT_ROLES
    for button, roles in buttons.items():
        assert button.isEnabled() is (role in roles), button.text()
        assert (button.toolTip() == NOT_PERMITTED_TEXT) is (role not in roles), button.text()
    # It does nothing in the local app either.
    assert not student.analytics_page.export_btn.isEnabled()
    assert student.analytics_page.export_btn.toolTip() == UNSUPPORTED_TEXT
    # The reports tab says that nothing is stored, and promises no automatic report.
    assert "không lưu lịch sử" in page.report_list_widget.list_widget.item(0).text()


@pytest.mark.parametrize("role", ["admin", "manager", "finance"])
def test_the_finance_staff_may_export_vouchers(open_as, role: str) -> None:
    opened = open_as(role)
    for page_id in ("income", "expense"):
        page = opened.open_finance(page_id, opened.ids.lesson_day)
        assert page.zip_export_btn.isEnabled()


# --- The same content as in the local app -------------------------------------------------


def test_the_student_lists_equal_those_of_the_local_app(open_as, monkeypatch, tmp_path) -> None:
    opened = open_as("manager")
    with opened.factory() as db:
        student = db.get(Student, opened.ids.student)
        student.notes, student.preferred_name = "=1+1", "-Ấu"
        db.commit()
    local = _local(opened.factory, tmp_path)

    opened.target = tmp_path / "all"  # the suffix is added
    page = _export_students(opened, monkeypatch, 0)
    everybody = _students_matching(local, page._shown_selection())
    _until(lambda: _saved(page.transfer))
    assert re.fullmatch(r"students_\d{8}_\d{6}\.xlsx", opened.asked[0])
    expected = local.exports.export_excel(everybody, tmp_path / "local.xlsx")
    rows = _cells(tmp_path / "all.xlsx")
    assert rows == _cells(expected) and len(rows) == len(everybody) + 1 > 20
    assert any("'=1+1" in row and "'-Ấu" in row for row in rows)

    opened.target = tmp_path / "active.xlsx"
    _export_students(opened, monkeypatch, 1)
    monkeypatch.setattr(QInputDialog, "getItem", staticmethod(
        lambda _parent, _title, _label, modes, *_args: (modes[2], True)))
    _until(lambda: _saved(page.transfer) and "active" in page.transfer.text())
    expected = local.exports.export_all_active(tmp_path / "local_active.xlsx")
    assert _cells(opened.target) == _cells(expected)

    ids = [opened.ids.student, everybody[-1].id]
    page._selected_ids = set(ids)
    opened.target = tmp_path / "some.csv"
    page.export_students()
    _until(lambda: _saved(page.transfer) and "some" in page.transfer.text())
    chosen = [local.students.get_student(id_) for id_ in ids]
    expected = local.exports.export_csv(chosen, tmp_path / "local.csv")
    assert sorted(opened.target.read_bytes().splitlines()) == sorted(
        expected.read_bytes().splitlines())
    assert opened.messages == []


def test_the_filtered_export_holds_what_the_filters_select(
    open_as, monkeypatch, tmp_path
) -> None:
    opened = open_as("manager")
    page = opened.student.list_page
    opened.window._on_workspace_selected("student")
    opened.student.navigate_to("students")
    with opened.factory() as db:
        code = db.get(Student, opened.ids.student).student_code
    page.search_bar.setText(code)
    opened.target = tmp_path / "found.xlsx"
    _export_students(opened, monkeypatch, 0)
    _until(lambda: _saved(page.transfer))
    assert [row[0] for row in _cells(opened.target)[1:]] == [code]

    # An advanced filter selects students that the toolbar cannot describe.
    page.search_bar.setText("")
    page._advanced_filter_active, page._advanced_filter_criteria = True, object()
    page._filtered = [SimpleNamespace(id=opened.ids.student)]
    opened.target = tmp_path / "advanced.xlsx"
    _export_students(opened, monkeypatch, 0)
    _until(lambda: _saved(page.transfer) and "advanced" in page.transfer.text())
    assert [row[0] for row in _cells(opened.target)[1:]] == [code]


@pytest.mark.parametrize("role", ["admin", "teacher"])
def test_the_student_report_equals_the_local_one_and_hides_tuition(
    open_as, tmp_path, role: str
) -> None:
    opened = open_as(role)
    page = opened.open_student(opened.ids.student)
    opened.target = tmp_path / "report.pdf"
    page.quick_actions.export_pdf_btn.click()
    _until(lambda: _saved(page.report_transfer))
    with opened.factory() as db:
        student = db.get(Student, opened.ids.student)
    assert opened.asked[0].startswith(student.student_code)
    assert re.search(r"_\d{8}\.pdf$", opened.asked[0])

    if role == "teacher":  # who gets no report at all in the local app
        with opened.factory() as db:
            set_current_user(db.scalar(select(User).where(User.username == "admin")))
    local = _local(opened.factory, tmp_path).student_report
    expected = pdf_text(local.generate(opened.ids.student, tmp_path / "local.pdf"))
    found = pdf_text(opened.target)
    assert student.full_name in found and "THÔNG TIN HỌC SINH" in found
    assert "VND" in expected and "HỌC PHÍ" in expected
    if role == "admin":
        assert found == expected
        return
    # Everything but the whole section, so not even a zero or a dash tells of it.
    begin = expected.index("THÔNG TIN HỌC PHÍ")
    end = expected.index("ĐIỂM DANH GẦN ĐÂY")
    assert found.split() == (expected[:begin] + expected[end:]).split()
    for word in ("VND", "HỌC PHÍ", "Học phí", "đã đóng", "Còn nợ", "Trả trước"):
        assert word not in found


def test_the_report_holds_the_photo_and_survives_a_lost_one(open_as, tmp_path) -> None:
    opened = open_as()
    picture = tmp_path / "me.png"
    image = QImage(200, 200, QImage.Format.Format_RGB32)
    image.fill("red")
    assert image.save(str(picture))
    opened.window._student_service.set_profile_image(opened.ids.student, picture)
    photo = f"/api/v1/files/student_photo/{opened.ids.student}"
    opened.on_request[photo] = lambda _send: httpx.Response(404)
    page = opened.open_student(opened.ids.student)
    holds_picture = {}
    for name in ("without", "with"):
        opened.target = tmp_path / f"{name}.pdf"
        page.quick_actions.export_pdf_btn.click()
        _until(lambda: _saved(page.report_transfer) and name in page.report_transfer.text())
        holds_picture[name] = b"/Subtype /Image" in opened.target.read_bytes()
        opened.on_request.clear()
    assert photo in opened.calls
    assert holds_picture == {"without": False, "with": True}


def test_the_lesson_report_equals_the_local_one(open_as, tmp_path) -> None:
    opened = open_as("teacher")
    schedule = opened.open_class(opened.ids.class_).schedule_widget
    opened.target = tmp_path / "lesson.pdf"
    schedule._export_session_pdf(opened.ids.session)
    _until(lambda: _saved(schedule.transfer))
    local = _local(opened.factory, tmp_path).session_report
    SessionReportGenerator().generate(
        tmp_path / "local.pdf", local.get_session_report_data(opened.ids.session)
    )
    found = pdf_text(opened.target)
    assert found == pdf_text(tmp_path / "local.pdf") and len(found) > 100
    assert opened.asked[0].endswith(".pdf")


def test_the_attendance_list_equals_the_local_one(open_as, tmp_path) -> None:
    opened = open_as("teacher")
    opened.window._on_workspace_selected("class")
    page = opened.class_.monthly_attendance_page
    page.year.setValue(opened.ids.lesson_day.year)
    page.month.setValue(opened.ids.lesson_day.month)
    page.threshold.setValue(100)
    opened.target = tmp_path / "attendance.csv"
    page.export_btn.click()
    _until(lambda: _saved(page.transfer))
    service = _local(opened.factory, tmp_path).attendance_rows
    expected = service.to_csv(service.list_rows(
        year=opened.ids.lesson_day.year, month=opened.ids.lesson_day.month, class_id=None,
        minimum_rate=100.0, issue="ALL",
    ), service.list_sessions(
        year=opened.ids.lesson_day.year, month=opened.ids.lesson_day.month, class_id=None,
    ))
    assert "Completed Sessions With Missing Attendance" in expected
    assert opened.target.read_bytes() == expected.encode("utf-8-sig")
    assert len(expected.splitlines()) > 1


@pytest.mark.parametrize("page_id", ["income", "expense"])
def test_the_voucher_zip_holds_the_local_list_and_the_files(
    open_as, tmp_path, page_id: str
) -> None:
    opened = open_as("finance")
    with opened.factory.begin() as db:
        db.query(FinanceAttachment).delete()  # the seeded vouchers have no files
    voucher = tmp_path / "Biên lai.pdf"
    voucher.write_bytes(PDF + page_id.encode())
    page = opened.open_finance(page_id, opened.ids.lesson_day)
    begin = page.date_from_edit if page_id == "income" else page.date_from
    begin.setDate(QDate(2020, 1, 1))
    if page_id == "income":
        opened.window._income_service.create_income(
            Decimal("250000"), "Tuition", "CASH", opened.ids.lesson_day,
            student_id=opened.ids.student, class_id=opened.ids.class_,
            enrollment_id=opened.ids.enrollment, note="=SUM(A1)",
            invoice_status="INVOICED",
        )
        page.refresh()
        with opened.factory() as db:
            entity = db.scalar(select(func.max(Income.id)))
    else:
        entity = opened.ids.expense
    opened.window._attachment_service.add_attachment(page_id.upper(), entity, voucher)
    opened.target = tmp_path / "vouchers.zip"
    page.zip_export_btn.click()
    _until(lambda: _saved(page.transfer))

    with zipfile.ZipFile(opened.target) as archive:
        names = archive.namelist()
        listed = archive.read("transactions.csv").decode("utf-8-sig")
        assert archive.read(names[1]) == voucher.read_bytes()
    assert len(names) == 2 and f"{page_id.upper()}_{entity}/" in names[1]
    assert len(list(csv.reader(io.StringIO(listed)))) >= 2
    assert page_id == "expense" or "'=SUM(A1)" in listed
    # The CSV button beside it writes the same list, and so does the local app.
    local = _local(opened.factory, tmp_path)
    order = dict(
        finance_period_start=page._period_start, sort_by=page._sort_by,
        ascending=page._sort_ascending,
    )
    if page_id == "expense":
        content, _count = local.expenses.export_expenses_csv_text(**page._filter_kwargs(), **order)
    else:
        content = local.incomes.export_incomes_csv(**page._filter_kwargs(), **order)
    assert listed == content


# --- While it runs, and when it fails ---------------------------------------------------


def test_the_window_works_while_a_report_is_made(open_as, monkeypatch, tmp_path) -> None:
    from centermanager.export.pdf import student_report_generator as generator

    opened = open_as()
    page = opened.open_student(opened.ids.student)
    go_on, build, threads = threading.Event(), generator._build_pdf, []

    def slow(*args) -> None:
        threads.append(threading.current_thread())
        assert go_on.wait(20)
        build(*args)

    monkeypatch.setattr(generator, "_build_pdf", slow)
    opened.target = tmp_path / "report.pdf"
    page.quick_actions.export_pdf_btn.click()  # returns although nothing is made yet
    _until(lambda: threads)
    assert threads[0] is not threading.main_thread()
    line = page.report_transfer
    assert line.isVisible() and line.text() == "Đang tạo “report.pdf”…"
    assert not page.quick_actions.export_pdf_btn.isEnabled()
    assert not page.report_list_widget.export_btn.isEnabled()
    # Other work goes on meanwhile, and does not unlock the buttons.
    opened.window._student_service.get_student(opened.ids.student)
    page.refresh_current_student()
    assert not page.quick_actions.export_pdf_btn.isEnabled() and not opened.target.exists()
    go_on.set()
    _until(lambda: _saved(line))
    assert page.quick_actions.export_pdf_btn.isEnabled()
    assert page.report_list_widget.export_btn.isEnabled()


def test_screens_and_exports_may_call_the_server_at_the_same_time(
    open_as, monkeypatch, tmp_path
) -> None:
    """The proxies, the sign-in and the observer are shared with the GUI thread."""
    opened = open_as()
    page = opened.open_student(opened.ids.student)
    list_page, lesson = opened.student.list_page, opened.class_.monthly_attendance_page
    student_service = opened.window._student_service
    expected = student_service.get_student(opened.ids.student).student_code
    opened.backend.auth._access_token = "expired"  # both sides have to renew the sign-in
    for round_ in range(5):
        opened.target = tmp_path / f"{round_}.pdf"
        page.quick_actions.export_pdf_btn.click()
        opened.target = tmp_path / f"{round_}.csv"
        lesson.export_btn.click()
        opened.target = tmp_path / f"{round_}.xlsx"
        monkeypatch.setattr(QInputDialog, "getItem", staticmethod(
            lambda _p, _t, _l, modes, *_a: (modes[0], True)))
        list_page.export_students()
        lines = [page.report_transfer, lesson.transfer, list_page.transfer]
        while any(line.busy for line in lines):
            assert student_service.get_student(opened.ids.student).student_code == expected
            QApplication.processEvents()
        assert [line.text().startswith("Đã lưu") for line in lines] == [True] * 3, [
            line.text() for line in lines]
    texts = {pdf_text(tmp_path / f"{n}.pdf") for n in range(5)}
    assert len(texts) == 1 and expected in texts.pop()
    assert len({str(_cells(tmp_path / f"{n}.xlsx")) for n in range(5)}) == 1
    assert opened.messages == []


def test_cancelling_the_choice_of_a_file_does_nothing(open_as, monkeypatch) -> None:
    opened = open_as()
    page = opened.open_student(opened.ids.student)
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *_a, **_k: ("", "")))
    opened.calls.clear()
    page.quick_actions.export_pdf_btn.click()
    assert opened.calls == [] and not page.report_transfer.isVisible()


def test_nobody_selected_is_said_in_the_line(open_as, monkeypatch) -> None:
    opened = open_as()
    page = _export_students(opened, monkeypatch, 2)
    assert "chọn ít nhất một học sinh" in page.transfer.text()
    assert opened.asked == []


def test_a_failed_export_leaves_the_old_file_and_can_be_repeated(
    open_as, monkeypatch, tmp_path
) -> None:
    opened = open_as()
    opened.target = tmp_path / "list.xlsx"
    opened.target.write_bytes(b"the last export")
    name = "StudentExportService.list_rows"
    opened.on_request[name] = lambda _send: httpx.Response(
        500, json={"error": {"type": "INTERNAL_ERROR"}})
    page = _export_students(opened, monkeypatch, 0)
    _until(lambda: "Chưa xuất được" in page.transfer.text())
    assert "máy chủ gặp lỗi" in page.transfer.text()
    assert opened.target.read_bytes() == b"the last export"
    assert page.export_btn.isEnabled()
    opened.on_request.clear()
    assert page.transfer.retry_button.text() == RETRY_LABEL
    page.transfer.retry_button.click()
    _until(lambda: _saved(page.transfer))
    assert len(_cells(opened.target)) > 20
    assert len(opened.asked) == 1 and opened.messages == []


def test_a_target_that_cannot_be_written_is_named(open_as, monkeypatch, tmp_path) -> None:
    opened = open_as()
    opened.target = tmp_path / "folder.xlsx"
    opened.target.mkdir()  # like a file that Excel keeps open: it cannot be replaced
    page = _export_students(opened, monkeypatch, 0)
    _until(lambda: "không ghi được" in page.transfer.text())
    assert str(opened.target) in page.transfer.text()
    assert not page.transfer.retry_button.isVisible()
    assert list(tmp_path.glob("*.xlsx")) == [opened.target]


@pytest.mark.parametrize("page_id", ["income", "expense"])
def test_a_missing_voucher_and_a_lost_connection_leave_no_zip(
    open_as, tmp_path, page_id: str
) -> None:
    opened = open_as("admin")
    page = opened.open_finance(page_id, opened.ids.lesson_day)
    begin = page.date_from_edit if page_id == "income" else page.date_from
    begin.setDate(begin.date().addYears(-5))
    opened.target = tmp_path / "vouchers.zip"

    def cut_off(send):
        raise httpx.ReadError("the line broke")

    opened.on_request[f"{page_id}_vouchers"] = cut_off
    page.zip_export_btn.click()
    _until(lambda: "mất kết nối" in page.transfer.text())
    assert page.transfer.retry_button.isVisible() and not opened.target.exists()
    assert list(tmp_path.iterdir()) == []
    assert opened.unknown == []  # reading saves nothing, so nothing is uncertain


# --- Excel import ---------------------------------------------------------------------------


def _excel(path: Path, *rows) -> Path:
    book = openpyxl.Workbook()
    book.active.append(list(IMPORT_HEADERS))
    for row in rows:
        book.active.append((list(row) + [None] * 8)[:8])
    book.save(path)
    return path


def _open_import(opened, monkeypatch, path: Path, question=True):
    """The dialog as the button opens it; the test goes on while it is open."""
    questions = []

    def ask(_parent, title, text, *_args):
        questions.append(text)
        return answer

    answer = QMessageBox.StandardButton.Yes if question else QMessageBox.StandardButton.No
    monkeypatch.setattr(QMessageBox, "question", staticmethod(ask))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *_args, **_kwargs: (str(path), "")))
    dialog = StudentImportDialog(opened.window._import_service, parent=opened.window)
    dialog.questions = questions
    dialog.show()
    dialog.browse_btn.click()
    return dialog


def _students(opened) -> int:
    with opened.factory() as db:
        return db.scalar(select(func.count()).select_from(Student))


def test_an_import_asks_first_and_says_who_was_skipped(open_as, monkeypatch, tmp_path) -> None:
    opened = open_as("manager")
    with opened.factory() as db:
        known = db.get(Student, opened.ids.student)
        known.student_code, known.date_of_birth = "HS7000", date(2014, 5, 6)
        db.commit()
        code, name = known.student_code, known.full_name
    before = _students(opened)
    path = _excel(
        tmp_path / "new.xlsx",
        (code, "Người khác"),
        (None, name, None, datetime(2014, 5, 6)),
        ("HS7001", "Trần Thị Bưởi", "Bưởi", datetime(2015, 2, 3), "Female", "ACTIVE", "L1", "=1"),
    )
    dialog = _open_import(opened, monkeypatch, path)
    dialog.import_btn.click()
    _until(lambda: "Đã nhập 2 học sinh" in dialog.transfer.text())
    assert len(dialog.questions) == 1
    question = dialog.questions[0]
    assert "Sẽ nhập 2 học sinh" in question and "Bỏ qua 1 dòng" in question
    assert "1 dòng trùng cả họ tên và ngày sinh" in question and "(dòng 3)" in question
    assert f"Code “{code}” đã có" in dialog.log_text.toPlainText()
    assert _students(opened) == before + 2
    assert not dialog.import_btn.isEnabled()  # until another file is chosen
    # The server got the rows; neither the file nor its path left this computer.
    assert opened.calls.count("StudentImportService.import_rows") == 1
    dialog.close_btn.click()
    assert dialog.result() == QDialog.DialogCode.Accepted
    assert opened.unknown == []


def test_saying_no_imports_nothing(open_as, monkeypatch, tmp_path) -> None:
    opened = open_as()
    dialog = _open_import(
        opened, monkeypatch, _excel(tmp_path / "new.xlsx", (None, "Ai đó")), question=False)
    dialog.import_btn.click()
    _until(lambda: dialog.questions and not dialog.transfer.busy)
    QTest.qWait(50)
    assert "StudentImportService.import_rows" not in opened.calls
    assert dialog.import_btn.isEnabled()
    dialog.close_btn.click()
    assert dialog.result() == QDialog.DialogCode.Rejected


def test_a_wrong_file_is_refused_before_anything_is_sent(open_as, monkeypatch, tmp_path) -> None:
    opened = open_as()
    path = _excel(tmp_path / "new.xlsx", (None, "Ai đó"), (None, None, "Không tên"))
    dialog = _open_import(opened, monkeypatch, path)
    dialog.import_btn.click()
    _until(lambda: "sửa các lỗi" in dialog.transfer.text())
    assert "Dòng 3" in dialog.log_text.toPlainText() and dialog.questions == []
    path.write_bytes(b"not an Excel file")
    dialog.import_btn.click()
    _until(lambda: "Chưa nhập học sinh nào: " in dialog.transfer.text())
    path.unlink()
    dialog.import_btn.click()
    _until(lambda: not dialog.transfer.busy)
    assert "Chưa nhập học sinh nào" in dialog.transfer.text()
    assert not [call for call in opened.calls if call.startswith("StudentImport")]


def test_a_file_that_was_imported_before_has_nothing_to_import(
    open_as, monkeypatch, tmp_path
) -> None:
    opened = open_as()
    with opened.factory.begin() as db:
        db.get(Student, opened.ids.student).student_code = "HS7000"
    dialog = _open_import(opened, monkeypatch, _excel(tmp_path / "old.xlsx", ("HS7000", "Ai đó")))
    dialog.import_btn.click()
    _until(lambda: "không có gì để nhập" in dialog.transfer.text())
    assert dialog.questions == []


def test_the_dialog_stays_open_until_the_server_answered(open_as, monkeypatch, tmp_path) -> None:
    opened = open_as()
    go_on = threading.Event()

    def slow(send):
        assert go_on.wait(20)
        return send()

    opened.on_request["StudentImportService.import_rows"] = slow
    dialog = _open_import(opened, monkeypatch, _excel(tmp_path / "new.xlsx", (None, "Ai đó")))
    dialog.import_btn.click()
    _until(lambda: "Đang nhập" in dialog.transfer.text())
    assert not any(
        button.isEnabled() for button in (dialog.browse_btn, dialog.import_btn, dialog.close_btn))
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    dialog.close()
    event = QCloseEvent()
    QApplication.sendEvent(dialog, event)
    assert event.type() == QEvent.Type.Close and not event.isAccepted() and dialog.isVisible()
    go_on.set()
    _until(lambda: "Đã nhập 1" in dialog.transfer.text())
    dialog.close()
    assert not dialog.isVisible() and dialog.result() == QDialog.DialogCode.Accepted


def test_a_lost_answer_is_called_uncertain_and_never_sent_again(
    open_as, monkeypatch, tmp_path
) -> None:
    opened = open_as()
    before = _students(opened)

    def lose(send):
        send()
        raise httpx.ReadError("lost")

    opened.on_request["StudentImportService.import_rows"] = lose
    dialog = _open_import(opened, monkeypatch, _excel(tmp_path / "new.xlsx", (None, "Ai đó")))
    dialog.import_btn.click()
    _until(lambda: "Chưa chắc đã lưu" in dialog.transfer.text())
    assert "xem danh sách học sinh trước khi nhập lại" in dialog.transfer.text()
    assert not dialog.import_btn.isEnabled() and not dialog.transfer.retry_button.isVisible()
    QTest.qWait(200)
    assert opened.calls.count("StudentImportService.import_rows") == 1
    assert _students(opened) == before + 1
    assert opened.unknown == [] and opened.messages == []  # one message, that of the dialog
    dialog.close()
    assert dialog.outcome_unknown and dialog.result() == QDialog.DialogCode.Accepted


def test_a_connection_lost_before_the_import_says_that_nothing_was_saved(
    open_as, monkeypatch, tmp_path
) -> None:
    opened = open_as()

    def refuse(_send):
        raise httpx.ConnectError("refused")

    opened.on_request["StudentImportService.preview_rows"] = refuse
    dialog = _open_import(opened, monkeypatch, _excel(tmp_path / "new.xlsx", (None, "Ai đó")))
    dialog.import_btn.click()
    _until(lambda: "Chưa nhập học sinh nào: mất kết nối" in dialog.transfer.text())
    assert dialog.import_btn.isEnabled() and dialog.questions == []


@pytest.mark.parametrize("lost", [False, True])
def test_the_list_shows_the_new_students_and_claims_no_success_when_unsure(
    open_as, monkeypatch, tmp_path, lost: bool
) -> None:
    opened = open_as()
    page = opened.student.list_page
    opened.window._on_workspace_selected("student")
    opened.student.navigate_to("dashboard")
    if lost:
        def lose(send):
            send()
            raise httpx.ReadError("lost")
        opened.on_request["StudentImportService.import_rows"] = lose
    path = _excel(tmp_path / "new.xlsx", ("HS7777", "Người Mới Tinh"))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *_args, **_kwargs: (str(path), "")))
    said = []
    monkeypatch.setattr(page._feedback, "success", lambda text, **_kw: said.append(text))

    def use(dialog) -> int:
        dialog.show()
        dialog.browse_btn.click()
        dialog.import_btn.click()
        _until(lambda: "Đã nhập" in dialog.transfer.text() or "Chưa chắc" in dialog.transfer.text())
        dialog.close_btn.click()
        return dialog.result()

    monkeypatch.setattr(StudentImportDialog, "exec", use)
    opened.student.dashboard_page.import_btn.click()
    assert opened.student.content_stack.currentWidget() is page
    page.search_bar.setText("HS7777")
    page.refresh()
    assert [student.full_name for student in page._filtered] == ["Người Mới Tinh"]
    assert said == ([] if lost else ["Student import completed"])
