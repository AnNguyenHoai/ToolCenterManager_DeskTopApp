"""TECH-107a: who may see and change teachers, employees, hours, shifts and registrations."""

from __future__ import annotations

import inspect
from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest

from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.models.user import User
from centermanager.services.employee_admin_management_service import (
    EmployeeAdminManagementValidationError,
)
from centermanager.services.employee_schedule_service import EmployeeScheduleValidationError
from centermanager.services.employee_service import EmployeeNotFoundError, EmployeeValidationError
from centermanager.services.employee_work_registration_service import (
    EmployeeWorkRegistrationValidationError,
)
from centermanager.services.employee_working_time_service import (
    EmployeeWorkingTimeValidationError,
)
from centermanager.services.teacher_service import TeacherNotFoundError, TeacherValidationError
from centermanager.wire import decode_exception
from centermanager_server.rpc.registry import RPC_METHODS, Requires
from staff_cases import (
    ALLOWED_ROLES,
    EXPECTED_CAPABILITY,
    PARITY_CASES,
    SERVICE_ENFORCED_READS,
    SERVICE_ENFORCED_WRITES,
    WRITE_CASES,
)
from test_rpc_writes import ROLES, env, write_env  # noqa: F401 (fixtures)

STAFF_CASES = {**PARITY_CASES, **WRITE_CASES}
MANAGEMENT = {"admin", "manager"}
# Reads of another employee's rows, and of all teachers.
READ_ROLES = {
    **{name: MANAGEMENT for name in PARITY_CASES},
    **{name: MANAGEMENT | {"teacher", "reception"}
       for name in PARITY_CASES if name.startswith("Teacher")},
    "TeacherAssignmentService.list_available_classes": MANAGEMENT,
    "TeacherAssignmentService.get_assigned_classes": MANAGEMENT,
    # Every role has an own profile and an own registration.
    "EmployeeService.list_visible_employees": set(ROLES),
}
# Methods of one employee's rows; the others take no employee.
OF_ONE_EMPLOYEE = sorted(
    name for name in SERVICE_ENFORCED_READS
    if name not in {
        "EmployeeService.list_visible_employees",
        "EmployeeWorkRegistrationService.get_period",
        "EmployeeWorkRegistrationService.list_all",
    }
)


def _method(env, name: str):
    service, method = name.split(".")
    return env.client.app.state.rpc_registry.resolve(service, method)


def _taking(env, parameter: str) -> list[str]:
    return sorted(
        name for name in STAFF_CASES
        if parameter in inspect.signature(_method(env, name)).parameters
    )


def _own(env) -> SimpleNamespace:
    """The seeded ids with employee A in the place of employee B."""
    return SimpleNamespace(**{**vars(env.ids), "employee": env.ids.own_employee})


def _assert_refused_argument(response) -> None:
    assert response.status_code == 422, response.text
    assert response.json()["error"] == {"type": "INVALID_ARGUMENTS"}


# --- Server-owned parameters ----------------------------------------------------


def test_a_forged_admin_is_refused_by_every_method(env) -> None:
    with env.remote.factory() as db:
        admin = db.query(User).filter(User.username == "admin").one()
        assert admin.role.name == "admin"
    names = _taking(env, "user")
    assert len(names) > 30
    for name in names:
        service, method = name.split(".")
        # A policy that names a capability refuses the teacher before the arguments.
        role = "admin" if isinstance(RPC_METHODS[service][method], Requires) else "teacher"
        args, kwargs = STAFF_CASES[name](env.ids)
        for forged in (admin, None):
            _assert_refused_argument(env.rpc(role, name, *args, **kwargs, user=forged))
        if role == "admin":
            assert env.rpc("teacher", name, *args, **kwargs, user=admin).status_code == 403

        signature = inspect.signature(_method(env, name))
        if signature.parameters["user"].kind is inspect.Parameter.KEYWORD_ONLY:
            continue
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        bound.arguments["user"] = admin
        _assert_refused_argument(env.rpc(role, name, *bound.args, **bound.kwargs))
    assert env.remote.fingerprint() == env.remote.seeded


def test_the_client_cannot_choose_the_time_of_a_check_in_or_check_out(env) -> None:
    assert _taking(env, "at") == [
        "EmployeeWorkingTimeService.check_in", "EmployeeWorkingTimeService.check_out",
    ]
    moment = datetime(2026, 1, 5, 8, 0)
    for name in _taking(env, "at"):
        args, _ = WRITE_CASES[name](env.ids)
        for at in (moment, None):
            _assert_refused_argument(env.rpc("manager", name, *args, at=at))
            _assert_refused_argument(env.rpc("manager", name, *args, at))
    assert env.remote.fingerprint() == env.remote.seeded


def test_check_in_and_check_out_use_the_time_of_the_center(env, at_center_time) -> None:
    """The operating system runs on UTC, where 06:30 in Vietnam is still the day before."""
    for hour, minute in ((6, 30), (8, 0)):
        at_center_time(2026, 12, 5, hour, minute, 42)
        entry = env.result("staff_a", "EmployeeWorkingTimeService.check_in", env.ids.own_employee)
        assert (entry.work_date, entry.start_time) == (date(2026, 12, 5), time(hour, minute))

        at_center_time(2026, 12, 5, hour, minute + 20)
        entry = env.result("staff_a", "EmployeeWorkingTimeService.check_out", entry.id)
        assert (entry.work_date, entry.end_time) == (date(2026, 12, 5), time(hour, minute + 20))


def test_the_registration_week_changes_at_midnight_of_the_center(env, at_center_time) -> None:
    # Monday in Vietnam, still Sunday on UTC. Long before the seeded weeks, which move
    # with the day of the test run and one of which is closed.
    at_center_time(2026, 3, 2, 6, 0)
    create = "EmployeeWorkRegistrationService.create"
    hours = (time(8), time(12))
    own = env.ids.own_employee
    assert env.rpc("staff_a", create, own, date(2026, 3, 2), *hours).status_code == 422
    assert env.rpc("staff_a", create, own, date(2026, 3, 9), *hours).status_code == 200


def test_a_new_teacher_joins_on_the_date_of_the_center(env, at_center_time) -> None:
    at_center_time(2026, 12, 5, 1, 30)
    teacher = env.result("manager", "TeacherService.create_teacher", "Teacher Early")
    assert teacher.join_date == date(2026, 12, 5)


# --- Roles ------------------------------------------------------------------------


def test_every_staff_method_has_approved_roles() -> None:
    exposed = {
        f"{service}.{method}"
        for service, methods in RPC_METHODS.items()
        if service.startswith(("Teacher", "Employee"))
        for method in methods
    }
    assert exposed == set(READ_ROLES) | set(ALLOWED_ROLES)
    assert SERVICE_ENFORCED_READS.isdisjoint(set().union(*EXPECTED_CAPABILITY.values()))


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", sorted(READ_ROLES))
def test_read_is_allowed_for_exactly_the_approved_roles(env, name: str, role: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    expected = 200 if role in READ_ROLES[name] else 403
    assert env.rpc(role, name, *args, **kwargs).status_code == expected


@pytest.mark.parametrize("name", sorted(SERVICE_ENFORCED_READS | SERVICE_ENFORCED_WRITES))
def test_a_user_without_permissions_is_refused_by_the_service(env, name: str) -> None:
    args, kwargs = STAFF_CASES[name](env.ids)
    response = env.rpc("no_reads", name, *args, **kwargs)
    if name == "EmployeeService.get_current_employee":
        # The own identity of any account that is not an administrator's.
        assert response.status_code == 200
        return
    assert response.status_code == 403
    assert env.remote.fingerprint() == env.remote.seeded


# --- Own rows and other people's --------------------------------------------------


@pytest.mark.parametrize("name", OF_ONE_EMPLOYEE)
def test_an_employee_reads_only_the_own_rows(env, name: str) -> None:
    args, kwargs = PARITY_CASES[name](_own(env))
    assert env.rpc("staff_a", name, *args, **kwargs).status_code == 200
    args, kwargs = PARITY_CASES[name](env.ids)
    assert env.rpc("staff_a", name, *args, **kwargs).status_code == 403
    assert env.rpc("manager", name, *args, **kwargs).status_code == 200


def test_an_employee_sees_only_the_own_profile_in_the_list(env) -> None:
    rows = env.result("staff_a", "EmployeeService.list_visible_employees")
    assert [row.id for row in rows] == [env.ids.own_employee]
    assert len(env.result("manager", "EmployeeService.list_visible_employees")) > 1


def _employee_ids(value) -> set[int]:
    """Every ``employee_id`` at any depth of an encoded answer."""
    if isinstance(value, dict):
        found = {value["employee_id"]} if isinstance(value.get("employee_id"), int) else set()
        return found.union(*map(_employee_ids, value.values()))
    return set().union(*map(_employee_ids, value)) if isinstance(value, list) else set()


def test_no_answer_to_an_employee_carries_another_employee(env) -> None:
    """Related rows travel with a result, so look at the whole answer."""
    own = _own(env)
    for week in ("next_week", "past_week"):
        ids = SimpleNamespace(**{
            **vars(own), "next_week": getattr(own, week), "past_week": getattr(own, week)
        })
        for name in sorted(SERVICE_ENFORCED_READS - {"EmployeeWorkRegistrationService.list_all"}):
            args, kwargs = PARITY_CASES[name](ids)
            response = env.rpc("staff_a", name, *args, **kwargs)
            assert response.status_code == 200, response.text
            for other in ("Employee B", "Employee Submitted", "Employee Draft"):
                assert other not in response.text, name
            assert _employee_ids(response.json()) <= {env.ids.own_employee}, name
    # The same check does find the ids in an answer for the manager.
    response = env.rpc("manager", "EmployeeWorkRegistrationService.list_all", env.ids.next_week)
    assert {env.ids.employee, env.ids.own_employee} <= _employee_ids(response.json())


@pytest.mark.parametrize("name", sorted(SERVICE_ENFORCED_WRITES))
def test_an_employee_cannot_change_anothers_rows(env, name: str) -> None:
    if name == "EmployeeService.get_current_employee":
        assert env.result("staff_a", name).id == env.ids.own_employee
        return
    args, kwargs = WRITE_CASES[name](env.ids)
    assert env.rpc("staff_a", name, *args, **kwargs).status_code == 403
    assert env.remote.fingerprint() == env.remote.seeded


def test_an_employee_changes_the_own_rows(env) -> None:
    ids, week = env.ids, env.ids.next_week
    working_time, registration = "EmployeeWorkingTimeService", "EmployeeWorkRegistrationService"
    changed = env.result("staff_a", "EmployeeService.update_employee", ids.own_employee,
                         phone="0966666666")
    assert changed.phone == "0966666666"

    booking = env.result("staff_a", f"{working_time}.create_booking",
                         ids.own_employee, ids.worked_day, time(13), time(17))
    env.result("staff_a", f"{working_time}.update_booking", booking.id,
               work_date=ids.worked_day, start_time=time(14), end_time=time(17), work_type="WORK")
    env.result("staff_a", f"{working_time}.delete_entry", booking.id)

    env.result("staff_a", f"{registration}.create",
               ids.own_employee, week + timedelta(days=1), time(8), time(12))
    env.result("staff_a", f"{registration}.update", ids.own_block,
               work_date=week, start_time=time(9), end_time=time(11), work_type="WORK")
    env.result("staff_a", f"{registration}.delete", ids.own_block)
    submitted = env.result("staff_a", f"{registration}.submit_week", ids.own_employee, week)
    assert submitted.status == EmployeeWorkRegistration.STATUS_SUBMITTED


def test_an_employee_cannot_change_the_own_position_or_schedule(env) -> None:
    own = _own(env)
    assert env.rpc("staff_a", "EmployeeService.update_employee", own.employee,
                   position="Manager").status_code in {403, 422}
    args, kwargs = WRITE_CASES["EmployeeScheduleService.add_rule"](own)
    assert env.rpc("staff_a", "EmployeeScheduleService.add_rule", *args, **kwargs).status_code == 403
    # The planner's draft of the own week stays hidden as well.
    for name in ("list_employee_week", "registered_vs_scheduled"):
        response = env.rpc("staff_a", f"EmployeeScheduleService.{name}", own.employee, own.next_week)
        assert response.status_code == 403
    assert env.remote.fingerprint() == env.remote.seeded


# --- Admin-only -------------------------------------------------------------------


def test_an_administrator_deletes_a_closed_registration(env) -> None:
    env.result("admin", "EmployeeAdminManagementService.delete_registration",
               env.ids.closed_registration, reason="Wrong person")
    with env.remote.factory() as db:
        assert db.get(EmployeeWorkRegistration, env.ids.closed_registration) is None


@pytest.mark.parametrize(("name", "case", "status", "error"), [
    ("TeacherService.get_teacher", lambda i: ((999999,), {}), 404, TeacherNotFoundError),
    ("TeacherService.create_teacher", lambda i: ((" ",), {}), 422, TeacherValidationError),
    ("EmployeeService.get_employee", lambda i: ((999999,), {}), 404, EmployeeNotFoundError),
    ("EmployeeService.update_employee", lambda i: ((i.employee,), {"email": "nobody"}), 422,
     EmployeeValidationError),
    ("EmployeeWorkingTimeService.check_in", lambda i: ((i.submitted_employee,), {}), 422,
     EmployeeWorkingTimeValidationError),
    ("EmployeeScheduleService.freeze_week", lambda i: ((i.next_week,), {}), 422,
     EmployeeScheduleValidationError),
    ("EmployeeWorkRegistrationService.close_week", lambda i: ((i.next_week,), {}), 422,
     EmployeeWorkRegistrationValidationError),
    ("EmployeeAdminManagementService.delete_employee",
     lambda i: ((i.free_employee,), {"reason": " "}), 422, EmployeeAdminManagementValidationError),
])
def test_domain_error_reaches_the_client_as_its_own_class(env, name, case, status, error) -> None:
    args, kwargs = case(env.ids)
    response = env.rpc("admin", name, *args, **kwargs)
    assert response.status_code == status, response.text
    assert type(decode_exception(response.json()["error"])) is error
    assert env.remote.fingerprint() == env.remote.seeded
