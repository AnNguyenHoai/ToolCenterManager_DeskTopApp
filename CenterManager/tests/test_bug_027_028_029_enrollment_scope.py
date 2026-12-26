"""Issue #96 (D-021): archived students, cancelled sessions and restored enrollments."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.core.permission_guard import PermissionGuard
from centermanager.database.engine import create_engine_for_path
from centermanager.database.mutation_permissions import mutation_permissions
from centermanager.events.event_bus import EventBus
from centermanager.events.student_events import StudentEnrollmentChanged
from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.audit_service import AuditService
from centermanager.services.class_service import ClassService
from centermanager.services.enrollment_service import (
    EnrollmentRangeOverlapError,
    EnrollmentService,
    EnrollmentValidationError,
    InvalidEnrollmentTransitionError,
)
from centermanager.services.enrollment_transfer_service import (
    EnrollmentTransferService,
    EnrollmentTransferValidationError,
)
from centermanager.services.exceptions import StudentValidationError
from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
from centermanager.services.session_scope import count_sessions, last_session
from centermanager.services.session_service import SessionService, SessionValidationError
from centermanager.services.student_service import StudentService
from centermanager.services.tuition_accrual_service import TuitionAccrualService
from centermanager.services.tuition_adjustment_service import TuitionAdjustmentService

D = Decimal
FEE = 100_000


def _user(role: str, *permissions: str):
    return SimpleNamespace(
        id=1, username=role, full_name=role, role=SimpleNamespace(name=role),
        permissions=set(permissions),
    )


ADMIN = _user("admin", "student.update", "enrollment.manage", "tuition.enrollment.override", "finance.view")
RECEPTION = _user("reception", "student.update")


@pytest.fixture
def center(test_db_path, monkeypatch, tmp_path):
    """Two students and two classes of 4 sessions at 100,000 each."""
    monkeypatch.setattr(PermissionGuard, "require", lambda self, name, user=None: None)
    engine = create_engine_for_path(test_db_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    today = get_clock().today()
    with factory.begin() as db:
        students = [Student(student_code=f"HS00{n}", full_name=f"Student {n}", status="ACTIVE")
                    for n in (1, 2)]
        classes = [
            Class(name=name, course="Python", start_date=today - timedelta(days=60), capacity=9,
                  status="ACTIVE", course_fee=4 * FEE, planned_sessions=4,
                  sessions_per_week=1, duration_months=1)
            for name in ("ONE", "TWO")
        ]
        db.add_all([*students, *classes, FinancePeriod(
            duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1)
        )])
        db.flush()
        ids = SimpleNamespace(student=students[0].id, other=students[1].id,
                              one=classes[0].id, two=classes[1].id)
    events: list = []
    bus = EventBus()
    bus.register(StudentEnrollmentChanged, events.append)
    yield SimpleNamespace(
        factory=factory, ids=ids, today=today, events=events, lessons={},
        students=StudentService(factory, event_bus=bus, attachments_root=tmp_path),
        sessions=SessionService(factory, event_bus=bus),
        enrollments=EnrollmentService(factory, event_bus=bus),
        classes=ClassService(factory, event_bus=bus),
        transfers=EnrollmentTransferService(factory),
        adjustments=TuitionAdjustmentService(factory),
    )
    engine.dispose()


def _plan(center, count: int = 1, *, class_id=None, status: str = "Scheduled", days_ago: int = 0):
    """Add ``count`` sessions to the class through the service."""
    for _ in range(count):
        row = center.sessions.create_session(
            class_id or center.ids.one, "Lesson", center.today - timedelta(days=days_ago), status=status
        )
        center.lessons[row.class_id, row.session_number] = row.id


def _teach(center, *numbers: int, class_id=None, days_ago: int = 0) -> None:
    with center.factory.begin() as db:
        for number in numbers:
            row = db.get(Session, center.lessons[class_id or center.ids.one, number])
            row.status = "Completed"
            row.actual_date = center.today - timedelta(days=days_ago)


def _cancel(center, *numbers: int, class_id=None) -> None:
    for number in numbers:
        center.sessions.cancel_session(center.lessons[class_id or center.ids.one, number])


def _enroll(center, *, student=None, class_id=None, **terms) -> int:
    return center.enrollments.enroll(
        student or center.ids.student, class_id or center.ids.one, actor=ADMIN, **terms
    ).id


def _get(center, enrollment_id: int) -> Enrollment:
    with center.factory() as db:
        row = db.get(Enrollment, enrollment_id)
        list(row.freezes)
        return row


def _scope(center, enrollment_id: int) -> tuple[int, int]:
    row = _get(center, enrollment_id)
    return row.enrolled_from_session, row.enrolled_until_session


def _billed(center, enrollment_id: int) -> tuple[int, ...]:
    result = TuitionAccrualService(center.factory).calculate(enrollment_id, center.today)
    assert result.net_accrued <= result.planned_sessions * result.unit_fee
    return result.billable_session_numbers


def _pay(center, enrollment_id: int, amount: int) -> None:
    with center.factory.begin() as db:
        db.add(Income(
            student_id=center.ids.student, class_id=center.ids.one, enrollment_id=enrollment_id,
            amount=D(amount), income_type="Tuition", payment_method="CASH",
            payment_date=center.today - timedelta(days=30), status=Income.STATUS_ACTIVE,
        ))


def _roster(center, number: int) -> set[int]:
    service = AttendanceService(center.factory, None, None)
    return {item.id for item in service.get_roster_for_session(center.lessons[center.ids.one, number])}


# --- The rule --------------------------------------------------------------------------


@pytest.mark.parametrize(("first", "count", "cancelled", "last"), [
    (1, 4, (), 4), (1, 4, (1,), 5), (1, 4, (4,), 5), (1, 4, (2, 5), 6), (3, 2, (1, 2), 4),
    (3, 2, (3, 4), 6), (1, 1, (), 1),
])
def test_a_contract_covers_its_number_of_sessions_that_are_not_cancelled(first, count, cancelled, last):
    assert last_session(first, count, frozenset(cancelled)) == last
    assert count_sessions(first, last, frozenset(cancelled)) == count


# --- BUG-027: archiving a student ------------------------------------------------------


def test_an_archived_student_is_no_longer_billed_and_the_debt_stays(center):
    _plan(center, 4)
    enrollment_id = _enroll(center)
    other_class = _enroll(center, class_id=center.ids.two)
    classmate = _enroll(center, student=center.ids.other)
    _teach(center, 1)
    center.events.clear()

    with CurrentUserContext(ADMIN):
        center.students.archive_student(center.ids.student)

    _teach(center, 2, 3)
    assert _billed(center, enrollment_id) == (1,)
    row = _get(center, enrollment_id)
    assert (row.status, row.end_date, row.withdrawn_from_session) == ("WITHDRAWN", center.today, 2)
    assert _get(center, other_class).status == "WITHDRAWN"
    assert _get(center, classmate).status == "ACTIVE"
    assert [(item.enrollment_id, item.action, item.previous_status, item.current_status)
            for item in center.events] == [
        (enrollment_id, "WITHDRAWN", "ACTIVE", "WITHDRAWN"),
        (other_class, "WITHDRAWN", "ACTIVE", "WITHDRAWN"),
    ]
    with center.factory() as db:
        logs = db.query(AuditLog).filter_by(action="ENROLLMENT_WITHDRAWN").all()
    assert len(logs) == 2 and all("Lưu trữ học sinh" in log.details for log in logs)
    assert {log.actor_name for log in logs} == {"admin"}


def test_activating_a_student_does_not_open_the_enrollments_again(center):
    enrollment_id = _enroll(center)
    center.students.archive_student(center.ids.student)
    center.students.activate_student(center.ids.student)
    assert _get(center, enrollment_id).status == "WITHDRAWN"


def test_an_open_pause_stops_the_archive_like_a_withdrawal(center):
    enrollment_id, second = _enroll(center), _enroll(center, class_id=center.ids.two)
    center.enrollments.freeze(second, 2, "Travel", actor=ADMIN)
    with pytest.raises(InvalidEnrollmentTransitionError, match="bảo lưu ở lớp: TWO"):
        center.students.archive_student(center.ids.student)
    assert center.students.get_student(center.ids.student).status == "ACTIVE"
    assert _get(center, enrollment_id).status == "ACTIVE"
    center.enrollments.resume(second, 2, "Back", actor=ADMIN)
    center.students.archive_student(center.ids.student)
    assert _get(center, second).status == "WITHDRAWN"


def test_an_archive_that_fails_half_way_changes_nothing(center, monkeypatch):
    first, second = _enroll(center), _enroll(center, class_id=center.ids.two)
    center.events.clear()
    record, calls = AuditService.record_in_session, []

    def fail_at_the_second(self, *args, **kwargs):
        calls.append(kwargs["action"])
        if len(calls) == 2:
            raise RuntimeError("disk full")
        return record(self, *args, **kwargs)

    monkeypatch.setattr(AuditService, "record_in_session", fail_at_the_second)
    with pytest.raises(RuntimeError):
        center.students.archive_student(center.ids.student)
    assert center.students.get_student(center.ids.student).status == "ACTIVE"
    assert _get(center, first).status == _get(center, second).status == "ACTIVE"
    assert center.events == []


def test_an_archived_student_cannot_be_enrolled_restored_or_transferred(center):
    enrollment_id = _enroll(center)
    center.students.archive_student(center.ids.student)
    with pytest.raises(EnrollmentValidationError, match="lưu trữ"):
        _enroll(center, class_id=center.ids.two)
    with pytest.raises(EnrollmentValidationError, match="lưu trữ"):
        center.enrollments.restore(enrollment_id, reason="Back", actor=ADMIN)
    with center.factory.begin() as db:  # an older row, from before BUG-027
        row = db.get(Enrollment, enrollment_id)
        row.status, row.end_date, row.withdrawn_from_session = "ACTIVE", None, None
    with pytest.raises(EnrollmentTransferValidationError, match="lưu trữ"):
        center.transfers.transfer(enrollment_id, center.ids.two, reason="Level", actor=ADMIN)


def test_an_edit_cannot_archive_around_the_open_enrollments(center):
    enrollment_id = _enroll(center)
    with pytest.raises(StudentValidationError, match="Lưu trữ học sinh"):
        center.students.update_student(center.ids.student, status="ARCHIVED")
    center.enrollments.withdraw(enrollment_id, actor=ADMIN)
    center.students.update_student(center.ids.student, status="ARCHIVED")
    with center.factory.begin() as db:  # an older row, from before BUG-027
        db.get(Enrollment, enrollment_id).status = "ACTIVE"
    row = center.students.update_student(center.ids.student, status="ARCHIVED", notes="Moved away")
    assert row.notes == "Moved away"


def test_the_archive_preview_names_the_classes_and_amounts_only_with_finance_view(center):
    _plan(center, 2)
    first, second = _enroll(center), _enroll(center, class_id=center.ids.two)
    _teach(center, 1)
    _pay(center, second, 50_000)
    with CurrentUserContext(ADMIN):
        preview = center.students.preview_archive_student(center.ids.student)
    assert preview == {
        "student_name": "Student 1", "amounts_visible": True, "enrollments": [
            {"enrollment_id": first, "class_name": "ONE", "open_freeze": False, "balance": D(FEE)},
            {"enrollment_id": second, "class_name": "TWO", "open_freeze": False, "balance": D(-50_000)},
        ],
    }
    with CurrentUserContext(RECEPTION):
        preview = center.students.preview_archive_student(center.ids.student)
    assert preview["amounts_visible"] is False
    assert [item["balance"] for item in preview["enrollments"]] == [None, None]


# --- BUG-028: cancelled sessions ---------------------------------------------------------


@pytest.mark.parametrize("cancelled", [(1,), (2,), (4,), (2, 3), (1, 4), (4, 5)])
def test_a_full_course_costs_the_agreed_fee_whatever_was_cancelled(center, cancelled):
    _plan(center, 4)
    enrollment_id = _enroll(center, discount_type="PERCENT", discount_value=D("10"),
                            discount_source="MANUAL", discount_reason="Sibling")
    before = _get(center, enrollment_id)
    for number in cancelled:
        if (center.ids.one, number) not in center.lessons:
            _plan(center)
        _cancel(center, number)
    _plan(center, 4 + len(cancelled) - max(number for _, number in center.lessons))
    taught = [number for number in range(1, 5 + len(cancelled)) if number not in cancelled]
    assert _scope(center, enrollment_id) == (1, taught[-1])
    assert _roster(center, taught[-1]) == {center.ids.student}
    _plan(center)
    _teach(center, *taught, taught[-1] + 1)

    assert _billed(center, enrollment_id) == tuple(taught)
    assert _roster(center, taught[-1] + 1) == set()
    after = _get(center, enrollment_id)
    result = TuitionAccrualService(center.factory).calculate(enrollment_id, center.today)
    assert result.net_accrued == after.agreed_course_fee - after.discount_amount == D("360000")
    for name in ("agreed_course_fee", "planned_sessions", "unit_fee", "discount_amount",
                 "discount_type", "discount_value", "discount_source", "discount_reason",
                 "discount_policy_version"):
        assert getattr(after, name) == getattr(before, name), name


def test_cancelling_a_taught_session_moves_its_fee_to_the_replacement(center):
    _plan(center, 4)
    enrollment_id = _enroll(center)
    _teach(center, 1, 2)
    assert _billed(center, enrollment_id) == (1, 2)
    center.events.clear()
    with CurrentUserContext(ADMIN):
        _cancel(center, 2)
    assert _billed(center, enrollment_id) == (1,)
    assert _scope(center, enrollment_id) == (1, 5)
    assert [(item.enrollment_id, item.action) for item in center.events] == [
        (enrollment_id, "RANGE_MOVED")
    ]
    with center.factory() as db:
        log = db.query(AuditLog).filter_by(action="ENROLLMENT_RANGE_MOVED").one()
    assert log.actor_name == "admin" and '"cancelled_session": 2' in log.details


def _by_method(center) -> None:
    _cancel(center, 2)


def _by_form(center) -> None:
    center.sessions.update_session(center.lessons[center.ids.one, 2], status="Cancelled")


@pytest.mark.parametrize("cancel", [_by_method, _by_form])
def test_both_ways_to_cancel_move_only_the_enrollments_that_are_open(center, cancel):
    _plan(center, 4)
    paused = _enroll(center)
    center.enrollments.freeze(paused, 2, "Travel", actor=ADMIN)
    with center.factory.begin() as db:
        people = [Student(student_code=f"HS1{n}", full_name=str(n)) for n in range(5)]
        db.add_all(people)
        db.flush()
        full, late, partial, gone, done = [person.id for person in people]
    full, late, partial, gone, done = (
        _enroll(center, student=full), _enroll(center, student=late, enrolled_from_session=3),
        _enroll(center, student=partial, enrolled_until_session=2),
        _enroll(center, student=gone), _enroll(center, student=done),
    )
    center.enrollments.withdraw(gone, actor=ADMIN)
    center.enrollments.complete(done, actor=ADMIN)

    cancel(center)
    assert _scope(center, full) == _scope(center, paused) == (1, 5)
    assert _scope(center, partial) == (1, 3) and _get(center, partial).planned_sessions == 2
    assert _scope(center, late) == (3, 4)
    assert _scope(center, gone) == _scope(center, done) == (1, 4)
    center.enrollments.resume(paused, 3, "Back", actor=ADMIN)
    _plan(center)
    _teach(center, 1, 3, 4, 5)
    assert _billed(center, paused) == (1, 4, 5)


def test_a_session_saved_as_cancelled_gives_the_number_back(center):
    enrollment_id = _enroll(center)
    _plan(center, status="Cancelled")
    assert _scope(center, enrollment_id) == (1, 5)
    _plan(center, status="Scheduled")
    assert _scope(center, enrollment_id) == (1, 5)


def test_a_cancelled_session_stays_cancelled_but_can_be_edited(center):
    _plan(center, 2)
    enrollment_id = _enroll(center)
    _cancel(center, 1)
    lesson = center.lessons[center.ids.one, 1]
    for status in ("Scheduled", "Completed", "Postponed"):
        with pytest.raises(SessionValidationError, match="tạo buổi mới"):
            center.sessions.update_session(lesson, status=status)
    assert center.sessions.update_session(lesson, status="Cancelled", note="Rain").note == "Rain"
    with pytest.raises(SessionValidationError, match="already cancelled"):
        center.sessions.cancel_session(lesson)
    assert _scope(center, enrollment_id) == (1, 5)


def test_a_postponed_session_keeps_its_number_and_moves_nothing(center):
    _plan(center, 4)
    enrollment_id = _enroll(center)
    lesson = center.lessons[center.ids.one, 2]
    later = center.today + timedelta(days=7)
    row = center.sessions.update_session(lesson, status="Postponed", scheduled_date=later)
    assert (row.session_number, row.scheduled_date) == (2, later)
    assert _scope(center, enrollment_id) == (1, 4)
    center.sessions.update_session(lesson, status="Scheduled")


def test_a_session_of_an_archived_class_cannot_be_cancelled(center):
    _plan(center, 1)
    center.classes.archive_class(center.ids.one)
    with pytest.raises(SessionValidationError, match="Archived class"):
        _cancel(center, 1)


def test_new_enrollments_and_transfers_count_the_replacement_session(center):
    _plan(center, 4)
    _cancel(center, 2)
    preview = center.enrollments.preview_enrollment_pricing(center.ids.one)
    assert (preview["enrolled_until_session"], preview["planned_sessions"]) == (5, 4)
    assert (preview["class_planned_sessions"], preview["class_last_session"]) == (4, 5)
    assert preview["agreed_course_fee"] == D(4 * FEE)
    assert _scope(center, _enroll(center)) == (1, 5)

    _teach(center, 1)
    preview = center.enrollments.preview_enrollment_pricing(center.ids.one)
    assert (preview["enrolled_from_session"], preview["planned_sessions"]) == (3, 3)
    source = _enroll(center, student=center.ids.other, class_id=center.ids.two)
    preview = center.transfers.preview(source, center.ids.one)
    moved = center.transfers.transfer(source, center.ids.one, reason="Level", actor=ADMIN)
    target = _get(center, moved.target_enrollment_id)
    for name in ("enrolled_from_session", "enrolled_until_session", "planned_sessions",
                 "agreed_course_fee"):
        assert preview[name] == getattr(target, name)
    assert _scope(center, target.id) == (3, 5)
    assert (target.planned_sessions, target.agreed_course_fee) == (3, D(3 * FEE))

    _plan(center)
    _teach(center, 3, 4, 5)
    assert _billed(center, target.id) == (3, 4, 5)


def test_the_class_ends_with_its_last_session_that_is_not_cancelled(center):
    _plan(center, 5)
    _cancel(center, 3)
    _teach(center, 1, 2, 4)
    assert _scope(center, _enroll(center)) == (5, 5)
    source = _enroll(center, student=center.ids.other, class_id=center.ids.two)
    with pytest.raises(EnrollmentValidationError, match="between 1 and 5"):
        center.enrollments.preview_enrollment_pricing(center.ids.one, enrolled_from_session=6)
    with pytest.raises(EnrollmentValidationError, match="cancelled"):
        center.enrollments.preview_enrollment_pricing(
            center.ids.one, enrolled_from_session=3, enrolled_until_session=3)
    _teach(center, 5)
    with pytest.raises(EnrollmentValidationError, match="all planned"):
        center.enrollments.preview_enrollment_pricing(center.ids.one)
    with pytest.raises(EnrollmentTransferValidationError, match="all planned"):
        center.transfers.preview(source, center.ids.one)


# --- BUG-029: restoring an enrollment ----------------------------------------------------


def _withdraw(center, enrollment_id: int, days_ago: int = 0) -> None:
    center.enrollments.withdraw(
        enrollment_id, center.today - timedelta(days=days_ago), actor=ADMIN
    )


def _restore(center, enrollment_id: int) -> list[tuple[int, int]]:
    """Restore as the screen does; the pauses it leaves."""
    preview = center.classes.preview_restore_student(
        center.ids.one, center.ids.student, enrollment_id)
    before = len(_get(center, enrollment_id).freezes)
    with CurrentUserContext(ADMIN):
        row = center.classes.restore_student(
            center.ids.one, center.ids.student, enrollment_id, reason="Back")
    assert row.status == "ACTIVE" and row.end_date is row.withdrawn_from_session is None
    assert preview["enrolled_until_session"] == row.enrolled_until_session
    ranges = [(item.start_session, item.end_session) for item in _get(center, enrollment_id).freezes]
    assert len(ranges) - before <= len(preview["waived_sessions"])
    assert all(any(a <= n <= b for a, b in ranges) for n in preview["waived_sessions"])
    return ranges


@pytest.fixture
def long_class(center):
    with center.factory.begin() as db:
        row = db.get(Class, center.ids.one)
        row.planned_sessions, row.course_fee = 10, 10 * FEE
    _plan(center, 10)
    return center


def test_sessions_during_the_absence_are_waived_and_can_be_refunded(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _pay(center, enrollment_id, 10 * FEE)
    _teach(center, 1, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    _teach(center, 2, 3, 4, days_ago=10)

    assert _restore(center, enrollment_id) == [(2, 4)]
    assert _billed(center, enrollment_id) == (1,)
    assert center.adjustments.preview(enrollment_id)["refundable_amount"] == D(9 * FEE)
    (freeze,) = _get(center, enrollment_id).freezes
    assert "khôi phục ghi danh: Back" in freeze.reason
    assert freeze.created_by == freeze.resumed_by == "admin" and freeze.resumed_at
    with center.factory() as db:
        log = db.query(AuditLog).filter_by(action="ENROLLMENT_RESTORED").one()
    assert '"waived_sessions": [2, 3, 4]' in log.details

    _teach(center, 5, 6)
    assert _billed(center, enrollment_id) == (1, 5, 6)
    assert center.adjustments.preview(enrollment_id)["refundable_amount"] == D(7 * FEE)
    assert _scope(center, enrollment_id) == (1, 10)


def test_two_absences_are_waived_one_after_the_other(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1, days_ago=30)
    _withdraw(center, enrollment_id, days_ago=28)
    _teach(center, 2, 3, days_ago=25)
    assert _restore(center, enrollment_id) == [(2, 3)]
    _teach(center, 4, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=18)
    _teach(center, 5, days_ago=15)
    assert _restore(center, enrollment_id) == [(2, 3), (5, 5)]
    _teach(center, 6)
    assert _billed(center, enrollment_id) == (1, 4, 6)


def test_a_session_cancelled_during_the_absence_moves_the_range(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    _teach(center, 2, 4, days_ago=10)
    _cancel(center, 3)
    assert _scope(center, enrollment_id) == (1, 10)
    # Session 5 was due as well but has not been taught: it stays in the contract.
    _teach(center, 6, days_ago=5)
    assert _restore(center, enrollment_id) == [(2, 2), (4, 4), (6, 6)]
    assert _scope(center, enrollment_id) == (1, 11)
    _teach(center, 5)
    assert _billed(center, enrollment_id) == (1, 5)


def test_a_postponed_session_taught_during_the_absence_is_waived(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1, 3, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    _teach(center, 2, days_ago=10)
    assert _restore(center, enrollment_id) == [(2, 2)]
    assert _billed(center, enrollment_id) == (1, 3)


def test_an_earlier_pause_stays_and_is_not_repeated(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1, days_ago=30)
    center.enrollments.freeze(enrollment_id, 2, "Travel", end_session=4, actor=ADMIN)
    _teach(center, 2, days_ago=25)
    _withdraw(center, enrollment_id, days_ago=20)
    _teach(center, 3, 4, 5, days_ago=10)
    assert _restore(center, enrollment_id) == [(2, 4), (5, 5)]
    _teach(center, 6)
    assert _billed(center, enrollment_id) == (1, 6)


def test_without_a_session_in_between_nothing_is_waived(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1)
    _withdraw(center, enrollment_id)
    assert _restore(center, enrollment_id) == []


def test_an_older_withdrawal_is_resolved_by_its_date_or_refused(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1, 2, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    _teach(center, 3, days_ago=10)
    with center.factory.begin() as db:
        db.get(Enrollment, enrollment_id).withdrawn_from_session = None
    assert _restore(center, enrollment_id) == [(3, 3)]
    _withdraw(center, enrollment_id)
    with center.factory.begin() as db:
        row = db.get(Enrollment, enrollment_id)
        row.withdrawn_from_session = row.end_date = None
    for call in (center.enrollments.preview_restore,
                 lambda id_: center.enrollments.restore(id_, reason="Back", actor=ADMIN)):
        with pytest.raises(EnrollmentValidationError, match="Không xác định được"):
            call(enrollment_id)
    assert _get(center, enrollment_id).status == "WITHDRAWN"


def test_a_restore_is_refused_when_another_contract_covers_the_sessions(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _teach(center, 1, days_ago=20)
    _withdraw(center, enrollment_id, days_ago=15)
    second = _enroll(center)
    _teach(center, 2, days_ago=10)
    _withdraw(center, second)
    with pytest.raises(EnrollmentRangeOverlapError):
        center.enrollments.preview_restore(enrollment_id)
    center.classes.archive_class(center.ids.one)
    with pytest.raises(EnrollmentValidationError, match="archived"):
        center.enrollments.restore(second, reason="Back", actor=ADMIN)


# --- Existing data, permissions ----------------------------------------------------------


def test_the_diagnostics_list_older_rows_and_change_nothing(center):
    _plan(center, 4)
    archived, moved, right = (
        _enroll(center, class_id=center.ids.two), _enroll(center, student=center.ids.other),
        _enroll(center),
    )
    _cancel(center, 2)
    with center.factory.begin() as db:  # as BUG-027 and BUG-028 left them
        db.get(Student, center.ids.student).status = "ARCHIVED"
        db.get(Enrollment, moved).enrolled_until_session = 4
    service = FinanceDiagnosticsService(center.factory)
    page = service.get_findings(as_of_date=center.today)
    assert page.state == "OK"
    assert page.counts_by_rule == {"D01": 0, "D02": 0, "D11": 2, "D12": 1, "D13": 0, "D14": 0, "D15": 0, "D16": 0}
    assert [(item.rule_id, item.enrollment_id) for item in page.findings] == [
        ("D11", archived), ("D11", right), ("D12", moved)
    ]
    finding = page.findings[-1]
    assert (finding.entity_type, finding.observed_amount, finding.payment_date) == (
        "Enrollment", None, None)
    assert "4 buổi" in finding.evidence and "1–4 có 3 buổi" in finding.evidence
    second = service.get_findings(as_of_date=center.today, rule_id="D11", page=2, per_page=1)
    assert [item.enrollment_id for item in second.findings] == [right]
    export = service.export_findings_csv(as_of_date=center.today)
    assert export.state == "OK" and export.total_count == 3
    assert _scope(center, moved) == (1, 4) and _get(center, archived).status == "ACTIVE"

    with center.factory.begin() as db:  # the right number of sessions, but a cancelled last one
        row = db.get(Enrollment, moved)
        row.enrolled_until_session, row.planned_sessions = 2, 1
    assert service.get_findings(as_of_date=center.today, rule_id="D12").total_count == 1


def test_the_write_guard_accepts_the_side_effects_and_nothing_more():
    update = 23
    assert "lesson.cancel" in mutation_permissions("enrollments", update, "enrolled_until_session")
    assert "student.archive" in mutation_permissions("enrollments", update, "withdrawn_from_session")
    for column in ("agreed_course_fee", "discount_amount", "unit_fee", "planned_sessions"):
        allowed = mutation_permissions("enrollments", update, column)
        assert not {"lesson.cancel", "student.archive"} & set(allowed)


def test_no_pause_is_left_open_by_a_restore(long_class):
    center = long_class
    enrollment_id = _enroll(center)
    _withdraw(center, enrollment_id, days_ago=15)
    _teach(center, 1, 2, days_ago=10)
    _restore(center, enrollment_id)
    with center.factory() as db:
        assert db.query(EnrollmentFreeze).filter(EnrollmentFreeze.end_session.is_(None)).count() == 0
    center.enrollments.withdraw(enrollment_id, actor=ADMIN)
