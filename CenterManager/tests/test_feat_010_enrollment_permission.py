"""Issue #98 (D-024): only enrollment.manage pauses, resumes, transfers and restores."""
from __future__ import annotations

from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import get_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.database.engine import create_engine_for_path
from centermanager.database.mutation_permissions import mutation_permissions
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.services.class_service import ClassService
from centermanager.services.enrollment_service import EnrollmentService
from centermanager.services.enrollment_transfer_service import EnrollmentTransferService
from centermanager.services.permission_service import PermissionDeniedError

ALLOWED = {"admin", "manager"}
SEEDED_ROLES = ("admin", "manager", "teacher", "reception", "finance")
# A custom role: with student.update alone, and with the new permission as well.
CUSTOM_ROLES = {
    "helper": ("student.view", "student.update"),
    "deputy": ("student.view", "student.update", "enrollment.manage"),
}

# name -> (center -> the call); each one succeeds on the data of ``center``.
COMMANDS = {
    "freeze": lambda c: c.enrollments.freeze(c.active, 2, "Travel"),
    "resume": lambda c: c.enrollments.resume(c.paused, 2, "Back"),
    "restore": lambda c: c.enrollments.restore(c.withdrawn, reason="Mistake"),
    "transfer": lambda c: c.transfers.transfer(c.active, c.two, reason="Level"),
    "restore_student": lambda c: c.classes.restore_student(c.one, c.students[2], c.withdrawn, reason="Mistake"),
}
PREVIEWS = {
    "preview_restore": lambda c: c.enrollments.preview_restore(c.withdrawn),
    "preview_restore_student": lambda c: c.classes.preview_restore_student(c.one, c.students[2], c.withdrawn),
}
# What the same people keep doing with student.update.
UNCHANGED = {
    "enroll": lambda c: c.enrollments.enroll(c.students[0], c.two),
    "enroll_student": lambda c: c.classes.enroll_student(c.two, c.students[0]),
    "withdraw": lambda c: c.enrollments.withdraw(c.active, reason="Moved"),
    "complete": lambda c: c.enrollments.complete(c.active),
}


@pytest.fixture
def center(test_db_path):
    engine = create_engine_for_path(test_db_path)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    today = get_clock().today()
    with factory() as db:
        seed_roles_and_permissions(db)
    with factory.begin() as db:
        permissions = {item.name: item for item in db.scalars(select(Permission))}
        for name, granted in CUSTOM_ROLES.items():
            db.add(Role(name=name, display_name=name, permissions=[permissions[item] for item in granted]))
        db.flush()
        for role in db.scalars(select(Role)).unique().all():
            db.add(User(username=f"user_{role.name}", password_hash="x", full_name=role.name, role_id=role.id,
                        is_active=True, force_password_change=False, login_attempts=0))
        students = [Student(student_code=f"HS{n}", full_name=f"Student {n}", status="ACTIVE") for n in range(3)]
        classes = [Class(name=name, course="Python", start_date=today, status="ACTIVE", course_fee=400_000,
                         planned_sessions=4, sessions_per_week=1, duration_months=1) for name in ("ONE", "TWO")]
        db.add_all([*students, *classes,
                    FinancePeriod(duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1))])
        db.flush()
        rows = [
            Enrollment(student_id=student.id, class_id=classes[0].id, class_name="ONE", course_name="Python",
                       start_date=today, status=status, agreed_course_fee=400_000, unit_fee=100_000,
                       planned_sessions=4, enrolled_from_session=1, enrolled_until_session=4, **ended)
            for student, status, ended in (
                (students[0], "ACTIVE", {}), (students[1], "ACTIVE", {}),
                (students[2], "WITHDRAWN", {"withdrawn_from_session": 1, "end_date": today - timedelta(days=1)}),
            )
        ]
        db.add_all(rows)
        db.flush()
        db.add(EnrollmentFreeze(enrollment_id=rows[1].id, start_session=2, reason="Travel"))
        ids = {"active": rows[0].id, "paused": rows[1].id, "withdrawn": rows[2].id,
               "one": classes[0].id, "two": classes[1].id, "students": [item.id for item in students]}
    yield SimpleNamespace(
        factory=factory, **ids, enrollments=EnrollmentService(factory), classes=ClassService(factory),
        transfers=EnrollmentTransferService(factory),
    )
    engine.dispose()


def _as(center, role: str):
    with center.factory() as db:
        user = db.scalars(select(User).where(User.username == f"user_{role}")).unique().one()
        user.role.permission_names  # loaded while the session is open
    return CurrentUserContext(user)


def _rows(center) -> dict:
    with center.factory() as db:
        return {table.name: sorted(map(repr, db.execute(select(table)))) for table in Base.metadata.sorted_tables}


@pytest.mark.parametrize("role", [*SEEDED_ROLES, *CUSTOM_ROLES])
@pytest.mark.parametrize("name", COMMANDS)
def test_only_the_management_changes_a_contract(center, name, role) -> None:
    before = _rows(center)
    with _as(center, role):
        if role in ALLOWED | {"deputy"}:
            COMMANDS[name](center)
            assert _rows(center) != before
        else:
            with pytest.raises(PermissionDeniedError, match="enrollment.manage"):
                COMMANDS[name](center)
            assert _rows(center) == before


@pytest.mark.parametrize("role", [*SEEDED_ROLES, *CUSTOM_ROLES])
@pytest.mark.parametrize("name", PREVIEWS)
def test_the_preview_needs_what_the_restore_needs(center, name, role) -> None:
    with _as(center, role):
        if role in ALLOWED | {"deputy"}:
            assert PREVIEWS[name](center)["enrollment_id"] == center.withdrawn
        else:
            with pytest.raises(PermissionDeniedError, match="enrollment.manage"):
                PREVIEWS[name](center)


@pytest.mark.parametrize("name", UNCHANGED)
def test_reception_still_enrolls_withdraws_and_completes(center, name) -> None:
    before = _rows(center)
    with _as(center, "reception"):
        UNCHANGED[name](center)
    assert _rows(center) != before


def test_an_explicit_actor_is_checked_too(center) -> None:
    with _as(center, "reception"):
        from centermanager.core.current_user import get_current_user
        reception = get_current_user()
    with _as(center, "manager"), pytest.raises(PermissionDeniedError):
        center.enrollments.restore(center.withdrawn, reason="Mistake", actor=reception)


def test_the_write_guard_of_the_local_database_knows_the_permission() -> None:
    insert, update = 18, 23
    for table, action, column in (
        ("enrollments", insert, None), ("enrollments", update, "status"),
        ("enrollments", update, "enrolled_until_session"), ("enrollment_freezes", insert, None),
        ("enrollment_freezes", update, "end_session"), ("enrollment_transfers", insert, None),
        ("class_timeline_events", insert, None), ("timeline_events", insert, None),
        ("audit_logs", insert, None), ("recovery_change_outbox", insert, None),
    ):
        assert "enrollment.manage" in mutation_permissions(table, action, column), (table, column)
    assert "enrollment.manage" not in mutation_permissions("students", update, "full_name")
    assert "enrollment.manage" not in mutation_permissions("incomes", insert)
