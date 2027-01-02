"""Issues #137 and #139: paused sessions in the monthly report, and who is missing from a sheet."""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from centermanager.core.current_user import CurrentUserContext
from centermanager.core.permission_guard import PermissionGuard
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.permission_service import PermissionDeniedError
from tests.test_bug_027_028_029_enrollment_scope import (  # noqa: F401
    ADMIN, _billed, _cancel, _enroll, _get, _plan, _scope, _teach, center,
)

FIRST, SECOND = (2026, 9), (2026, 10)
END = date(2026, 10, 31)


# --- BUG-041: a pause in the monthly report ------------------------------------------------


@pytest.fixture
def months(center):  # noqa: F811
    """Eight completed sessions: 1 to 4 in September 2026, 5 to 8 in October."""
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 8
        db.get(Class, center.ids.one).start_date = date(2026, 9, 1)
    _plan(center, 8)
    with center.factory.begin() as db:
        for number in range(1, 9):
            row = db.get(Session, center.lessons[center.ids.one, number])
            row.scheduled_date = date(2026, 9 if number < 5 else 10, 7 * ((number - 1) % 4) + 1)
    return center


def _complete_all(center):  # noqa: F811
    with center.factory.begin() as db:
        for row in db.query(Session).filter_by(class_id=center.ids.one):
            row.status, row.actual_date = "Completed", row.scheduled_date


def _mark(center, *numbers, student=None, status="Present"):  # noqa: F811
    with center.factory.begin() as db:
        for number in numbers:
            db.add(Attendance(
                session_id=center.lessons[center.ids.one, number],
                student_id=student or center.ids.student, status=status,
            ))


def _month(center, month, student=None):  # noqa: F811
    """The row of the student, after checking it against its sessions, the other tab and the CSV."""
    report = MonthlyAttendanceExceptionService(center.factory)
    when = {"year": month[0], "month": month[1]}
    rows = report.list_rows(**when, as_of_date=END, include_all=True)
    lessons = report.list_sessions(**when)
    for row in rows:
        behind = report.list_student_sessions(
            **when, class_id=row["class_id"], student_id=row["student_id"], as_of_date=END)
        assert row["required"] == len(behind)
        assert row["recorded"] == sum(item["status"] is not None for item in behind)
    assert sum(row["missing"] for row in rows) == sum(row["missing"] for row in lessons)
    table = list(csv.reader(io.StringIO(report.to_csv(rows, lessons))))
    assert [(line[3], line[4], line[9]) for line in table[1:len(rows) + 1]] == [
        (str(row["required"]), str(row["recorded"]), str(row["missing"])) for row in rows]
    row = next((r for r in rows if r["student_id"] == (student or center.ids.student)), None)
    return None if row is None else (
        row["required"], row["recorded"], row["missing"], row["recording_rate"])


@pytest.mark.parametrize(("pause", "marked", "september", "october"), [
    ((2, 3), (1, 4), (2, 2, 0, 100.0), (4, 0, 4, 0.0)),  # inside one month
    ((2, 3), (1, 3), (3, 2, 1, 66.67), (4, 0, 4, 0.0)),  # one paused session was marked
    ((1, 4), (), None, (4, 0, 4, 0.0)),  # the whole month
    ((1, 4), (2,), (1, 1, 0, 100.0), (4, 0, 4, 0.0)),
    ((3, 6), (1, 2, 7, 8), (2, 2, 0, 100.0), (2, 2, 0, 100.0)),  # over two months
    ((3, None), (1, 2), (2, 2, 0, 100.0), None),  # still open
])
def test_paused_sessions_are_not_due(months, pause, marked, september, october):
    enrollment = _enroll(months)
    months.enrollments.freeze(enrollment, pause[0], "Travel", end_session=pause[1], actor=ADMIN)
    _complete_all(months)
    _mark(months, *marked)
    assert (_month(months, FIRST), _month(months, SECOND)) == (september, october)


def test_only_the_paused_one_of_two_contracts_is_left_out(months):
    first = _enroll(months, enrolled_until_session=4)
    months.enrollments.complete(first, date(2026, 9, 30), actor=ADMIN)
    second = _enroll(months, enrolled_from_session=5)
    months.enrollments.freeze(second, 5, "Travel", end_session=6, actor=ADMIN)
    _enroll(months, student=months.ids.other)
    _complete_all(months)
    assert _month(months, FIRST) == (4, 0, 4, 0.0)
    assert _month(months, SECOND) == (2, 0, 2, 0.0)
    assert _month(months, SECOND, months.ids.other) == (4, 0, 4, 0.0)


# --- BUG-042: who is missing from the sheet, and why ---------------------------------------


@pytest.fixture
def robotics(center):  # noqa: F811
    """The case the PO met: contracts of 24 sessions, the class now has 96 and taught 27."""
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 24
    _plan(center, 28, days_ago=1)
    center.old = [_enroll(center), _enroll(center, student=center.ids.other)]
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 96
    _teach(center, *range(1, 25), days_ago=9)
    _teach(center, 25, 26, 27, days_ago=1)
    return center


def _service(center) -> AttendanceService:  # noqa: F811
    return AttendanceService(center.factory, SimpleNamespace(log_event=lambda **_: None), None)


def _outside(center, number) -> dict:  # noqa: F811
    service, lesson = _service(center), center.lessons[center.ids.one, number]
    rows = service.get_students_outside_session(lesson)
    sheet = service.get_session_sheet(lesson)  # one read says the same as the single ones
    assert sheet["outside"] == rows
    assert sheet["editable"] is service.can_edit_session_attendance(lesson)
    for key, single in (
        ("students", service.get_roster_for_session(lesson)),
        ("attendances", service.get_attendance_for_session(lesson)),
    ):
        assert [item.id for item in sheet[key]] == [item.id for item in single]
    return {row["student_id"]: (row["reason"], row["warning"]) for row in rows}


def _roster(center, number) -> set:  # noqa: F811
    return {item.id for item in _service(center).get_roster_for_session(
        center.lessons[center.ids.one, number])}


def test_students_whose_contract_ran_out_are_named_and_the_next_one_starts_there(robotics):
    ids, ended = robotics.ids, ("Hết hợp đồng ở buổi 24", True)
    assert _outside(robotics, 24) == {} and _roster(robotics, 25) == set()
    for number in (25, 26, 27, 28):
        assert _outside(robotics, number) == {ids.student: ended, ids.other: ended}
    before = [(_scope(robotics, item), _billed(robotics, item)) for item in robotics.old]

    robotics.enrollments.complete(robotics.old[0], actor=ADMIN)
    preview = robotics.enrollments.preview_enrollment_pricing(ids.one, student_ids=[ids.student])
    assert (preview["enrolled_from_session"], preview["enrolled_until_session"]) == (25, 96)
    assert preview["resolution"] == "AFTER_PREVIOUS_CONTRACT"
    assert preview["taught_sessions"] == [25, 26, 27] and not preview["mixed_starts"]
    renewed = _enroll(robotics)

    assert _scope(robotics, renewed) == (25, 96) and _billed(robotics, renewed) == (25, 26, 27)
    assert [(_scope(robotics, item), _billed(robotics, item)) for item in robotics.old] == before
    for number in (25, 26, 27):
        assert _roster(robotics, number) == {ids.student}
        assert _outside(robotics, number) == {ids.other: ended}  # some present, some not
        _service(robotics).save_session_attendance(
            robotics.lessons[ids.one, number], {ids.student: {"status": "Present"}})
    assert _billed(robotics, renewed) == (25, 26, 27)


def test_the_start_skips_a_cancelled_session_at_the_border(center):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 9
    _plan(center, 8)
    old = _enroll(center, enrolled_until_session=4)
    _cancel(center, 4, 6)  # the contract now ends with session 5
    _teach(center, 1, 2, 3, 5, 7)
    assert _scope(center, old) == (1, 5)
    assert _outside(center, 6) == {}  # nobody attends a cancelled session
    assert _outside(center, 7) == {center.ids.student: ("Hết hợp đồng ở buổi 5", True)}
    center.enrollments.complete(old, actor=ADMIN)
    assert _scope(center, _enroll(center))[0] == 7


def test_the_start_follows_the_latest_of_two_contracts(robotics):
    ids = robotics.ids
    robotics.enrollments.complete(robotics.old[0], actor=ADMIN)
    second = _enroll(robotics, enrolled_from_session=25, enrolled_until_session=26)
    assert _outside(robotics, 27)[ids.student] == ("Hết hợp đồng ở buổi 26", True)
    robotics.enrollments.complete(second, actor=ADMIN)
    assert _scope(robotics, _enroll(robotics))[0] == 27


def test_others_still_start_after_the_last_taught_session(robotics):
    ids = robotics.ids

    def start(*students):
        preview = robotics.enrollments.preview_enrollment_pricing(ids.one, student_ids=students)
        return preview["enrolled_from_session"], preview["mixed_starts"]

    with robotics.factory.begin() as db:
        student = Student(student_code="HS009", full_name="New", status="ACTIVE")
        db.add(student)
        db.flush()
        new = student.id
    assert start() == start(new) == (28, False)
    # Left when the contract ran out: the sessions since then were not attended.
    robotics.enrollments.complete(
        robotics.old[0], robotics.today - timedelta(days=9), actor=ADMIN)
    assert start(ids.student) == (28, False)
    robotics.enrollments.complete(robotics.old[1], actor=ADMIN)
    assert start(ids.other) == (25, False)
    # One start for everybody would charge the new student for three taught sessions.
    assert start(ids.other, new) == (28, True)
    explicit = robotics.enrollments.preview_enrollment_pricing(
        ids.one, enrolled_from_session=28, student_ids=[ids.other])
    assert (explicit["enrolled_from_session"], explicit["taught_sessions"]) == (28, [])


def test_a_withdrawn_student_does_not_start_in_the_absence(robotics):
    robotics.enrollments.withdraw(robotics.old[0], actor=ADMIN)
    assert _outside(robotics, 26) == {robotics.ids.other: ("Hết hợp đồng ở buổi 24", True)}
    assert _scope(robotics, _enroll(robotics))[0] == 28


def test_each_reason_has_its_words(center):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 12
    _plan(center, 12)
    _teach(center, 1, 2, 3, days_ago=3)
    old = _enroll(center, enrolled_from_session=2, enrolled_until_session=8)
    ids = center.ids
    assert _outside(center, 1) == {ids.student: ("Vào học từ buổi 2", False)}
    center.enrollments.withdraw(old, actor=ADMIN, effective_from_session=4)
    _enroll(center, enrolled_from_session=6, enrolled_until_session=10)
    assert _outside(center, 1) == {ids.student: ("Vào học từ buổi 2", False)}
    assert _outside(center, 5) == {
        ids.student: ("Đã nghỉ từ buổi 4, học tiếp từ buổi 6", False)}
    assert _outside(center, 11) == {ids.student: ("Hết hợp đồng ở buổi 10", True)}

    # A row from before the tuition contract goes by dates.
    with center.factory.begin() as db:
        db.add(Enrollment(student_id=ids.other, class_id=ids.one, status="ACTIVE",
                          start_date=center.today + timedelta(days=1)))
    assert _outside(center, 3)[ids.other] == ("Vào lớp sau ngày học", False)
    with center.factory.begin() as db:
        row = db.query(Enrollment).filter_by(student_id=ids.other).one()
        row.start_date, row.end_date = None, center.today - timedelta(days=5)
    assert _outside(center, 3)[ids.other] == (
        f"Ghi danh đã kết thúc ngày {center.today - timedelta(days=5):%d/%m/%Y}", True)


def test_a_gap_between_two_contracts_is_a_warning(robotics):
    robotics.enrollments.complete(robotics.old[0], actor=ADMIN)
    _enroll(robotics, enrolled_from_session=28)
    assert _outside(robotics, 26)[robotics.ids.student] == (
        "Hết hợp đồng ở buổi 24, học tiếp từ buổi 28", True)


def test_a_paused_student_is_on_the_sheet_and_an_archived_one_is_not_named(robotics):
    ids = robotics.ids
    robotics.enrollments.complete(robotics.old[0], actor=ADMIN)
    renewed = _enroll(robotics)
    robotics.enrollments.freeze(renewed, 28, "Travel", actor=ADMIN)
    assert ids.student in _roster(robotics, 28) and ids.student not in _outside(robotics, 28)
    with robotics.factory.begin() as db:
        db.get(Student, ids.other).status = "ARCHIVED"
    assert _outside(robotics, 27) == {}


def test_the_list_needs_the_permission_of_the_roster(robotics, monkeypatch):
    asked = []

    def require(_self, name, user=None):
        asked.append(name)
        raise PermissionDeniedError(name)

    monkeypatch.setattr(PermissionGuard, "require", require)
    with CurrentUserContext(ADMIN), pytest.raises(PermissionDeniedError):
        _service(robotics).get_students_outside_session(robotics.lessons[robotics.ids.one, 25])
    assert asked == ["attendance.view"]
