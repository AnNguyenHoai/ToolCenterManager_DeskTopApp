"""Issue #139 (BUG-042), part b: renewing a contract that ran out, and the notice before."""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from centermanager.core.current_user import CurrentUserContext
from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.student import Student
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.enrollment_service import (
    EnrollmentCapacityError,
    EnrollmentRangeOverlapError,
    EnrollmentValidationError,
    InvalidEnrollmentTransitionError,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionDeniedError
from tests.test_bug_027_028_029_enrollment_scope import (  # noqa: F401
    ADMIN, FEE, RECEPTION, _billed, _cancel, _enroll, _get, _pay, _plan, _roster, _scope, _teach, center,
)
from tests.test_bug_041_042_attendance_scope import robotics  # noqa: F401


def _preview(center, user=ADMIN, **terms) -> dict:  # noqa: F811
    with CurrentUserContext(user):
        rows = center.classes.preview_renewals(center.ids.one, **terms)
    return {row["student_id"]: row for row in rows}


def _renew(center, enrollment_id, user=ADMIN, **terms) -> int:  # noqa: F811
    with CurrentUserContext(user):
        return center.classes.renew_student(center.ids.one, enrollment_id, **terms).id


def _all(center) -> list[tuple]:  # noqa: F811
    with center.factory() as db:
        return [(row.id, row.status, row.end_date, row.enrolled_from_session,
                 row.enrolled_until_session, row.updated_at)
                for row in db.query(Enrollment).order_by(Enrollment.id)]


def _balances(center) -> dict:  # noqa: F811
    rows = OutstandingService(center.factory).get_student_summary(
        center.ids.student, view=OutstandingService.VIEW_COURSE_BALANCES).details
    return {row.enrollment_id: row.debt_amount for row in rows}


def test_the_case_of_the_po(robotics):  # noqa: F811
    ids = robotics.ids
    _pay(robotics, robotics.old[0], 1_000_000)
    before = _balances(robotics)[robotics.old[0]]
    old = (_scope(robotics, robotics.old[0]), _billed(robotics, robotics.old[0]))
    rows = _preview(robotics)
    assert set(rows) == {ids.student, ids.other}
    row = rows[ids.student]
    assert (row["old_from_session"], row["old_until_session"], row["sessions_left"]) == (1, 24, 0)
    assert row["problem"] == "" and row["old_balance"] < 0  # paid ahead: only named, never moved
    terms = row["terms"]
    assert (terms["enrolled_from_session"], terms["enrolled_until_session"]) == (25, 96)
    assert terms["taught_sessions"] == [25, 26, 27] and terms["discount_amount"] == 0

    new = _renew(robotics, robotics.old[0])
    assert _scope(robotics, new) == (25, 96) and _billed(robotics, new) == (25, 26, 27)
    contract = _get(robotics, new)
    assert (contract.agreed_course_fee, contract.unit_fee, contract.planned_sessions) == (
        terms["agreed_course_fee"], terms["unit_fee"], 72)
    assert contract.start_date == robotics.today - timedelta(days=1)  # the day of session 25
    assert _get(robotics, robotics.old[0]).status == "COMPLETED"
    assert (_scope(robotics, robotics.old[0]), _billed(robotics, robotics.old[0])) == old
    assert _balances(robotics)[robotics.old[0]] == before
    service = AttendanceService(robotics.factory, SimpleNamespace(log_event=lambda **_: None), None)
    for number in (25, 26, 27):
        assert ids.student in _roster(robotics, number)
        assert ids.other not in _roster(robotics, number)
        service.save_session_attendance(
            robotics.lessons[ids.one, number], {ids.student: {"status": "Present"}})
    assert _billed(robotics, new) == (25, 26, 27)
    assert set(_preview(robotics)) == {ids.student, ids.other}
    assert _preview(robotics)[ids.student]["sessions_left"] == 69


def test_a_contract_with_sessions_left_is_refused_and_nothing_changes(center):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 96
    _plan(center, 23)
    enrollment = _enroll(center, enrolled_until_session=24)
    _teach(center, *range(1, 23))
    before = _all(center)
    text = f"Còn buổi 23 ({center.today:%d/%m/%Y}), 24 chưa học. Gia hạn sau khi hoàn thành buổi 24."
    row = _preview(center)[center.ids.student]
    assert (row["problem"], row["terms"], row["sessions_left"]) == (text, None, 2)
    with pytest.raises(EnrollmentValidationError) as refused:
        _renew(center, enrollment)
    assert str(refused.value) == text and _all(center) == before


def test_a_cancelled_last_session_moves_the_end_first(center):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 12
    _plan(center, 8)
    enrollment = _enroll(center, enrolled_until_session=4)
    _cancel(center, 4)
    _teach(center, 1, 2, 3)
    assert _preview(center)[center.ids.student]["problem"].startswith("Còn buổi 5 (")
    _cancel(center, 6)
    _teach(center, 5, 7)
    row = _preview(center)[center.ids.student]
    assert row["terms"]["enrolled_from_session"] == 7  # 6 was cancelled
    new = _renew(center, enrollment)
    assert _scope(center, enrollment) == (1, 5) and _scope(center, new)[0] == 7
    assert _billed(center, new) == (7,)


def test_a_second_renewal_follows_the_first(robotics):  # noqa: F811
    first = _renew(robotics, robotics.old[0], enrolled_until_session=26)
    assert _scope(robotics, first) == (25, 26)
    second = _renew(robotics, first)
    assert _scope(robotics, second) == (27, 96) and _billed(robotics, second) == (27,)
    assert [_get(robotics, item).status for item in (robotics.old[0], first, second)] == [
        "COMPLETED", "COMPLETED", "ACTIVE"]


def test_the_start_may_be_later_but_not_inside_the_old_contract(robotics):  # noqa: F811
    before = _all(robotics)
    with pytest.raises(EnrollmentRangeOverlapError, match="bắt đầu từ buổi 25"):
        _renew(robotics, robotics.old[0], enrolled_from_session=24)
    assert _all(robotics) == before
    assert "bắt đầu từ buổi 25" in _preview(
        robotics, enrolled_from_session=20)[robotics.ids.student]["problem"]
    assert _scope(robotics, _renew(
        robotics, robotics.old[0], enrolled_from_session=27, enrolled_until_session=40)) == (27, 40)


def test_a_paused_contract_must_be_resumed_first(center):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 8
    _plan(center, 5)
    enrollment = _enroll(center, enrolled_until_session=4)
    center.enrollments.freeze(enrollment, 3, "Travel", actor=ADMIN)
    _teach(center, 1, 2, 3, 4)
    assert "tạm dừng học phí" in _preview(center)[center.ids.student]["problem"]
    with pytest.raises(InvalidEnrollmentTransitionError, match="tạm dừng học phí"):
        _renew(center, enrollment)
    assert _get(center, enrollment).status == "ACTIVE"
    center.enrollments.resume(enrollment, 4, "Back", actor=ADMIN)
    assert _scope(center, _renew(center, enrollment)) == (5, 8)


def test_a_full_class_can_still_renew(robotics):  # noqa: F811
    with robotics.factory.begin() as db:
        db.get(Class, robotics.ids.one).capacity = 2
        new = Student(student_code="HS009", full_name="New", status="ACTIVE")
        db.add(new)
        db.flush()
        newcomer = new.id
    with pytest.raises(EnrollmentCapacityError):
        _enroll(robotics, student=newcomer)
    assert _get(robotics, _renew(robotics, robotics.old[0])).status == "ACTIVE"


def test_a_class_without_further_sessions_is_named(center):  # noqa: F811
    _plan(center, 4)
    enrollment = _enroll(center)
    _teach(center, 1, 2, 3, 4)
    with pytest.raises(EnrollmentValidationError, match="tăng số buổi của lớp"):
        _renew(center, enrollment)
    assert center.classes.get_contract_alerts([center.ids.one]) == {
        center.ids.one: {"ending": 0, "ended": 1}}


def test_a_renewal_that_fails_half_way_changes_nothing(robotics, monkeypatch):  # noqa: F811
    before, events = _all(robotics), len(robotics.events)
    with robotics.factory() as db:
        logs = db.query(AuditLog).count()

    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(type(robotics.enrollments), "_ensure_no_overlapping_contract", fail)
    with pytest.raises(RuntimeError):
        _renew(robotics, robotics.old[0])
    assert _all(robotics) == before and len(robotics.events) == events
    with robotics.factory() as db:
        assert db.query(AuditLog).count() == logs


def test_a_discount_needs_its_permission_and_is_not_copied(robotics):  # noqa: F811
    with robotics.factory.begin() as db:
        row = db.get(Enrollment, robotics.old[0])
        row.discount_amount, row.discount_type, row.discount_value = 40_000, "FIXED", 40_000
    terms = {"discount_type": "PERCENT", "discount_value": Decimal(10),
             "discount_source": "MANUAL", "discount_reason": "Anh em"}
    before = _all(robotics)
    with pytest.raises(PermissionDeniedError):
        _renew(robotics, robotics.old[0], RECEPTION, **terms)
    assert _all(robotics) == before
    assert _get(robotics, _renew(robotics, robotics.old[0], RECEPTION)).discount_amount == 0
    other = _get(robotics, _renew(robotics, robotics.old[1], **terms))
    assert other.discount_amount == other.agreed_course_fee / 10


def test_a_user_without_finance_view_gets_no_balance(robotics):  # noqa: F811
    row = _preview(robotics, RECEPTION)[robotics.ids.student]
    assert row["old_balance"] is None and row["problem"] == ""
    assert _preview(robotics)[robotics.ids.student]["old_balance"] is not None


def test_a_former_student_needs_a_manager_as_for_any_new_contract(center):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 9
    _plan(center, 5)
    first = _enroll(center)
    center.enrollments.withdraw(first, actor=ADMIN)
    _teach(center, 1)
    second = _enroll(center, enrolled_until_session=3)
    _teach(center, 2, 3)
    before = _all(center)
    assert "nhờ quản lý" in _preview(center, RECEPTION)[center.ids.student]["problem"]
    with pytest.raises(PermissionDeniedError):
        _renew(center, second, RECEPTION)
    assert _all(center) == before
    assert _scope(center, _renew(center, second)) == (4, 9)


@pytest.mark.parametrize(("taught", "expected"), [
    (19, {}), (20, {"ending": 1, "ended": 0}), (23, {"ending": 1, "ended": 0}),
    (24, {"ending": 0, "ended": 1}), (26, {"ending": 0, "ended": 1}),
])
def test_the_class_says_who_is_close_to_the_end(center, taught, expected):  # noqa: F811
    with center.factory.begin() as db:
        db.get(Class, center.ids.one).planned_sessions = 96
    _plan(center, 27)
    _enroll(center, enrolled_until_session=24)
    _enroll(center, class_id=center.ids.two)  # 4 of 4 sessions left
    _teach(center, *range(1, taught + 1))
    alerts = center.classes.get_contract_alerts([center.ids.one, center.ids.two])
    assert alerts.pop(center.ids.two) == {"ending": 1, "ended": 0}
    assert alerts == ({center.ids.one: expected} if expected else {})
    with center.factory.begin() as db:
        db.get(Student, center.ids.student).status = "ARCHIVED"
    assert center.classes.get_contract_alerts([center.ids.one]) == {}


def test_the_audit_log_holds_both_steps(robotics):  # noqa: F811
    robotics.events.clear()
    new = _renew(robotics, robotics.old[0])
    with robotics.factory() as db:
        log = db.query(AuditLog).filter_by(action="ENROLLMENT_COMPLETED").one()
        assert log.target_id == str(robotics.old[0]) and "Gia hạn" in log.details
    assert [(item.enrollment_id, item.action) for item in robotics.events] == [
        (robotics.old[0], "COMPLETED"), (new, "ENROLLED")]
