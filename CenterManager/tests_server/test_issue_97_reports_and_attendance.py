"""Issue #97 (BUG-030, FEAT-006, BUG-037) through the real server."""

from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text

from centermanager.models.attendance import Attendance
from centermanager.models.audit_log import AuditLog
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.session import Session
from centermanager.repositories.attendance_repository import AttendanceRepository
from centermanager.services.enrollment_service import EnrollmentValidationError
from test_concurrent_codes import env, seeded_env  # noqa: F401
from test_concurrent_finance import _waiting_call
from test_enrollment_scope import (
    FEE, _billed, _class, _enroll, _get, _refused, _student, _teach,
)
from test_rpc_reads import TODAY

REPORT = "StudentReportService.get_student_report_data"
SAVE = "AttendanceService.save_session_attendance"
COUNTS = "AttendanceService.get_missing_attendance_counts"
LIST = "MonthlyAttendanceExceptionService.list_sessions"
COMPLETE = "SessionService.complete_scheduled_session"


def _logged(env, session_id: int) -> list[AuditLog]:  # noqa: F811
    with env.factory() as db:
        return list(db.scalars(select(AuditLog).where(
            AuditLog.action == "SESSION_COMPLETED_WITHOUT_ATTENDANCE",
            AuditLog.target_id == str(session_id),
        )))


def test_the_report_lists_debt_and_prepaid_apart(env) -> None:  # noqa: F811
    student = _student(env)
    (left, lessons), (paid_ahead, _) = _class(env), _class(env)
    ended = _enroll(env, student, left)
    _teach(env, lessons, 1, 2, 3, days_ago=40)
    env.result("admin", "EnrollmentService.withdraw", ended, TODAY - timedelta(days=39))
    credit = _enroll(env, student, paid_ahead)
    env.result(
        "finance", "IncomeService.create_tuition_payment_with_credit",
        student_id=student, class_id=paid_ahead, enrollment_id=credit, amount=Decimal(300_000),
        payment_method="CASH", payment_date=TODAY, credit_amount=Decimal(100_000),
        credit_reason="Discount", invoice_status="INVOICED",
    )
    env.result("finance", "TuitionAdjustmentService.refund", credit, Decimal(150_000), "CASH",
               TODAY, reason="Part", idempotency_key="issue-97", invoice_status="INVOICED")

    tuition = env.result("manager", REPORT, student).tuition
    lines = {line.status: line for line in tuition.lines}
    assert (lines["WITHDRAWN"].accrued, lines["WITHDRAWN"].owed) == (3 * FEE, 3 * FEE)
    ahead = lines["ACTIVE"]
    assert (ahead.money, ahead.discount, ahead.refunded, ahead.prepaid) == (
        300_000, 50_000, 150_000, 200_000)
    assert (tuition.total_owed, tuition.total_prepaid) == (3 * FEE, 200_000)
    assert tuition.last_payment_date == TODAY

    answer = env.rpc("teacher", REPORT, student)
    assert answer.status_code == 200 and "Decimal" not in answer.text and "$dec" not in answer.text
    assert env.result("teacher", REPORT, student).tuition is None


@pytest.mark.parametrize("by_form", [False, True])
def test_a_forgotten_sheet_is_logged_labelled_and_listed(env, by_form) -> None:  # noqa: F811
    class_id, lessons = _class(env, lessons=2)
    students = [_student(env, name) for name in ("Forgotten One", "Forgotten Two")]
    enrollments = [_enroll(env, item, class_id) for item in students]
    if by_form:
        env.result("teacher", "SessionService.update_session", lessons[1], status="Completed")
    else:
        env.result("teacher", COMPLETE, lessons[1])
    (log,) = _logged(env, lessons[1])
    assert json.loads(log.details)["missing_attendance"] == 2 and log.actor_name == "teacher"
    assert "Forgotten" not in f"{log.details}{log.summary}{log.target_name}"
    assert [_billed(env, item) for item in enrollments] == [(1,), (1,)]

    month = {"year": TODAY.year, "month": TODAY.month, "class_id": class_id}
    assert env.result("teacher", COUNTS, class_id) == {lessons[1]: 2}
    answer = env.rpc("teacher", LIST, **month)
    assert "Decimal" not in answer.text and "$dec" not in answer.text  # no amounts
    (row,) = env.result("teacher", LIST, **month)
    assert (row["session_id"], row["missing"]) == (lessons[1], 2)

    env.result("teacher", SAVE, lessons[1], {item: {"status": "Present"} for item in students})
    assert env.result("teacher", COUNTS, class_id) == {}
    assert env.result("teacher", LIST, **month) == []
    assert len(_logged(env, lessons[1])) == 1


@pytest.mark.parametrize("name", [COMPLETE, "SessionService.update_session"])
def test_a_completion_waits_for_a_sheet_that_is_being_saved(env, name) -> None:  # noqa: F811
    class_id, lessons = _class(env, lessons=1)
    student = _student(env)
    _enroll(env, student, class_id)
    kwargs = {} if name == COMPLETE else {"status": "Completed"}
    with env.factory() as saving:
        repository = AttendanceRepository(saving)
        repository.lock_sheet(lessons[1])
        with _waiting_call(
            saving, lambda: env.rpc("admin", name, lessons[1], **kwargs)
        ) as (pid, answers):
            assert saving.scalar(text(
                "SELECT count(*) FROM pg_locks WHERE pid = :pid AND locktype = 'transactionid'"
            ), {"pid": pid}) == 0
            repository.add(Attendance(
                session_id=lessons[1], student_id=student, status="Present"))
            saving.commit()
    assert answers[0].status_code == 200, answers[0].text
    assert _logged(env, lessons[1]) == []


def test_a_restore_is_refused_until_the_absence_is_settled(env) -> None:  # noqa: F811
    class_id, lessons = _class(env)
    student = _student(env)
    enrollment = _enroll(env, student, class_id)
    _teach(env, lessons, 1, days_ago=20)
    env.result("admin", "EnrollmentService.withdraw", enrollment, TODAY - timedelta(days=15))
    day = TODAY - timedelta(days=10)
    env.result("admin", "SessionService.update_session", lessons[2], scheduled_date=day)
    place = (class_id, student, enrollment)
    for name, extra in (("preview_restore_student", {}), ("restore_student", {"reason": "Back"})):
        message = _refused(
            env.rpc("admin", f"ClassService.{name}", *place, **extra), EnrollmentValidationError)
        assert f"#2 ({day:%d/%m/%Y})" in message and "đánh dấu hoàn thành" in message
    with env.factory() as db:
        assert db.scalars(select(EnrollmentFreeze).where(
            EnrollmentFreeze.enrollment_id == enrollment)).all() == []
        assert db.get(Session, lessons[2]).status == "Scheduled"
    assert _get(env, enrollment).status == "WITHDRAWN"

    env.result("admin", COMPLETE, lessons[2])
    assert _logged(env, lessons[2]) == []  # nobody was enrolled on that day
    env.result("admin", "ClassService.restore_student", *place, reason="Back")
    assert _billed(env, enrollment) == (1,)
