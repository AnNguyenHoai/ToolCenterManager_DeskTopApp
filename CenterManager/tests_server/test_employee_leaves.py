"""BUG-033: whoever is saved as no longer employed loses the access to the app at once."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from centermanager.models.audit_log import AuditLog
from centermanager.models.employee import Employee
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.repositories.user_repository import UserRepository
from centermanager.services.employee_service import EmployeeValidationError
from stated_versions import current_versions
from test_concurrent_admin import _while_held
from test_rpc_admin import _error, _me, _refresh, _sign_in
from test_rpc_writes import env, write_env  # noqa: F401 (fixtures)

UPDATE = "EmployeeService.update_employee"
LEFT = {"employment_status": Employee.STATUS_TERMINATED}


@pytest.fixture(autouse=True)
def _staff_b_can_sign_in(env) -> None:  # noqa: F811
    """The seeded account of this employee is locked for the tests of unlocking."""
    with env.factory.begin() as db:
        db.query(User).filter(User.username == "staff_b").one().reset_login_attempts()


def _status(env, employee_id: int) -> str:  # noqa: F811
    with env.factory() as db:
        return db.get(Employee, employee_id).employment_status


def _is_active(env, username: str) -> bool:  # noqa: F811
    with env.factory() as db:
        return db.scalars(select(User.is_active).where(User.username == username)).one()


def _user_id(env, username: str) -> int:  # noqa: F811
    with env.factory() as db:
        return db.scalars(select(User.id).where(User.username == username)).one()


def _make_admin(env, username: str) -> None:  # noqa: F811
    with env.factory.begin() as db:
        db.query(User).filter(User.username == username).one().role_id = db.scalars(
            select(Role.id).where(Role.name == "admin")
        ).one()


def _deactivate_the_other_admins(db, but: str) -> None:
    admins = db.query(User).join(Role, User.role_id == Role.id).filter(
        Role.name == "admin", User.username != but
    )
    for user in admins:
        user.is_active = False


def test_the_open_sessions_end_and_no_new_one_starts(env) -> None:  # noqa: F811
    sessions = [_sign_in(env, "staff_b").json() for _ in range(2)]
    assert [_me(env, session).status_code for session in sessions] == [200, 200]

    saved = env.result("manager", UPDATE, env.ids.employee, **LEFT)

    assert saved.employment_status == Employee.STATUS_TERMINATED
    assert saved.user.is_active is False
    for session in sessions:
        assert _me(env, session).status_code == 401
        assert _refresh(env, session).status_code == 401
    assert _sign_in(env, "staff_b").status_code == 401
    # Nobody else is signed out.
    assert _sign_in(env, "staff_a").status_code == 200
    with env.factory() as db:
        log = db.scalars(select(AuditLog).where(AuditLog.action == "USER_DEACTIVATED")).one()
    assert (log.actor_name, log.target_name) == ("manager", "staff_b")
    assert "employee_terminated" in log.details


def test_coming_back_does_not_unlock_the_account(env) -> None:  # noqa: F811
    session = _sign_in(env, "staff_b").json()
    env.result("manager", UPDATE, env.ids.employee, **LEFT)
    env.result("manager", UPDATE, env.ids.employee, employment_status="ACTIVE")
    assert _status(env, env.ids.employee) == "ACTIVE"
    assert _is_active(env, "staff_b") is False
    assert _sign_in(env, "staff_b").status_code == 401

    env.result("admin", "PermissionService.set_user_active", _user_id(env, "staff_b"), True)
    assert _sign_in(env, "staff_b").status_code == 200
    assert _me(env, session).status_code == 401


@pytest.mark.parametrize("values", [
    {"employment_status": "ON_LEAVE"}, {"employment_status": "SUSPENDED"},
    {"employment_status": "ARCHIVED"}, {"phone": "0900000009"},
])
def test_any_other_change_leaves_the_account_alone(env, values) -> None:  # noqa: F811
    session = _sign_in(env, "staff_b").json()
    env.result("manager", UPDATE, env.ids.employee, **values)
    assert _is_active(env, "staff_b") is True
    assert _me(env, session).status_code == 200


def test_an_employee_without_an_account_or_with_a_locked_one_can_leave(env) -> None:  # noqa: F811
    env.result("manager", UPDATE, env.ids.free_employee, **LEFT)
    env.result("admin", "PermissionService.set_user_active", _user_id(env, "staff_b"), False)
    env.result("manager", UPDATE, env.ids.employee, **LEFT)
    assert _status(env, env.ids.free_employee) == _status(env, env.ids.employee) == "TERMINATED"
    with env.factory() as db:
        # Only the one of the administrator: an inactive account is not locked again.
        assert db.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "USER_DEACTIVATED")) == 1


def test_the_last_administrator_is_kept_and_nothing_is_saved(env) -> None:  # noqa: F811
    _make_admin(env, "staff_b")
    with env.factory.begin() as db:
        _deactivate_the_other_admins(db, but="staff_b")
    session = _sign_in(env, "staff_b").json()

    error = _error(env.rpc("manager", UPDATE, env.ids.employee, phone="0900000009", **LEFT))

    assert isinstance(error, EmployeeValidationError)
    assert "quản trị viên cuối cùng" in str(error)
    assert _status(env, env.ids.employee) == "ACTIVE"
    with env.factory() as db:
        assert db.get(Employee, env.ids.employee).phone != "0900000009"
    assert _me(env, session).status_code == 200


def test_the_last_administrator_is_known_only_after_the_change_in_progress(env) -> None:  # noqa: F811
    """The other administrator is deactivated while this call waits for the accounts."""
    _make_admin(env, "staff_b")
    env.token("manager")

    def the_other_leaves(db) -> None:
        UserRepository(db).lock_accounts()
        _deactivate_the_other_admins(db, but="staff_b")

    response = _while_held(
        env, the_other_leaves, lambda: env.rpc("manager", UPDATE, env.ids.employee, **LEFT)
    )
    assert "quản trị viên cuối cùng" in str(_error(response))
    assert _is_active(env, "staff_b") is True


def test_nobody_locks_the_own_account(env) -> None:  # noqa: F811
    own = env.result("manager", "EmployeeService.get_current_employee")
    error = _error(env.rpc("manager", UPDATE, own.id, **LEFT))
    assert isinstance(error, EmployeeValidationError)
    assert "chính mình" in str(error)
    assert _status(env, own.id) == "ACTIVE"
    assert _sign_in(env, "manager").status_code == 200


def test_without_the_permission_nothing_changes(env) -> None:  # noqa: F811
    for employee_id in (env.ids.employee, env.ids.own_employee):
        assert env.rpc("staff_a", UPDATE, employee_id, **LEFT).status_code == 403
    assert _is_active(env, "staff_a") and _is_active(env, "staff_b")


def test_an_outdated_form_locks_nothing(env) -> None:  # noqa: F811
    session = _sign_in(env, "staff_b").json()
    old = current_versions(env.factory, UPDATE, (env.ids.employee,))
    env.result("admin", UPDATE, env.ids.employee, position="Lead")
    response = env.client.post(
        "/api/v1/rpc", headers={"Authorization": f"Bearer {env.token('manager')}"},
        json={"service": "EmployeeService", "method": "update_employee",
              "args": [env.ids.employee], "kwargs": LEFT, **old},
    )
    assert response.status_code == 409, response.text
    assert _is_active(env, "staff_b") is True
    assert _me(env, session).status_code == 200


def test_the_status_is_not_saved_if_the_sessions_cannot_end(env, monkeypatch) -> None:  # noqa: F811
    def fail(*_args) -> None:
        raise RuntimeError("no connection")

    monkeypatch.setattr(env.client.app.state.permission_service, "_on_security_event", fail)
    assert env.rpc("manager", UPDATE, env.ids.employee, **LEFT).status_code == 500
    assert _status(env, env.ids.employee) == "ACTIVE"
    assert _is_active(env, "staff_b") is True
