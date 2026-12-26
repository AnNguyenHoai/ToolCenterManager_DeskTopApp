"""TECH-107a: teachers, hours, shifts and registrations changed at the same moment."""

from __future__ import annotations

import threading
import time as clock_time
from collections import Counter
from datetime import time, timedelta

import pytest
from sqlalchemy import func, select, text

from centermanager.core.current_user import CurrentUserContext
from centermanager.models.employee import Employee
from centermanager.models.employee_schedule import (
    EmployeeScheduleAssignment,
    EmployeeScheduleRule,
    EmployeeScheduleWeek,
)
from centermanager.models.employee_work_registration import (
    EmployeeWorkRegistration,
    EmployeeWorkRegistrationBlock,
)
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.repositories.employee_schedule_repository import EmployeeScheduleRepository
from centermanager.repositories.employee_work_registration_period_repository import (
    EmployeeWorkRegistrationPeriodRepository,
)
from centermanager.repositories.teacher_repository import TeacherRepository
from centermanager.services.employee_service import EmployeeService
from test_concurrent_codes import (  # noqa: F401 (fixtures)
    ROUNDS,
    WAIT_SECONDS,
    WORKERS,
    _all_succeeded,
    _at_the_same_time,
    env,
    seeded_env,
)


@pytest.fixture
def employees(env) -> list[int]:
    """One employee without any rows for each round."""
    with env.factory.begin() as db:
        rows = [
            Employee(employee_code=f"EMP-{100 + number:05d}", full_name=f"Round {number}",
                     employment_status="ACTIVE")
            for number in range(ROUNDS)
        ]
        db.add_all(rows)
        db.flush()
        return [row.id for row in rows]


def _count(env, model, *conditions) -> int:
    with env.factory() as db:
        return db.scalar(select(func.count()).select_from(model).where(*conditions))


def _assert_one_winner_each_round(responses) -> None:
    assert Counter(response.status_code for response in responses) == {
        200: ROUNDS, 422: (WORKERS - 1) * ROUNDS,
    }


def _assert_consecutive(codes, prefix: str) -> None:
    numbers = sorted(int(code.removeprefix(prefix)) for code in codes)
    assert numbers == list(range(numbers[0], numbers[0] + WORKERS * ROUNDS))


# --- Codes ------------------------------------------------------------------------


def test_teachers_added_at_the_same_time_get_their_own_codes(env) -> None:
    teachers = _all_succeeded(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "TeacherService.create_teacher", f"Teacher {worker}-{round_}"
    )))
    _assert_consecutive([teacher.teacher_code for teacher in teachers], "TCH")


def test_employees_added_at_the_same_time_get_their_own_codes(env) -> None:
    """Both ways to add one share the lock, though only the first is exposed over RPC."""
    permissions = env.client.app.state.permission_service
    service = EmployeeService(
        env.factory, permission_service=env.client.app.state.permission_service
    )
    admin = permissions.get_user(permissions.get_user_by_username("admin").id)

    def add(worker: int, round_: int) -> None:
        username = f"new-{worker}-{round_}"
        if worker % 2:
            permissions.create_user_with_temp_password(username, username, "teacher")
        else:
            with CurrentUserContext(admin):
                service.create_employee_with_account(username, username, "teacher")

    _at_the_same_time(add)
    with env.factory() as db:
        codes = db.scalars(
            select(Employee.employee_code).where(Employee.full_name.like("new-%"))
        ).all()
    assert len(codes) == WORKERS * ROUNDS
    _assert_consecutive(codes, "EMP-")


def test_screens_opened_together_create_one_profile_per_account(env) -> None:
    service = EmployeeService(
        env.factory, permission_service=env.client.app.state.permission_service
    )
    with env.factory.begin() as db:
        role = db.scalar(select(Role).where(Role.name == "teacher"))
        db.add_all([
            User(username=f"old-{number}", password_hash="x", full_name=f"Old {number}",
                 role_id=role.id, is_active=True, force_password_change=False, login_attempts=0)
            for number in range(ROUNDS)
        ])
    permissions = env.client.app.state.permission_service
    accounts = [
        permissions.get_user(permissions.get_user_by_username(f"old-{number}").id)
        for number in range(ROUNDS)
    ]
    found = _at_the_same_time(
        lambda worker, round_: (round_, service.get_current_employee(accounts[round_]).id)
    )
    assert len(found) == WORKERS * ROUNDS
    assert len(set(found)) == ROUNDS
    assert _count(env, Employee, Employee.full_name.like("Old %")) == ROUNDS


# --- One winner -------------------------------------------------------------------


def test_only_one_of_several_check_ins_succeeds(env, employees) -> None:
    _assert_one_winner_each_round(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "EmployeeWorkingTimeService.check_in", employees[round_]
    )))
    assert _count(
        env, EmployeeWorkingTimeEntry, EmployeeWorkingTimeEntry.employee_id.in_(employees)
    ) == ROUNDS


def test_overlapping_bookings_are_saved_once(env, employees) -> None:
    _assert_one_winner_each_round(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "EmployeeWorkingTimeService.create_booking",
        employees[round_], env.ids.worked_day, time(8 + worker), time(13),
    )))


def test_overlapping_schedule_rules_are_saved_once(env, employees) -> None:
    _assert_one_winner_each_round(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "EmployeeScheduleService.add_rule",
        employees[round_], 2, time(8 + worker), time(13), env.ids.past_week,
    )))
    assert _count(
        env, EmployeeScheduleRule, EmployeeScheduleRule.employee_id.in_(employees)
    ) == ROUNDS


def test_overlapping_shifts_of_a_week_are_saved_once(env, employees) -> None:
    week = env.ids.next_week
    with env.factory.begin() as db:
        period_id = db.scalar(select(EmployeeWorkRegistrationPeriod.id).where(
            EmployeeWorkRegistrationPeriod.week_start == week
        ))
        for employee_id in employees:
            registration = EmployeeWorkRegistration(
                employee_id=employee_id, period_id=period_id, status="ACCEPTED"
            )
            registration.blocks.append(EmployeeWorkRegistrationBlock(
                work_date=week, start_time=time(8), end_time=time(17)
            ))
            db.add(registration)
    _assert_one_winner_each_round(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "EmployeeScheduleService.add_week_assignment",
        employees[round_], week, time(8 + worker), time(13),
    )))
    assert _count(
        env, EmployeeScheduleAssignment, EmployeeScheduleAssignment.employee_id.in_(employees)
    ) == ROUNDS


def test_blocks_of_one_registration_are_all_kept(env, employees) -> None:
    week = env.ids.next_week
    _all_succeeded(_at_the_same_time(lambda worker, round_: env.rpc(
        "manager", "EmployeeWorkRegistrationService.create",
        employees[round_], week, time(8 + worker), time(9 + worker),
    )))
    assert _count(
        env, EmployeeWorkRegistration, EmployeeWorkRegistration.employee_id.in_(employees)
    ) == ROUNDS


def test_a_new_week_is_created_once(env) -> None:
    first = env.ids.next_week + timedelta(days=70)
    weeks = [first + timedelta(days=7 * number) for number in range(ROUNDS)]

    def create(worker: int, round_: int) -> None:
        with env.factory.begin() as db:
            EmployeeWorkRegistrationPeriodRepository(db).get_or_create(weeks[round_])
        with env.factory.begin() as db:
            EmployeeScheduleRepository(db).get_or_create_week(weeks[round_])

    _at_the_same_time(create)
    for model in (EmployeeWorkRegistrationPeriod, EmployeeScheduleWeek):
        assert _count(env, model, model.week_start.in_(weeks)) == ROUNDS


# --- Waiting ----------------------------------------------------------------------


def _wait_until_blocked(env, thread: threading.Thread) -> None:
    deadline = clock_time.monotonic() + WAIT_SECONDS
    with env.factory() as watcher:
        while not watcher.scalar(text(
            "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock'"
            " AND datname = current_database()"
        )):
            watcher.rollback()
            assert thread.is_alive(), "the call must wait"
            assert clock_time.monotonic() < deadline
            clock_time.sleep(0.02)


@pytest.mark.parametrize(("name", "case", "hold"), [
    ("TeacherService.create_teacher", lambda i: ("Teacher",),
     lambda db, i: TeacherRepository(db).lock_teacher_codes()),
    ("EmployeeScheduleService.publish_week", lambda i: (i.next_week,),
     lambda db, i: EmployeeScheduleRepository(db).get_or_create_week(i.next_week)),
    ("EmployeeWorkRegistrationService.close_week", lambda i: (i.past_week,),
     lambda db, i: EmployeeWorkRegistrationPeriodRepository(db).get_for_registration(i.past_week)),
])
def test_a_write_waits_for_the_one_in_progress(env, name, case, hold) -> None:
    responses = []
    thread = threading.Thread(
        target=lambda: responses.append(env.rpc("manager", name, *case(env.ids)))
    )
    with env.factory() as other_user:
        hold(other_user, env.ids)
        thread.start()
        try:
            _wait_until_blocked(env, thread)
            assert responses == []
        finally:
            other_user.rollback()
            thread.join(WAIT_SECONDS)
    assert [response.status_code for response in responses] == [200], responses[0].text
