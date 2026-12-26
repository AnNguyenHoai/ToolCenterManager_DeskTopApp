"""BUG-039 (Issue #123): only a taught session has an actual date; empty dates stay empty."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QDate, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QDialog, QMessageBox
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import Clock, get_clock, set_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.permission_guard import PermissionGuard
from centermanager.database.engine import create_engine_for_path
from centermanager.models.assessment import Assessment
from centermanager.models.class_ import Class
from centermanager.models.employee import Employee
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.enrollment import Enrollment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.teacher import Teacher
from centermanager.services import (
    assessment_service, class_service, employee_service, session_service, teacher_service,
)
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.services.employee_service import EmployeeService
from centermanager.services.enrollment_service import EnrollmentService
from centermanager.services.enrollment_transfer_service import EnrollmentTransferService
from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.permission_service import PermissionService
from centermanager.services.session_service import SessionService, SessionValidationError
from centermanager.services.student_service import StudentService
from centermanager.services.teacher_service import TeacherService
from centermanager.services.tuition_accrual_service import TuitionAccrualService
from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.employee_workspace.employee_list_page import EmployeeProfileDialog
from centermanager.ui.employee_workspace.employee_workspace_shell import LazyEmployeeProfileDialog
from centermanager.ui.employee_workspace.employee_working_time_widget import (
    WorkingTimeBookingDialog,
)
from centermanager.ui.session.session_dialog import SessionDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager.ui.teacher_workspace.teacher_form_dialog import TeacherFormDialog

TODAY = date(2026, 12, 26)
LATER = date(2027, 1, 9)
MADE_UP = date(2000, 1, 1)
FEE = Decimal(100_000)
ADMIN = SimpleNamespace(
    id=1, username="admin", full_name="Admin", role=SimpleNamespace(name="admin"),
    permissions={
        "finance.view", "student.update", "employee.update", "employee.view.all",
        "enrollment.manage",
    },
)


def ago(days: int) -> date:
    return TODAY - timedelta(days=days)


@pytest.fixture
def center(test_db_path, monkeypatch, qtbot):
    """One class of 4 sessions at 100,000 and one student who joined it."""
    monkeypatch.setattr(PermissionGuard, "require", lambda self, name, user=None: None)
    shown: list[str] = []
    for kind in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(
            lambda _parent, _title, text, *_rest: shown.append(text)))
    journal: list[str] = []
    for module in (assessment_service, class_service, employee_service, session_service,
                   teacher_service):
        monkeypatch.setattr(
            module, "record_for_active_write",
            lambda *_args, **kwargs: journal.append(f"{kwargs['module']}.{kwargs['action']}"))
    monkeypatch.setattr(
        StudentService, "_record_recovery_change",
        lambda _self, _db, _student, action, *_args: journal.append(f"student.{action}"))
    previous = get_clock()
    set_clock(Clock(lambda: datetime.combine(TODAY, time(9)), lambda: TODAY))
    engine = create_engine_for_path(test_db_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        student = Student(student_code="HS001", full_name="Student", status="ACTIVE")
        classes = [
            Class(name=name, course="Python", start_date=ago(60), capacity=9, status="ACTIVE",
                  course_fee=4 * int(FEE), planned_sessions=4, sessions_per_week=1,
                  duration_months=1)
            for name in ("ONE", "TWO")
        ]
        db.add_all([student, *classes, FinancePeriod(
            duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1))])
        db.flush()
        ids = SimpleNamespace(student=student.id, one=classes[0].id, two=classes[1].id)
    sessions = SessionService(factory)

    def add(row):
        with factory.begin() as db:
            db.add(row)
            db.flush()
            return row.id

    def lesson(number: int, scheduled: date, actual=None, status="Scheduled", **values) -> int:
        """A stored row, also one that the service would refuse today."""
        return add(Session(
            class_id=ids.one, session_number=number, title="Lesson", scheduled_date=scheduled,
            actual_date=actual, status=status, **values))

    def stored(model, key) -> dict:
        with factory() as db:
            row = db.get(model, key)
            return {column.key: getattr(row, column.key) for column in model.__table__.columns}

    def form(key=None) -> SessionDialog:
        dialog = SessionDialog(sessions, ids.one, key)
        qtbot.addWidget(dialog)
        return dialog

    def enroll() -> int:
        return EnrollmentService(factory).enroll(
            ids.student, ids.one, ago(60), enrolled_from_session=1, actor=ADMIN).id

    def owed(enrollment_id: int, on: date = TODAY) -> Decimal:
        with factory() as db:
            rows = db.query(Session).filter_by(class_id=ids.one).all()
            return TuitionAccrualService.calculate_from_records(
                db.get(Enrollment, enrollment_id), rows, on).net_accrued

    with CurrentUserContext(ADMIN):
        yield SimpleNamespace(
            factory=factory, ids=ids, sessions=sessions, add=add, lesson=lesson, stored=stored,
            form=form, enroll=enroll, owed=owed, shown=shown, journal=journal, qtbot=qtbot)
    set_clock(previous)
    engine.dispose()


def _accepted(dialog) -> bool:
    return dialog.result() == QDialog.DialogCode.Accepted


# --- The three rows of the Issue -----------------------------------------------------------


def test_a_session_created_for_a_later_day_has_no_actual_date_and_costs_nothing(center) -> None:
    enrollment = center.enroll()
    form = center.form()
    form.title_edit.setText("Later")
    form.date_edit.setDate(QDate(LATER.year, LATER.month, LATER.day))
    form.save_btn.click()
    assert _accepted(form)
    row = center.sessions.get_sessions_for_class(center.ids.one)[0]
    assert (row.scheduled_date, row.actual_date) == (LATER, None)

    with pytest.raises(SessionValidationError, match="09/01/2027 chưa tới"):
        center.sessions.complete_scheduled_session(row.id)
    form = center.form(row.id)
    form.status_combo.setCurrentText("Completed")
    form.save_btn.click()
    assert not _accepted(form) and "chưa tới" in center.shown[-1]
    assert center.stored(Session, row.id)["status"] == "Scheduled"
    assert center.owed(enrollment) == 0


@pytest.mark.parametrize("actual", [None, MADE_UP, TODAY])
def test_editing_the_topic_changes_only_the_topic(center, actual) -> None:
    key = center.lesson(1, LATER, actual)
    before = center.stored(Session, key)
    form = center.form(key)
    form.topic_edit.setText("Loops")
    form.save_btn.click()
    assert _accepted(form)
    after = center.stored(Session, key)
    changed = {name for name in before if before[name] != after[name]}
    assert changed - {"updated_at"} == {"lesson_topic"}


def test_a_coming_session_from_the_form_does_not_block_a_restore(center) -> None:
    enrollment = center.enroll()
    service = EnrollmentService(center.factory)
    service.withdraw(enrollment, ago(10))
    with center.factory.begin() as db:  # as the old form left it five days ago
        db.add(Session(class_id=center.ids.one, session_number=1, title="Coming",
                       scheduled_date=LATER, actual_date=ago(5), status="Scheduled"))
    assert service.preview_restore(enrollment)["waived_sessions"] == []
    assert service.restore(enrollment, reason="Back", actor=ADMIN).status == "ACTIVE"


# --- The form ------------------------------------------------------------------------------


STORED = {
    "coming": (LATER, None, "Scheduled", time(8), time(10)),
    "without times": (LATER, None, "Scheduled", None, None),
    "half the times": (LATER, None, "Scheduled", time(8), None),
    "coming, made-up date": (LATER, ago(3), "Scheduled", time(8), time(10)),
    "postponed": (ago(3), MADE_UP, "Postponed", time(8), time(10)),
    "cancelled": (ago(3), ago(3), "Cancelled", None, None),
    "taught": (ago(3), ago(2), "Completed", time(8), time(10)),
    "taught, no date": (ago(3), None, "Completed", None, None),
    "taught in 2000": (ago(3), MADE_UP, "Completed", time(8), time(10)),
    "taught tomorrow": (ago(3), ago(-1), "Completed", time(8), time(10)),
    "taught too early": (LATER, ago(3), "Completed", time(8), time(10)),
}


@pytest.mark.parametrize("name", STORED)
def test_saving_the_session_form_without_a_change_changes_nothing(center, name) -> None:
    scheduled, actual, status, start, end = STORED[name]
    key = center.lesson(1, scheduled, actual, status, start_time=start, end_time=end)
    before = center.stored(Session, key)
    form = center.form(key)
    form.save_btn.click()
    assert _accepted(form) and center.shown == []
    assert center.stored(Session, key) == before
    assert center.journal == []


def test_the_actual_date_shows_only_for_a_completed_session(center) -> None:
    key = center.lesson(1, ago(3))
    form = center.form(key)
    box = form.actual_date_edit
    form.show()
    assert not box.isVisible()
    form.status_combo.setCurrentText("Completed")
    assert box.isVisible() and box.date().toPython() == ago(3)
    # It goes with the schedule until the user enters another day.
    form.date_edit.setDate(QDate(2026, 12, 20))
    assert box.date().toPython() == date(2026, 12, 20)
    box.setDate(QDate(2026, 12, 21))
    form.date_edit.setDate(QDate(2026, 12, 19))
    assert box.date().toPython() == date(2026, 12, 21)
    box.setDate(QDate(2027, 1, 1))
    assert box.date().toPython() == TODAY
    box.setDate(QDate(2026, 12, 21))
    form.save_btn.click()
    row = center.stored(Session, key)
    assert (row["status"], row["scheduled_date"], row["actual_date"]) == (
        "Completed", date(2026, 12, 19), date(2026, 12, 21))
    assert center.shown == []


def test_completing_in_the_form_stores_the_scheduled_date(center) -> None:
    key = center.lesson(1, ago(3), MADE_UP)
    form = center.form(key)
    form.status_combo.setCurrentText("Completed")
    form.save_btn.click()
    assert _accepted(form)
    assert center.stored(Session, key)["actual_date"] == ago(3)


def test_a_wrong_date_of_a_taught_session_is_corrected_in_the_form(center) -> None:
    enrollment = center.enroll()
    key = center.lesson(1, ago(3), MADE_UP, "Completed")
    assert center.owed(enrollment, on=ago(10)) == FEE
    form = center.form(key)
    form.actual_date_edit.setDate(QDate(2026, 12, 23))
    form.save_btn.click()
    assert center.stored(Session, key)["actual_date"] == ago(3)
    assert (center.owed(enrollment, on=ago(10)), center.owed(enrollment)) == (0, FEE)


def test_missing_times_stay_missing_and_need_both_ends(center) -> None:
    key = center.lesson(1, LATER)
    form = center.form(key)
    form.start_time_edit.setTime(time(18))
    form.save_btn.click()
    assert not _accepted(form) and "end time" in center.shown[-1]
    form.end_time_edit.setTime(time(19, 30))
    form.save_btn.click()
    row = center.stored(Session, key)
    assert (row["start_time"], row["end_time"]) == (time(18), time(19, 30))


def test_new_forms_start_with_the_day_of_the_application_clock(center) -> None:
    other_day = date(2027, 3, 1)
    set_clock(Clock(lambda: datetime.combine(other_day, time(0, 5)), lambda: other_day))
    form = center.form()
    assert form.date_edit.date().toPython() == other_day
    assert form.actual_date_edit.maximumDate().toPython() == other_day
    assessment = AssessmentDialog(AssessmentService(center.factory), center.ids.student)
    center.qtbot.addWidget(assessment)
    assert assessment.date_edit.date().toPython() == other_day


# --- The service ---------------------------------------------------------------------------


@pytest.mark.parametrize(("status", "scheduled", "actual", "message"), [
    ("Scheduled", ago(3), ago(3), "Chỉ buổi đã hoàn thành"),
    ("Postponed", ago(3), ago(3), "Chỉ buổi đã hoàn thành"),
    ("Cancelled", ago(3), ago(3), "Chỉ buổi đã hoàn thành"),
    ("Completed", ago(3), ago(-1), "không được ở tương lai"),
    ("Completed", ago(3), date(2019, 12, 31), "không được trước 01/01/2020"),
    ("Completed", ago(-1), None, "chưa tới"),
    ("Completed", ago(-1), TODAY, "chưa tới"),
])
def test_the_service_refuses_a_wrong_actual_date(
    center, status, scheduled, actual, message
) -> None:
    with pytest.raises(SessionValidationError, match=message):
        center.sessions.create_session(
            center.ids.one, "Lesson", scheduled, status=status, actual_date=actual)
    assert center.sessions.get_sessions_for_class(center.ids.one) == []
    key = center.lesson(1, ago(5))
    before = center.stored(Session, key)
    with pytest.raises(SessionValidationError, match=message):
        center.sessions.update_session(
            key, scheduled_date=scheduled, status=status, actual_date=actual)
    assert center.stored(Session, key) == before


def test_the_service_checks_a_session_that_is_completed_already(center) -> None:
    key = center.lesson(1, ago(3), ago(3), "Completed")
    before = center.stored(Session, key)
    for values, message in (
        ({"actual_date": ago(-1)}, "tương lai"), ({"actual_date": MADE_UP}, "trước 01/01/2020"),
        ({"scheduled_date": LATER}, "chưa tới"),
        ({"status": "Scheduled", "actual_date": ago(3)}, "Chỉ buổi đã hoàn thành"),
    ):
        with pytest.raises(SessionValidationError, match=message):
            center.sessions.update_session(key, **values)
    assert center.stored(Session, key) == before
    center.sessions.update_session(key, actual_date=date(2020, 1, 1))
    assert center.stored(Session, key)["actual_date"] == date(2020, 1, 1)
    center.sessions.update_session(key, actual_date=TODAY)
    assert center.stored(Session, key)["actual_date"] == TODAY


@pytest.mark.parametrize("stale", [None, MADE_UP, ago(20), LATER])
@pytest.mark.parametrize("way", ["button", "edit"])
def test_completing_replaces_whatever_the_row_held(center, way, stale) -> None:
    key = center.lesson(1, ago(3), stale)
    if way == "button":
        center.sessions.complete_scheduled_session(key)
    else:
        center.sessions.update_session(key, status="Completed")
    assert center.stored(Session, key)["actual_date"] == ago(3)


def test_a_session_created_as_completed_gets_the_scheduled_date(center) -> None:
    row = center.sessions.create_session(center.ids.one, "Lesson", ago(3), status="Completed")
    assert row.actual_date == ago(3)
    row = center.sessions.create_session(
        center.ids.one, "Lesson", ago(3), status="Completed", actual_date=ago(1))
    assert row.actual_date == ago(1)


# --- Who reads the date --------------------------------------------------------------------


def test_reports_and_rosters_take_a_coming_session_by_its_schedule(center) -> None:
    """The old form gave the lesson of 30 December the actual date of its creation."""
    enrollment = center.enroll()
    lesson_day = date(2026, 12, 30)
    key = center.lesson(1, lesson_day, ago(5))
    monthly = MonthlyAttendanceExceptionService(center.factory)
    assert monthly.list_rows(year=2026, month=12) == []
    with center.factory() as db:
        ended = db.get(Enrollment, enrollment)
        ended.end_date = ago(2)
        assert not AttendanceService._enrollment_covers_session(ended, db.get(Session, key))

    # A stale date after the schedule does not hide a session that is due either.
    with center.factory.begin() as db:
        row = db.get(Session, key)
        row.scheduled_date, row.actual_date = ago(5), LATER
    assert [row["missing"] for row in monthly.list_rows(year=2026, month=12)] == [1]
    assert center.owed(enrollment) == 0


def test_a_transfer_leaves_a_coming_session_out_of_the_old_contract(center) -> None:
    enrollment = center.enroll()
    center.lesson(1, ago(20), ago(20), "Completed")
    center.lesson(2, LATER, ago(5))
    EnrollmentTransferService(center.factory).transfer(
        enrollment, center.ids.two, reason="Move", actor=ADMIN)
    old = center.stored(Enrollment, enrollment)
    assert old["status"] != "ACTIVE" and center.owed(enrollment) == FEE
    with center.factory() as db:
        row = db.get(Enrollment, enrollment)
        row.withdrawn_from_session = None
        rows = db.query(Session).filter_by(class_id=center.ids.one).all()
        assert EnrollmentService._effective_historical_range(row, rows) == (1, 1)


# --- Older rows are listed, not changed ----------------------------------------------------


def test_the_diagnostics_list_taught_sessions_with_a_suspect_date(center) -> None:
    listed = [
        center.lesson(1, ago(30), MADE_UP, "Completed"),
        center.lesson(2, ago(30), ago(22), "Completed"),
        center.lesson(3, ago(20), ago(28), "Completed"),
        center.lesson(4, date(2019, 12, 30), date(2019, 12, 31), "Completed"),
    ]
    center.lesson(5, ago(30), ago(23), "Completed")
    center.lesson(6, ago(20), ago(27), "Completed")
    center.lesson(7, ago(20), None, "Completed")
    center.lesson(8, LATER, MADE_UP)
    center.lesson(9, ago(30), MADE_UP, "Cancelled")
    before = [center.stored(Session, key) for key in listed]
    service = FinanceDiagnosticsService(center.factory)
    page = service.get_findings(as_of_date=TODAY, rule_id="D14")
    assert (page.state, page.total_count) == ("OK", 4)
    assert [item.entity_id for item in page.findings] == listed
    first = page.findings[0]
    assert (first.entity_type, first.class_id, first.severity) == (
        "Session", center.ids.one, "REVIEW")
    assert first.student_id is first.enrollment_id is first.observed_amount is None
    assert "Lớp ONE, buổi #1" in first.evidence and "01/01/2000" in first.evidence
    second = service.get_findings(as_of_date=TODAY, rule_id="D14", page=2, per_page=3)
    assert [item.entity_id for item in second.findings] == listed[3:]
    export = service.export_findings_csv(as_of_date=TODAY)
    assert (export.state, export.counts_by_rule["D14"]) == ("OK", 4)
    assert [center.stored(Session, key) for key in listed] == before


# --- The same flaw in other forms ----------------------------------------------------------


def _employee_form(kind):
    def open_form(center, key):
        permissions = PermissionService(center.factory)
        service = EmployeeService(center.factory, permission_service=permissions)
        with center.factory() as db:
            employee = db.get(Employee, key)
            _ = employee.user
        nothing = SimpleNamespace(list_documents=lambda _id: [])
        # The tabs of the two other services load only when they are opened.
        return kind(service, nothing, None, None, employee)
    return open_form


# Per form: a row without dates, how it opens, and its boxes with the columns they show.
FORMS = {
    "employee": (
        lambda: Employee(employee_code="EMP-1", full_name="Staff", employment_status="ACTIVE"),
        _employee_form(LazyEmployeeProfileDialog), {"dob": "date_of_birth", "hire": "hire_date"},
    ),
    "teacher": (
        lambda: Teacher(teacher_code="GV1", full_name="Teacher", status="ACTIVE"),
        lambda center, key: TeacherFormDialog(TeacherService(center.factory), key),
        {"dob_edit": "date_of_birth", "join_date_edit": "join_date"},
    ),
    "student": (
        lambda: Student(student_code="HS9", full_name="Other", status="ACTIVE"),
        lambda center, key: StudentFormDialog(
            StudentService(center.factory, attachments_root=Path()), key),
        {"dob_edit": "date_of_birth"},
    ),
    "class": (
        lambda: Class(name="OLD", status="ACTIVE"),
        lambda center, key: ClassFormDialog(ClassService(center.factory), key),
        {"start_date_edit": "start_date"},
    ),
    "assessment": (
        lambda: Assessment(student_id=1, assessment_type="Monthly", overall_score=4,
                           strengths="S", improvements="I", next_goal="G"),
        lambda center, key: AssessmentDialog(AssessmentService(center.factory), 1, key),
        {"date_edit": "assessment_date"},
    ),
}


def _open(center, name, key):
    make, open_form, boxes = FORMS[name]
    dialog = open_form(center, key)
    center.qtbot.addWidget(dialog)
    return dialog, boxes


def _save(dialog) -> None:
    button = getattr(dialog, "save_btn", None)
    button.click() if button is not None else dialog.save()


@pytest.mark.parametrize("filled", [False, True], ids=["empty", "filled"])
@pytest.mark.parametrize("name", FORMS)
def test_saving_a_form_without_a_change_changes_nothing(center, name, filled) -> None:
    row = FORMS[name][0]()
    if filled:
        for column in FORMS[name][2].values():
            setattr(row, column, date(1999, 5, 6))
    model, key = type(row), center.add(row)
    before = center.stored(model, key)
    dialog, boxes = _open(center, name, key)
    if not filled:
        assert {getattr(dialog, box).text().strip() for box in boxes} == {""}
    _save(dialog)
    assert _accepted(dialog) and center.shown == []
    assert center.stored(model, key) == before
    assert center.journal == []


@pytest.mark.parametrize("name", FORMS)
def test_a_date_entered_in_an_empty_box_is_saved(center, name) -> None:
    row = FORMS[name][0]()
    model, key = type(row), center.add(row)
    dialog, boxes = _open(center, name, key)
    dialog.show()
    for box in boxes:
        QTest.keyClicks(getattr(dialog, box), "15032001")
    _save(dialog)
    after = center.stored(model, key)
    assert {after[column] for column in boxes.values()} == {date(2001, 3, 15)}
    assert len(center.journal) == 1


@pytest.mark.parametrize(("name", "emptied"), [
    ("employee", {"dob": "date_of_birth", "hire": "hire_date"}),
    ("teacher", {"dob_edit": "date_of_birth"}),  # a teacher keeps the join date
    ("student", {"dob_edit": "date_of_birth"}),
])
def test_a_date_can_be_emptied(center, name, emptied) -> None:
    row = FORMS[name][0]()
    for column in FORMS[name][2].values():
        setattr(row, column, date(1999, 5, 6))
    model, key = type(row), center.add(row)
    dialog, _boxes = _open(center, name, key)
    for box in emptied:
        edit = getattr(dialog, box)
        if name == "student":
            dialog.clear_dob_btn.click()
        else:
            edit._clear_action.trigger()
        assert edit.text().strip() == ""
    _save(dialog)
    after = center.stored(model, key)
    assert {after[column] for column in emptied.values()} == {None}
    if name == "teacher":
        assert after["join_date"] == date(1999, 5, 6)


def test_the_base_employee_form_shows_missing_dates_as_empty(center) -> None:
    key = center.add(FORMS["employee"][0]())
    class OverviewOnly(EmployeeProfileDialog):
        def _build_schedule_tab(self) -> None:
            pass

        _build_working_time_tab = _build_schedule_tab

    dialog = _employee_form(OverviewOnly)(center, key)
    center.qtbot.addWidget(dialog)
    assert (dialog._payload()["date_of_birth"], dialog._payload()["hire_date"]) == (None, None)
    assert not dialog.has_unsaved_input()


def test_an_open_working_time_entry_is_not_checked_out_by_its_form(center) -> None:
    entry = EmployeeWorkingTimeEntry(
        employee_id=1, work_date=TODAY, start_time=time(9), work_type="WORK")
    form = WorkingTimeBookingDialog(entry=entry)
    center.qtbot.addWidget(form)
    assert form.values()[2] is None
    form.end.setTime(time(12))
    assert form.values()[2] == time(12)


def test_an_empty_box_is_not_filled_by_accident(center) -> None:
    dialog, _boxes = _open(center, "teacher", center.add(FORMS["teacher"][0]()))
    dialog.show()
    box = dialog.dob_edit
    QTest.mouseClick(box.lineEdit(), Qt.MouseButton.LeftButton)
    QTest.keyClick(box, Qt.Key.Key_Tab)
    assert box.value() is None
    # The calendar opens near a usual year, not in 1752.
    QTest.mouseClick(
        box, Qt.MouseButton.LeftButton, pos=QPoint(box.width() - 8, box.height() // 2))
    assert box.calendarWidget().isVisible() and box.calendarWidget().yearShown() == 2000
    assert box.value() is None
    box.calendarWidget().window().close()
    box.setDate(QDate(1999, 5, 6))
    box.lineEdit().selectAll()
    QTest.keyClick(box, Qt.Key.Key_Delete)
    assert box.value() is None
