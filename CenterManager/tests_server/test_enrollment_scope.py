"""Issue #96 (BUG-027, 028, 029) through the real server, also with commands at the same moment."""

from __future__ import annotations

import threading
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from centermanager.core.capabilities import Capability
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.repositories.enrollment_repository import EnrollmentRepository
from centermanager.security.password import hash_password
from centermanager.services.enrollment_service import EnrollmentValidationError
from centermanager.services.session_service import SessionValidationError
from centermanager.services.tuition_accrual_service import TuitionAccrualService
from centermanager.wire import decode_exception
from test_concurrent_codes import WAIT_SECONDS, env, seeded_env  # noqa: F401
from test_concurrent_finance import _run, _waiting_call
from test_rpc_reads import PASSWORD, TODAY

PLANNED = 8
FEE = Decimal("100000")
ROUNDS = 8


def _class(env, lessons: int = PLANNED) -> tuple[int, dict[int, int]]:  # noqa: F811
    """A class of 8 sessions at 100,000 each, and its lessons by number."""
    class_id = env.result(
        "admin", "ClassService.create_class", f"Class {uuid4().hex[:8]}", course="Python",
        start_date=TODAY - timedelta(days=60), course_fee=int(PLANNED * FEE),
        planned_sessions=PLANNED, sessions_per_week=1, duration_months=2, capacity=50,
    ).id
    rows = [env.result("admin", "SessionService.create_session", class_id, "Lesson", TODAY)
            for _ in range(lessons)]
    return class_id, {row.session_number: row.id for row in rows}


def _student(env, name: str = "New") -> int:  # noqa: F811
    return env.result("admin", "StudentService.create_student", name).id


def _enroll(env, student_id: int, class_id: int, **terms) -> int:  # noqa: F811
    return env.result("admin", "ClassService.enroll_student", class_id, student_id, **terms).id


def _teach(env, lessons: dict[int, int], *numbers: int, days_ago: int = 0) -> None:  # noqa: F811
    with env.factory.begin() as db:
        for number in numbers:
            row = db.get(Session, lessons[number])
            row.status, row.actual_date = "Completed", TODAY - timedelta(days=days_ago)


def _get(env, enrollment_id: int) -> Enrollment:  # noqa: F811
    with env.factory() as db:
        return db.get(Enrollment, enrollment_id)


def _billed(env, enrollment_id: int) -> tuple[int, ...]:  # noqa: F811
    return TuitionAccrualService(env.factory).calculate(
        enrollment_id, TODAY
    ).billable_session_numbers


def _refused(response, error_type: type) -> str:
    assert response.status_code == 422, response.text
    error = decode_exception(response.json()["error"])
    assert type(error) is error_type
    return str(error)


def _older_data(env) -> dict[str, int]:  # noqa: F811
    """Enrollments that break the rules of BUG-027 and BUG-028."""
    with env.factory() as db:
        repository = EnrollmentRepository(db)
        return {rule: repository.count_diagnostic_cases(rule) for rule in ("D11", "D12")}


# --- The three bugs ----------------------------------------------------------------------


def test_archiving_a_student_ends_the_enrollments_and_their_billing(env) -> None:  # noqa: F811
    (first, lessons), (second, _) = _class(env), _class(env)
    student = _student(env)
    ended = [_enroll(env, student, first), _enroll(env, student, second)]
    _teach(env, lessons, 1)
    preview = env.result("admin", "StudentService.preview_archive_student", student)
    assert [item["enrollment_id"] for item in preview["enrollments"]] == ended
    assert [item["balance"] for item in preview["enrollments"]] == [FEE, Decimal(0)]

    env.result("admin", "StudentService.archive_student", student)
    _teach(env, lessons, 2, 3)
    assert _billed(env, ended[0]) == (1,)
    assert {_get(env, item).status for item in ended} == {"WITHDRAWN"}
    assert _get(env, ended[0]).withdrawn_from_session == 2
    message = _refused(
        env.rpc("admin", "ClassService.enroll_student", first, student), EnrollmentValidationError
    )
    assert "lưu trữ" in message
    env.result("admin", "StudentService.activate_student", student)
    assert {_get(env, item).status for item in ended} == {"WITHDRAWN"}


@pytest.mark.parametrize("cancel", ["cancel_session", "update_session"])
def test_a_cancelled_session_is_replaced_in_the_contract(env, cancel) -> None:  # noqa: F811
    class_id, lessons = _class(env)
    early = _enroll(env, _student(env), class_id)
    for number in (2, PLANNED):
        terms = {"status": "Cancelled"} if cancel == "update_session" else {}
        env.result("manager", f"SessionService.{cancel}", lessons[number], **terms)
    late = _enroll(env, _student(env, "Late"), class_id, enrolled_from_session=3)
    assert "tạo buổi mới" in _refused(
        env.rpc("manager", "SessionService.update_session", lessons[2], status="Scheduled"),
        SessionValidationError,
    )
    for _ in range(3):
        row = env.result("manager", "SessionService.create_session", class_id, "Lesson", TODAY)
        lessons[row.session_number] = row.id
    taught = (1, 3, 4, 5, 6, 7, 9, 10)
    _teach(env, lessons, *taught, 11)

    assert _billed(env, early) == taught
    result = TuitionAccrualService(env.factory).calculate(early, TODAY)
    assert result.net_accrued == _get(env, early).agreed_course_fee == PLANNED * FEE
    # Sessions 3 to 10 without the cancelled number 8.
    assert _billed(env, late) == taught[1:]
    assert _get(env, late).agreed_course_fee == 7 * FEE


def test_a_restore_waives_the_sessions_that_were_missed(env) -> None:  # noqa: F811
    class_id, lessons = _class(env)
    student = _student(env)
    enrollment = _enroll(env, student, class_id)
    env.result("admin", "IncomeService.create_income", PLANNED * FEE, "Tuition",
               student_id=student, class_id=class_id, enrollment_id=enrollment,
               payment_method="CASH", payment_date=TODAY, invoice_status="INVOICED")
    _teach(env, lessons, 1, days_ago=20)
    env.result("admin", "EnrollmentService.withdraw", enrollment, TODAY - timedelta(days=15))
    _teach(env, lessons, 2, 3, 4, days_ago=10)
    env.result("admin", "SessionService.cancel_session", lessons[5])

    place = (class_id, student, enrollment)
    preview = env.result("admin", "ClassService.preview_restore_student", *place)
    assert preview["waived_sessions"] == [2, 3, 4]
    env.result("admin", "ClassService.restore_student", *place, reason="Back")
    with env.factory() as db:
        rows = db.execute(select(EnrollmentFreeze.start_session, EnrollmentFreeze.end_session)
                          .where(EnrollmentFreeze.enrollment_id == enrollment)).all()
    assert [tuple(row) for row in rows] == [(2, 4)]
    assert _get(env, enrollment).enrolled_until_session == preview["enrolled_until_session"] == 9
    adjustment = env.result("admin", "TuitionAdjustmentService.preview", enrollment)
    assert adjustment["refundable_amount"] == 7 * FEE
    _teach(env, lessons, 6)
    assert _billed(env, enrollment) == (1, 6)


def test_the_archive_preview_shows_amounts_only_with_finance_view(env) -> None:  # noqa: F811
    with env.factory.begin() as db:
        role = Role(name="archivist", display_name="Archivist")
        role.permissions = db.scalars(select(Permission).where(
            Permission.name == Capability.STUDENT_ARCHIVE.value
        )).all()
        db.add(role)
        db.flush()
        db.add(User(username="archivist", password_hash=hash_password(PASSWORD), full_name="A",
                    role_id=role.id, is_active=True, force_password_change=False, login_attempts=0))
    preview = env.result("archivist", "StudentService.preview_archive_student", env.ids.student)
    assert preview["amounts_visible"] is False
    assert preview["enrollments"] and {item["balance"] for item in preview["enrollments"]} == {None}


# --- At the same moment ------------------------------------------------------------------


def test_cancelling_and_enrolling_together_keep_every_contract_whole(env) -> None:  # noqa: F811
    before = _older_data(env)
    class_id, lessons = _class(env)
    students = [[_student(env, f"S{worker}-{n}") for n in range(ROUNDS)] for worker in range(3)]
    start, answers = threading.Barrier(4, timeout=WAIT_SECONDS), []

    def enroll(worker: int) -> None:
        for number in range(ROUNDS):
            start.wait()
            answers.append(env.rpc(
                "admin", "ClassService.enroll_student", class_id, students[worker][number],
                enrolled_from_session=1 + number % 3,
            ))

    def cancel() -> None:
        for number in range(PLANNED, PLANNED - ROUNDS, -1):
            start.wait()
            answers.append(env.rpc("admin", "SessionService.cancel_session", lessons[number]))

    _run(*(lambda worker=worker: enroll(worker) for worker in range(3)), cancel)
    assert {answer.status_code for answer in answers} == {200}
    with env.factory() as db:
        rows = db.scalars(select(Enrollment).where(Enrollment.class_id == class_id)).all()
        assert len(rows) == 3 * ROUNDS
        for row in rows:
            assert row.enrolled_until_session == PLANNED + row.planned_sessions
    assert _older_data(env) == before


def test_archiving_and_enrolling_together_leave_no_open_enrollment(env) -> None:  # noqa: F811
    classes = [_class(env, lessons=1)[0] for _ in range(3)]
    students = [_student(env, f"S{n}") for n in range(ROUNDS)]
    start, answers = threading.Barrier(4, timeout=WAIT_SECONDS), []

    def repeat(name: str, arguments) -> None:
        for student in students:
            start.wait()
            answers.append(env.rpc("admin", name, *arguments(student)))

    _run(*(
        lambda class_id=class_id: repeat(
            "ClassService.enroll_student", lambda student: (class_id, student))
        for class_id in classes
    ), lambda: repeat("StudentService.archive_student", lambda student: (student,)))
    assert {answer.status_code for answer in answers} <= {200, 422}
    with env.factory() as db:
        assert {db.get(Student, item).status for item in students} == {"ARCHIVED"}
        open_ = select(Enrollment).where(
            Enrollment.student_id.in_(students), Enrollment.status == "ACTIVE")
        assert db.scalars(open_).all() == []


def test_mixed_enrollment_commands_never_deadlock(env) -> None:  # noqa: F811
    before = _older_data(env)
    (first, lessons), (second, others) = _class(env), _class(env)
    students = [_student(env, f"S{n}") for n in range(ROUNDS)]
    enrollments = [_enroll(env, student, first) for student in students]
    answers = []

    def send(name: str, *args, **kwargs) -> None:
        answers.append(env.rpc("admin", name, *args, **kwargs))

    def leave_and_return() -> None:
        for student, enrollment in zip(students, enrollments):
            send("EnrollmentService.withdraw", enrollment)
            send("ClassService.restore_student", first, student, enrollment, reason="Back")

    def transfer() -> None:
        for enrollment in reversed(enrollments):
            send("EnrollmentTransferService.transfer", enrollment, second, reason="Level")

    def cancel() -> None:
        for number in range(1, 5):
            send("SessionService.cancel_session", others[number])
            send("SessionService.update_session", lessons[number], status="Cancelled")

    def archive() -> None:
        for student in students[::3]:
            send("StudentService.archive_student", student)

    _run(leave_and_return, transfer, cancel, archive)
    assert {answer.status_code for answer in answers} <= {200, 409, 422}, answers
    assert _older_data(env) == before


# How each command is sent, given the ids of a student enrolled in ``class_``.
COMMANDS = {
    "ClassService.enroll_student": lambda i: ((i.class_, i.newcomer), {}),
    "StudentService.archive_student": lambda i: ((i.student,), {}),
    "SessionService.cancel_session": lambda i: ((i.lesson,), {}),
    "SessionService.create_session": lambda i: (
        (i.class_, "Holiday", TODAY), {"status": "Cancelled"}
    ),
    "SessionService.update_session": lambda i: ((i.lesson,), {"status": "Cancelled"}),
    "SessionService.complete_scheduled_session": lambda i: ((i.lesson,), {}),
    "EnrollmentTransferService.transfer": lambda i: (
        (i.enrollment, i.other_class), {"reason": "Level"}
    ),
    "EnrollmentService.freeze": lambda i: ((i.enrollment, 2, "Travel"), {}),
    "EnrollmentService.withdraw": lambda i: ((i.enrollment,), {}),
    "ClassService.renew_student": lambda i: ((i.class_, i.run_out), {}),
    "ClassService.restore_student": lambda i: (
        (i.class_, i.away, i.ended), {"reason": "Back"}
    ),
}


@pytest.mark.parametrize(("name", "held"), [
    ("ClassService.enroll_student", "newcomer"), ("ClassService.enroll_student", "class"),
    ("StudentService.archive_student", "student"), ("StudentService.archive_student", "class"),
    ("SessionService.cancel_session", "class"), ("SessionService.create_session", "class"),
    ("SessionService.update_session", "class"),
    ("SessionService.complete_scheduled_session", "class"),
    ("EnrollmentTransferService.transfer", "student"),
    ("EnrollmentTransferService.transfer", "class"),
    ("EnrollmentTransferService.transfer", "other_class"),
    ("EnrollmentService.freeze", "student"), ("EnrollmentService.freeze", "class"),
    ("EnrollmentService.withdraw", "student"), ("EnrollmentService.withdraw", "class"),
    ("ClassService.renew_student", "regular"), ("ClassService.renew_student", "class"),
    ("ClassService.restore_student", "away"), ("ClassService.restore_student", "class"),
])
def test_a_command_waits_for_the_others_before_any_row_lock(env, name, held) -> None:  # noqa: F811
    class_id, lessons = _class(env, lessons=1)
    ids = SimpleNamespace(
        class_=class_id, lesson=lessons[1], other_class=_class(env, lessons=0)[0],
        student=_student(env), newcomer=_student(env), away=_student(env),
        regular=_student(env),
    )
    ids.enrollment = _enroll(env, ids.student, class_id)
    ids.ended = _enroll(env, ids.away, class_id)
    ids.run_out = _enroll(env, ids.regular, class_id, enrolled_until_session=1)
    if name == "ClassService.renew_student":
        _teach(env, lessons, 1)
    env.result("admin", "EnrollmentService.withdraw", ids.ended)
    args, kwargs = COMMANDS[name](ids)
    lock = {
        "class": {"class_ids": [ids.class_]}, "other_class": {"class_ids": [ids.other_class]},
    }.get(held) or {"student_id": getattr(ids, held)}
    with env.factory() as other_user:
        EnrollmentRepository(other_user).lock_scope(**lock)
        with _waiting_call(other_user, lambda: env.rpc("admin", name, *args, **kwargs)) as waiting:
            pid, answers = waiting
            # A row lock taken before this wait could be part of a deadlock.
            assert other_user.scalar(text(
                "SELECT count(*) FROM pg_locks WHERE pid = :pid AND locktype = 'transactionid'"
            ), {"pid": pid}) == 0
    assert answers[0].status_code == 200, answers[0].text
