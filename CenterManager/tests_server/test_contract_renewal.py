"""Issue #139 (BUG-042), part b, through the real server, also with two people at once."""

from __future__ import annotations

from decimal import Decimal

import pytest

from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session
from centermanager.repositories.enrollment_repository import EnrollmentRepository
from centermanager.services.enrollment_service import (
    EnrollmentValidationError,
    InvalidEnrollmentTransitionError,
)
from centermanager.wire import decode_exception
from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_concurrent_finance import _run, _waiting_call
from test_enrollment_scope import PLANNED, _billed, _class, _enroll, _get, _refused, _student, _teach

PREVIEW, RENEW = "ClassService.preview_renewals", "ClassService.renew_student"
ALERTS = "ClassService.get_contract_alerts"


def _contracts(env, student: int) -> list[tuple]:  # noqa: F811
    with env.factory() as db:
        return [
            (row.status, row.enrolled_from_session, row.enrolled_until_session)
            for row in db.query(Enrollment).filter_by(student_id=student).order_by(Enrollment.id)
        ]


@pytest.fixture
def ran_out(env):  # noqa: F811
    """A contract of 3 sessions in a class of 8 that has taught 5."""
    class_id, lessons = _class(env)
    student = _student(env, "Ran Out")
    old = _enroll(env, student, class_id, enrolled_until_session=3)
    _teach(env, lessons, 1, 2, 3, 4, 5)
    return class_id, lessons, student, old


def test_reception_renews_without_seeing_the_balance(env, ran_out) -> None:  # noqa: F811
    class_id, lessons, student, old = ran_out
    assert env.result("teacher", ALERTS, [class_id]) == {class_id: {"ending": 0, "ended": 1}}
    assert env.result("manager", PREVIEW, class_id)[0]["old_balance"] == Decimal(300_000)
    (row,) = env.result("reception", PREVIEW, class_id, student_ids=[student])
    assert row["old_balance"] is None and row["terms"]["taught_sessions"] == [4, 5]

    new = env.result("reception", RENEW, class_id, old)
    assert _contracts(env, student) == [("COMPLETED", 1, 3), ("ACTIVE", 4, PLANNED)]
    assert (_billed(env, old), _billed(env, new.id)) == ((1, 2, 3), (4, 5))
    # 6, 7 and 8 are left.
    assert env.result("teacher", ALERTS, [class_id]) == {class_id: {"ending": 1, "ended": 0}}


def test_it_needs_the_right_to_complete_and_to_enroll(env, ran_out) -> None:  # noqa: F811
    class_id, _lessons, student, old = ran_out
    # Every seeded role but this one may complete and enroll today (student.update).
    assert env.rpc("finance", RENEW, class_id, old).status_code == 403
    assert env.rpc("finance", PREVIEW, class_id).status_code == 403
    assert _contracts(env, student) == [("ACTIVE", 1, 3)]


def test_two_people_renewing_at_once_make_one_contract(env, ran_out) -> None:  # noqa: F811
    class_id, _lessons, student, old = ran_out
    answers = []
    _run(*[lambda: answers.append(env.rpc("manager", RENEW, class_id, old))] * 4)
    assert sorted(item.status_code for item in answers)[0] == 200
    refused = [item for item in answers if item.status_code != 200]
    assert len(refused) == 3
    for answer in refused:
        error = decode_exception(answer.json()["error"])
        assert answer.status_code == 409 and type(error) is InvalidEnrollmentTransitionError
        assert "vừa gia hạn" in str(error)
    assert _contracts(env, student) == [("COMPLETED", 1, 3), ("ACTIVE", 4, PLANNED)]


def test_a_session_changed_meanwhile_is_seen_after_the_lock(env, ran_out) -> None:  # noqa: F811
    """Somebody sets a session of the old contract back while the renewal waits."""
    class_id, lessons, student, old = ran_out
    with env.factory() as other:
        EnrollmentRepository(other).lock_scope(class_ids=[class_id])
        with _waiting_call(other, lambda: env.rpc("manager", RENEW, class_id, old)) as (_, answers):
            row = other.get(Session, lessons[3])
            row.status, row.actual_date = "Scheduled", None
            other.commit()
    assert "Còn buổi 3 (" in _refused(answers[0], EnrollmentValidationError)
    assert _get(env, old).status == "ACTIVE" and len(_contracts(env, student)) == 1
