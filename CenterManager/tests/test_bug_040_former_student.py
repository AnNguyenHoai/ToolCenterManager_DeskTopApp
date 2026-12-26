"""Issue #127 (BUG-040, D-024): a new enrollment in place of a restore needs enrollment.manage."""
from __future__ import annotations

from datetime import timedelta

import pytest

from centermanager.core.clock import get_clock
from centermanager.core.current_user import get_current_user
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session
from centermanager.services.permission_service import PermissionDeniedError
from tests.test_feat_010_enrollment_permission import (  # noqa: F401
    ALLOWED, CUSTOM_ROLES, SEEDED_ROLES, _as, _rows, center,
)

ENTRANCES = {
    "enroll": lambda c, student, class_id: c.enrollments.enroll(student, class_id),
    "enroll_student": lambda c, student, class_id: c.classes.enroll_student(class_id, student),
}


def _history(center, student: int, class_id: int) -> list[tuple]:  # noqa: F811
    with center.factory() as db:
        rows = db.query(Enrollment).filter_by(student_id=student, class_id=class_id).order_by(Enrollment.id)
        return [(row.status, row.enrolled_from_session, row.enrolled_until_session) for row in rows]


def _change(center, enrollment_id: int, **values) -> None:  # noqa: F811
    with center.factory.begin() as db:
        row = db.get(Enrollment, enrollment_id)
        for name, value in values.items():
            setattr(row, name, value)


@pytest.mark.parametrize("role", [*SEEDED_ROLES, *CUSTOM_ROLES])
@pytest.mark.parametrize("entrance", ENTRANCES)
def test_only_the_management_enrolls_a_former_student(center, entrance, role) -> None:  # noqa: F811
    student, before = center.students[2], _rows(center)
    with _as(center, role):
        if role in ALLOWED | {"deputy"}:
            ENTRANCES[entrance](center, student, center.one)
            assert _history(center, student, center.one) == [("WITHDRAWN", 1, 4), ("ACTIVE", 1, 4)]
        else:
            with pytest.raises(PermissionDeniedError) as refused:
                ENTRANCES[entrance](center, student, center.one)
            assert "nhờ quản lý" in str(refused.value) and "enrollment.manage" not in str(refused.value)
            assert _rows(center) == before


@pytest.mark.parametrize("entrance", ENTRANCES)
def test_the_reported_case(center, entrance) -> None:  # noqa: F811
    """24 sessions: 3 attended, withdrawn, 3 more taught, then reception enrolls again."""
    today, student = get_clock().today(), center.students[0]

    def teach(*numbers: int) -> None:
        with center.factory.begin() as db:
            db.add_all([Session(class_id=class_id, session_number=n, title=f"Lesson {n}", status="Completed",
                                scheduled_date=today, actual_date=today) for n in numbers])

    with center.factory.begin() as db:
        long = Class(name="LONG", course="Python", start_date=today - timedelta(days=60), status="ACTIVE",
                     course_fee=2_400_000, planned_sessions=24, sessions_per_week=1, duration_months=6)
        db.add(long)
        db.flush()
        class_id = long.id
    with _as(center, "reception"):
        first = center.enrollments.enroll(student, class_id)
        teach(1, 2, 3)
        center.enrollments.withdraw(first.id, reason="Moved")
        teach(4, 5, 6)
        before = _rows(center)
        with pytest.raises(PermissionDeniedError):
            center.enrollments.restore(first.id, reason="Back")
        with pytest.raises(PermissionDeniedError):
            ENTRANCES[entrance](center, student, class_id)
        assert _rows(center) == before
    with _as(center, "manager"):
        ENTRANCES[entrance](center, student, class_id)
    assert _history(center, student, class_id) == [("WITHDRAWN", 1, 24), ("ACTIVE", 7, 24)]


@pytest.mark.parametrize("role", ["reception", "teacher", "helper"])
@pytest.mark.parametrize("entrance", ENTRANCES)
@pytest.mark.parametrize("case", ["first time", "after completing", "another class", "merged duplicate"])
def test_other_enrollments_need_no_more_than_before(center, case, entrance, role) -> None:  # noqa: F811
    student, class_id = center.students[2], center.one
    if case == "first time":
        student, class_id = center.students[0], center.two
    elif case == "after completing":
        # It ended before any lesson, so its sessions are free again.
        _change(center, center.withdrawn, status="COMPLETED")
    elif case == "another class":
        class_id = center.two
    else:
        _change(center, center.withdrawn, reconciled_into_enrollment_id=center.active)
    count = len(_history(center, student, class_id))
    with _as(center, role):
        ENTRANCES[entrance](center, student, class_id)
    history = _history(center, student, class_id)
    assert len(history) == count + 1 and history[-1][0] == "ACTIVE"


def test_the_check_and_the_screens_find_the_same_withdrawal(center) -> None:  # noqa: F811
    find = center.enrollments.get_latest_restorable
    assert find(center.students[2], center.one).id == center.withdrawn
    _change(center, center.withdrawn, reconciled_into_enrollment_id=center.active)
    assert find(center.students[2], center.one) is None


def test_an_explicit_actor_is_checked(center) -> None:  # noqa: F811
    with _as(center, "reception"):
        reception = get_current_user()
    with _as(center, "manager"), pytest.raises(PermissionDeniedError):
        center.enrollments.enroll(center.students[2], center.one, actor=reception)
