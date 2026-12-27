"""Issue #97 (D-021): the tuition of the student report, forgotten attendance, open absences."""
from __future__ import annotations

import csv
import io
import json
import os
from datetime import timedelta
from decimal import Decimal

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from sqlalchemy import event

from centermanager.core.current_user import CurrentUserContext
from centermanager.core.permission_guard import PermissionGuard
from centermanager.dto.outstanding_dto import BALANCE_STATE_OWED, BALANCE_STATE_PREPAID
from centermanager.export.pdf.student_report_generator import StudentReportGenerator
from centermanager.models.attendance import Attendance
from centermanager.models.audit_log import AuditLog
from centermanager.models.enrollment import Enrollment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.teacher import Teacher
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.enrollment_service import EnrollmentValidationError
from centermanager.services.income_service import IncomeService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.services.student_note_service import StudentNoteService
from centermanager.services.timeline_service import TimelineService
from centermanager.services.tuition_detail_service import TuitionDetailService
from tests.test_bug_027_028_029_enrollment_scope import (  # noqa: F401
    ADMIN, FEE, _billed, _cancel, _enroll, _get, _plan, _teach, _user, _withdraw, center, long_class,
)
from tests.test_tech_110c_reports_and_sheets import TUITION_WORDS, _app, _text, _vietnamese_font  # noqa: F401

D = Decimal
TEACHER = _user("teacher", "student.view", "lesson.view", "attendance.view", "report.view")


@pytest.fixture
def report(center, monkeypatch, tmp_path):  # noqa: F811
    """Print the report of a student as a user, and read it back."""
    def require(_self, name, user=None):
        from centermanager.core.current_user import get_current_user

        user = user or get_current_user()
        if name == "finance.view" and (user is None or name not in user.permissions):
            raise PermissionDeniedError(name)

    monkeypatch.setattr(PermissionGuard, "require", require)
    factory = center.factory
    generator = StudentReportGenerator(
        center.students, ParentService(factory), AttendanceService(factory, None, None),
        center.sessions, StudentNoteService(factory), OutstandingService(factory),
        IncomeService(factory, center.students, center.classes, None, None),
    )

    def show(user=ADMIN):
        with CurrentUserContext(user):
            data = generator._data_service.get_student_report_data(center.ids.student)
            path = generator.generate(center.ids.student, tmp_path / f"{user.username}.pdf")
        return data.tuition, _text(path)

    show.generator = generator
    return show


def _income(center, enrollment_id, amount, days_ago=1, **values):  # noqa: F811
    """A row of the ledger, as the income and refund services leave it."""
    with center.factory.begin() as db:
        row = Income(**{
            "student_id": center.ids.student, "enrollment_id": enrollment_id, "amount": D(amount),
            "class_id": db.get(Enrollment, enrollment_id).class_id if enrollment_id else None,
            "income_type": "Tuition", "payment_method": "CASH", "status": Income.STATUS_ACTIVE,
            "payment_date": center.today - timedelta(days=days_ago), **values,
        })
        db.add(row)
        db.flush()
        return row.id


# --- BUG-030 -----------------------------------------------------------------------------


def test_the_report_sets_no_credit_off_against_a_debt(center, report):  # noqa: F811
    for class_id in (center.ids.one, center.ids.two):
        _plan(center, 4, class_id=class_id)
    owing, credit = _enroll(center), _enroll(center, class_id=center.ids.two)
    _teach(center, 1, 2, 3)
    _income(center, credit, 3 * FEE)

    tuition, text = report()
    assert (tuition.total_owed, tuition.total_prepaid) == (3 * FEE, 3 * FEE)
    assert [(line.class_name, line.accrued, line.money, line.owed, line.prepaid)
            for line in tuition.lines] == [
        ("ONE", 3 * FEE, 0, 3 * FEE, 0), ("TWO", 0, 3 * FEE, 0, 3 * FEE)]
    if _vietnamese_font():
        assert "Tổng còn nợ: 300,000 VND" in text and "Tổng trả trước: 300,000 VND" in text
    assert "Paid" not in text
    rows = OutstandingService(center.factory).get_student_summary(
        center.ids.student, view=OutstandingService.VIEW_COURSE_BALANCES).details
    assert {row.enrollment_id: row.balance_state for row in rows} == {
        owing: BALANCE_STATE_OWED, credit: BALANCE_STATE_PREPAID}


def test_the_report_keeps_the_debt_of_a_class_left_long_ago(center, report):  # noqa: F811
    _plan(center, 4)
    left = _enroll(center)
    _teach(center, 1, 2, days_ago=50)
    _withdraw(center, left, days_ago=45)
    with center.factory.begin() as db:
        db.get(Enrollment, left).start_date = center.today - timedelta(days=55)
        assert db.query(FinancePeriod).one().duration_months == 1  # so it ended in an earlier one
    tuition, text = report()
    (line,) = tuition.lines
    assert (line.status, line.owed) == ("WITHDRAWN", 2 * FEE)
    assert "200,000" in text
    if _vietnamese_font():
        assert "Đã nghỉ" in text and "Tổng còn nợ: 200,000 VND" in text


def test_money_discount_and_refund_are_shown_apart_and_add_up(center, report):  # noqa: F811
    _plan(center, 4)
    enrollment_id = _enroll(center)
    _income(center, enrollment_id, 3 * FEE, days_ago=20)
    with CurrentUserContext(ADMIN):
        center.adjustments.credit_adjustment(
            enrollment_id, D(FEE), center.today, reason="Discount", idempotency_key="c")
        _teach(center, 1, 2)
        center.adjustments.refund(
            enrollment_id, D(75_000), "CASH", center.today, reason="Part", idempotency_key="r",
            invoice_status="INVOICED")
    tuition, _ = report()
    (line,) = tuition.lines
    # The refund took 25,000 of the discount back (D-028).
    assert (line.accrued, line.money, line.discount, line.refunded, line.transferred) == (
        2 * FEE, 3 * FEE, 75_000, 75_000, 0)
    paid = line.money + line.discount - line.refunded + line.transferred
    assert paid - line.accrued == line.prepaid == D(100_000)
    (balance,) = OutstandingService(center.factory).get_student_summary(
        center.ids.student, view=OutstandingService.VIEW_COURSE_BALANCES).details
    assert balance.paid == paid
    # A refund is not a payment, although it is the latest tuition row.
    assert tuition.last_payment_date == center.today - timedelta(days=20)


def test_the_last_payment_is_tuition_that_still_counts(center, report):  # noqa: F811
    _plan(center, 4)
    enrollment_id = _enroll(center)
    assert report()[0].last_payment_date is None
    _income(center, enrollment_id, FEE, days_ago=9, payment_method="BANK_TRANSFER")
    _income(center, None, FEE, days_ago=3, income_type="Other")
    _income(center, enrollment_id, FEE, days_ago=2, status=Income.STATUS_VOIDED)
    _income(center, enrollment_id, FEE, days_ago=-5)  # not received yet
    for _ in range(51):  # more refunds than one page of the list
        _income(center, enrollment_id, -1, days_ago=1)
    tuition, _ = report()
    assert tuition.last_payment_date == center.today - timedelta(days=9)
    assert tuition.last_payment_method == "BANK_TRANSFER"


def test_a_contract_without_a_fee_is_named_and_not_counted_as_zero(center, report):  # noqa: F811
    _plan(center, 4)
    enrollment_id = _enroll(center)
    _income(center, enrollment_id, FEE)
    with center.factory.begin() as db:
        row = db.get(Enrollment, enrollment_id)
        row.agreed_course_fee = row.unit_fee = row.planned_sessions = None
    tuition, text = report()
    (line,) = tuition.lines
    assert line.accrued is line.owed is line.prepaid is None and line.money == FEE
    assert (tuition.total_owed, tuition.total_prepaid) == (0, 0)
    if _vietnamese_font():
        assert "Chưa xác định" in text and "Có 1 ghi danh chưa xác định học phí" in text


def test_without_finance_view_the_local_report_has_no_tuition(center, report):  # noqa: F811
    _plan(center, 4)
    _income(center, _enroll(center), 123_456)
    assert "123,456" in report()[1]
    tuition, text = report(TEACHER)
    assert tuition is None and "HS001" in text and "123,456" not in text
    assert [word for word in TUITION_WORDS if word in text] == []
    with pytest.raises(PermissionDeniedError):  # nobody signed in is an error, not a teacher
        report.generator._data_service.get_student_report_data(center.ids.student)


# --- FEAT-006 ----------------------------------------------------------------------------


def _attendance(center) -> AttendanceService:  # noqa: F811
    return AttendanceService(center.factory, TimelineService(center.factory), None)


def _mark(center, number: int, *students: int) -> None:  # noqa: F811
    _attendance(center).batch_update_attendance(
        center.lessons[center.ids.one, number], dict.fromkeys(students, "Present"))


def _logged(center) -> list[dict]:  # noqa: F811
    with center.factory() as db:
        rows = db.query(AuditLog).filter_by(
            action="SESSION_COMPLETED_WITHOUT_ATTENDANCE").order_by(AuditLog.id).all()
        for row in rows:
            assert "Student 1" not in (text := f"{row.summary}{row.details}{row.target_name}")
            assert "HS00" not in text
        return [{**json.loads(row.details), "actor": row.actor_name} for row in rows]


def _reported(center, **filters) -> list[dict]:  # noqa: F811
    return MonthlyAttendanceExceptionService(center.factory).list_sessions(
        year=center.today.year, month=center.today.month, **filters)


def _by_button(center, number):  # noqa: F811
    center.sessions.complete_scheduled_session(center.lessons[center.ids.one, number])


def _by_form(center, number):  # noqa: F811
    center.sessions.update_session(
        center.lessons[center.ids.one, number], status="Completed", note="Done")


@pytest.mark.parametrize("complete", [_by_button, _by_form])
@pytest.mark.parametrize("marked", [0, 1, 2])
def test_a_session_completed_without_attendance_is_logged_and_listed(
    center, complete, marked  # noqa: F811
):
    _plan(center, 4)
    students = [center.ids.student, center.ids.other]
    enrollments = [_enroll(center, student=item) for item in students]
    if marked:
        _mark(center, 1, *students[:marked])
    with CurrentUserContext(ADMIN):
        complete(center, 1)
    session_id, missing = center.lessons[center.ids.one, 1], 2 - marked
    counts = _attendance(center).get_missing_attendance_counts(center.ids.one)
    # The fee is due either way (D-021).
    assert [_billed(center, item) for item in enrollments] == [(1,), (1,)]
    if not missing:
        assert (_logged(center), _reported(center), counts) == ([], [], {})
        return
    assert _logged(center) == [{
        "session_id": session_id, "session_number": 1, "class_id": center.ids.one,
        "class_name": "ONE", "missing_attendance": missing, "actor": "admin",
    }]
    assert counts == {session_id: missing}
    (row,) = _reported(center)
    assert (row["session_id"], row["missing"], row["class_name"]) == (session_id, missing, "ONE")
    assert not {"fee", "amount", "accrued"} & row.keys()

    # Marking them later clears the label and the list, and keeps the log.
    _mark(center, 1, *students)
    assert _attendance(center).get_missing_attendance_counts(center.ids.one) == {}
    assert _reported(center) == [] and len(_logged(center)) == 1


def test_a_session_saved_as_completed_at_once_is_logged(center):  # noqa: F811
    _enroll(center)
    _plan(center, 1, status="Completed")
    assert [item["missing_attendance"] for item in _logged(center)] == [1]


def test_other_edits_and_a_failed_completion_log_nothing(center, monkeypatch):  # noqa: F811
    _plan(center, 2)
    _enroll(center)
    session_id = center.lessons[center.ids.one, 1]
    center.sessions.update_session(session_id, status="Postponed")
    center.sessions.update_session(session_id, status="Scheduled")
    with monkeypatch.context() as patch:
        patch.setattr(
            "centermanager.services.session_service.record_for_active_write",
            lambda *_args, **_kwargs: 1 / 0,
        )
        with pytest.raises(ZeroDivisionError):
            _by_button(center, 1)
    assert _logged(center) == [] and center.sessions.get_session(session_id).status == "Scheduled"
    _by_button(center, 1)
    center.sessions.update_session(session_id, status="Completed", note="Again")
    assert len(_logged(center)) == 1


def test_paused_and_uncovered_students_are_not_missing(center):  # noqa: F811
    _plan(center, 4)
    paused = _enroll(center)
    _enroll(center, student=center.ids.other, enrolled_from_session=2)
    center.enrollments.freeze(paused, 1, "Travel", end_session=2, actor=ADMIN)
    for number in (1, 2, 3):
        _by_button(center, number)
    lesson = {number: center.lessons[center.ids.one, number] for number in (1, 2, 3)}
    assert _attendance(center).get_missing_attendance_counts(center.ids.one) == {
        lesson[2]: 1, lesson[3]: 2}
    assert [item["missing_attendance"] for item in _logged(center)] == [1, 2]
    assert [row["missing"] for row in _reported(center)] == [1, 2]
    # FEAT-018: the sessions behind a row of the report by student, which counts pauses too.
    report = MonthlyAttendanceExceptionService(center.factory)
    month = {"year": center.today.year, "month": center.today.month}
    counted = {row["student_id"]: row["required"] for row in report.list_rows(**month)}
    for student, numbers in (
        (center.ids.student, [1, 2, 3, 4]), (center.ids.other, [2, 3, 4]),
    ):
        rows = report.list_student_sessions(
            **month, class_id=center.ids.one, student_id=student)
        assert [row["session_number"] for row in rows] == numbers
        assert counted[student] == len(numbers) and {row["status"] for row in rows} == {None}
    assert report.list_student_sessions(
        year=2020, month=1, class_id=center.ids.one, student_id=center.ids.other) == []


def test_the_list_names_the_teacher_and_follows_the_filters(center):  # noqa: F811
    with center.factory.begin() as db:
        teacher = Teacher(teacher_code="TCH001", full_name="Cô Quỳnh")
        db.add(teacher)
        db.flush()
        teacher_id = teacher.id
    _plan(center, 2)
    _plan(center, 1, class_id=center.ids.two)
    _enroll(center)
    _enroll(center, class_id=center.ids.two)
    center.sessions.update_session(center.lessons[center.ids.one, 1], teacher_id=teacher_id)
    _by_button(center, 1)
    center.sessions.complete_scheduled_session(center.lessons[center.ids.two, 1])
    assert [(row["class_name"], row["teacher_name"]) for row in _reported(center)] == [
        ("ONE", "Cô Quỳnh"), ("TWO", "")]
    assert [row["class_name"] for row in _reported(center, class_id=center.ids.two)] == ["TWO"]
    service = MonthlyAttendanceExceptionService(center.factory)
    assert service.list_sessions(year=2020, month=1) == []

    text = service.to_csv([], _reported(center))
    rows = list(csv.reader(io.StringIO(text)))
    header = rows.index(["Date", "Class", "Session", "Title", "Teacher", "Missing Records"])
    assert rows[header + 1] == [center.today.isoformat(), "ONE", "1", "Lesson", "Cô Quỳnh", "1"]


def test_the_number_of_queries_does_not_grow_with_the_sessions(center):  # noqa: F811
    _enroll(center)
    counted = []

    def count(*_args):
        counted.append(1)

    def measure() -> list[int]:
        result = []
        for read in (lambda: _reported(center),
                     lambda: _attendance(center).get_missing_attendance_counts(center.ids.one)):
            counted.clear()
            assert len(read()) == done
            result.append(len(counted))
        return result

    engine = center.factory.kw["bind"]
    event.listen(engine, "before_cursor_execute", count)
    try:
        done = 1
        _plan(center, 1, status="Completed")
        few = measure()
        done = 4
        _plan(center, 3, status="Completed")
        assert measure() == few
    finally:
        event.remove(engine, "before_cursor_execute", count)


def test_the_tuition_detail_marks_sessions_billed_without_attendance(center):  # noqa: F811
    _plan(center, 4)
    enrollment_id = _enroll(center)
    _teach(center, 1, 2, 3)
    _mark(center, 2, center.ids.student)
    with center.factory.begin() as db:
        db.add(Attendance(session_id=center.lessons[center.ids.one, 3],
                          student_id=center.ids.student, status="Excused"))
    detail = TuitionDetailService(center.factory).get_detail(enrollment_id)
    assert [(row.billable, "chưa điểm danh" in row.explanation) for row in detail.sessions] == [
        (True, True), (True, False), (False, False), (False, False)]
    assert detail.net_accrued == 2 * FEE


# --- BUG-037 -----------------------------------------------------------------------------


def _schedule(center, days_ago: int, *numbers: int, **values) -> None:  # noqa: F811
    with center.factory.begin() as db:
        for number in numbers:
            row = db.get(Session, center.lessons[center.ids.one, number])
            row.scheduled_date = center.today - timedelta(days=days_ago)
            for name, value in values.items():
                setattr(row, name, value)


def _refused(center, enrollment_id: int) -> str:  # noqa: F811
    messages = set()
    for call in (
        lambda: center.classes.preview_restore_student(
            center.ids.one, center.ids.student, enrollment_id),
        lambda: center.enrollments.restore(enrollment_id, reason="Back", actor=ADMIN),
    ):
        with pytest.raises(EnrollmentValidationError) as caught:
            call()
        messages.add(str(caught.value))
    row = _get(center, enrollment_id)
    assert row.status == "WITHDRAWN" and list(row.freezes) == []
    with center.factory() as db:
        assert db.query(AuditLog).filter_by(action="ENROLLMENT_RESTORED").count() == 0
    (message,) = messages
    return message


def test_a_restore_waits_until_every_session_of_the_absence_is_settled(long_class):  # noqa: F811
    center = long_class  # noqa: F811
    enrollment_id = _enroll(center)
    _schedule(center, 20, 1)
    _teach(center, 1, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    _schedule(center, 10, 2, 3)
    _schedule(center, 9, 4, status="Postponed")
    _schedule(center, 8, 5)
    message = _refused(center, enrollment_id)
    assert "còn 4 buổi" in message
    for number, days in ((2, 10), (3, 10), (4, 9), (5, 8)):
        assert f"#{number} ({center.today - timedelta(days=days):%d/%m/%Y})" in message

    # Taught, moved to today and cancelled: the three ways out that the message names.
    _teach(center, 2, 5, days_ago=10)
    _schedule(center, 0, 3)
    assert "#4 " in _refused(center, enrollment_id)
    _cancel(center, 4)
    preview = center.enrollments.preview_restore(enrollment_id)
    assert preview["waived_sessions"] == [2, 5]
    center.enrollments.restore(enrollment_id, reason="Back", actor=ADMIN)
    _teach(center, 3)
    assert _billed(center, enrollment_id) == (1, 3)


@pytest.mark.parametrize("days_ago", [15, 16, 0, -3])
def test_open_sessions_outside_the_absence_do_not_stop_a_restore(long_class, days_ago):  # noqa: F811
    center = long_class  # noqa: F811
    enrollment_id = _enroll(center)
    _withdraw(center, enrollment_id, days_ago=15)
    _schedule(center, days_ago, *range(1, 11))
    center.enrollments.restore(enrollment_id, reason="Back", actor=ADMIN)
    assert _get(center, enrollment_id).status == "ACTIVE"


def test_an_older_withdrawal_without_a_date_goes_by_its_session(long_class):  # noqa: F811
    center = long_class  # noqa: F811
    enrollment_id = _enroll(center)
    _teach(center, 1, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    with center.factory.begin() as db:
        db.get(Enrollment, enrollment_id).end_date = None
    _schedule(center, 5, 4)
    assert "còn 1 buổi" in _refused(center, enrollment_id)
