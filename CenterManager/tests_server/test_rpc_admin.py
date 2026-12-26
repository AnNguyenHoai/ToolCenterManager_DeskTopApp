"""TECH-107b: accounts, roles, the audit log and the center's settings over RPC."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text, update

from centermanager.core.clock import get_clock
from centermanager.models.audit_log import AuditLog
from centermanager.models.employee import Employee
from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.security.password import hash_password, verify_password
from centermanager.services.configuration_service import (
    ConfigurationService,
    ConfigurationValidationError,
)
from centermanager.services.permission_service import (
    RoleLifecycleError,
    UserLifecycleError,
    UserNotFoundError,
)
from centermanager.wire import decode_exception
from centermanager_server.auth.tokens import InvalidToken
from centermanager_server.rpc.registry import RPC_METHODS
from admin_cases import ALLOWED_ROLES, PARITY_CASES, READ_ROLES, WRITE_CASES
from staff_cases import SERVICE_ENFORCED_READS, SERVICE_ENFORCED_WRITES
from staff_cases import PARITY_CASES as STAFF_READS
from staff_cases import WRITE_CASES as STAFF_WRITES
from test_rpc_reads import MISSING_ID, PASSWORD
from test_rpc_writes import ROLES, env, write_env  # noqa: F401 (fixtures)

SERVICES = ("PermissionService", "AuditService", "CenterSettingsService", "BackupStatusService")
SETTINGS = "CenterSettingsService"


def _sign_in(env, username: str, password: str = PASSWORD):
    env.client.app.state.login_rate_limiter._by_ip.clear()
    env.client.app.state.login_rate_limiter._by_username.clear()
    return env.client.post("/api/v1/auth/login", json={
        "username": username, "password": password, "client_version": "1.2.0",
    })


def _me(env, session: dict):
    return env.client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {session['access_token']}"}
    )


def _refresh(env, session: dict):
    return env.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": session["refresh_token"]}
    )


def _error(response, status: int = 422) -> Exception:
    assert response.status_code == status, response.text
    return decode_exception(response.json()["error"])


def _user_id(env, username: str) -> int:
    with env.factory() as db:
        return db.scalars(select(User.id).where(User.username == username)).one()


def _audit(env, action: str) -> AuditLog:
    with env.factory() as db:
        return db.scalars(select(AuditLog).where(AuditLog.action == action)).one()


# --- Roles ------------------------------------------------------------------------


def test_every_administration_method_has_approved_roles() -> None:
    exposed = {f"{service}.{method}" for service in SERVICES for method in RPC_METHODS[service]}
    assert exposed == set(READ_ROLES) | set(ALLOWED_ROLES)


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", sorted(READ_ROLES))
def test_read_is_allowed_for_exactly_the_approved_roles(env, name: str, role: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    expected = 200 if role in READ_ROLES[name] else 403
    assert env.rpc(role, name, *args, **kwargs).status_code == expected


@pytest.mark.parametrize("name", sorted(
    name for name in WRITE_CASES if name.startswith("PermissionService.")
))
def test_the_specific_permission_is_not_enough_without_user_manage(env, name: str) -> None:
    """A custom role may hold every permission of the matrix except user.manage."""
    with env.factory.begin() as db:
        source = db.scalars(select(Role).where(Role.name == "all_reads")).unique().one()
        limited = Role(name="almost", display_name="Almost")
        limited.permissions = [p for p in source.permissions if p.name != "user.manage"]
        db.add(limited)
        db.flush()
        db.execute(update(User).where(User.username == "no_reads").values(role_id=limited.id))
    args, kwargs = WRITE_CASES[name](env.ids)
    before = env.remote.fingerprint()
    assert env.rpc("no_reads", name, *args, **kwargs).status_code == 403
    assert env.remote.fingerprint() == before


# --- Not on the server --------------------------------------------------------------


def test_tools_for_one_computer_or_the_whole_database_are_not_exposed(env) -> None:
    names = {
        "AdminDataResetService", "GitConfigService", "BackupOperationsService",
        "SystemOperationsService", "ConfigurationService", "BackupService",
        "CollaborationManager",
    }
    composed = env.client.app.state.rpc_registry._services
    assert names.isdisjoint(RPC_METHODS) and names.isdisjoint(composed)
    # Nor under another name.
    assert names.isdisjoint(type(service).__name__ for service in composed.values())
    for name in sorted(names):
        response = env.rpc("admin", f"{name}.load")
        assert response.status_code == 403
        assert response.json()["error"] == {"type": "RPC_NOT_ALLOWED"}
    # Takes a password hash chosen by the caller.
    assert env.rpc("admin", "PermissionService.create_user").status_code == 403


# --- Ending sessions ----------------------------------------------------------------


@pytest.mark.parametrize(("name", "arguments"), [
    ("set_user_active", (False,)), ("reset_user_password", ()), ("delete_user", ()),
])
def test_the_next_call_and_the_refresh_are_refused(env, name: str, arguments) -> None:
    sessions = [_sign_in(env, "target").json() for _ in range(2)]
    assert [_me(env, session).status_code for session in sessions] == [200, 200]

    env.result("admin", f"PermissionService.{name}", env.ids.target_user, *arguments)

    for session in sessions:
        assert _me(env, session).status_code == 401
        assert _refresh(env, session).status_code == 401
    assert _sign_in(env, "target").status_code == 401


def test_activating_again_does_not_bring_the_old_session_back(env) -> None:
    session = _sign_in(env, "target").json()
    env.result("admin", "PermissionService.set_user_active", env.ids.target_user, False)
    env.result("admin", "PermissionService.set_user_active", env.ids.target_user, True)
    assert _me(env, session).status_code == 401
    assert _refresh(env, session).status_code == 401
    assert _sign_in(env, "target").status_code == 200


def test_a_sign_in_checked_before_a_reset_opens_no_session_after_it(env) -> None:
    state = env.client.app.state
    checked = state.permission_service.authenticate_user("target", PASSWORD)
    env.result("admin", "PermissionService.reset_user_password", env.ids.target_user)
    with pytest.raises(InvalidToken):
        state.session_service.start(checked.id, password_hash=checked.password_hash)


# --- Accounts -----------------------------------------------------------------------


def test_an_administrator_cannot_lock_delete_or_demote_the_own_account(env) -> None:
    own = _user_id(env, "admin")
    with env.factory.begin() as db:
        # A second administrator, so that the last-administrator rule is not the reason.
        role = db.scalar(select(User.role_id).where(User.id == own))
        db.execute(update(User).where(User.id == env.ids.target_user).values(role_id=role))
    before = env.remote.fingerprint()
    for name, arguments in (
        ("set_user_active", (False,)), ("delete_user", ()),
        ("update_user_role", ("teacher",)), ("update_user", (None, None, None, "teacher")),
    ):
        error = _error(env.rpc("admin", f"PermissionService.{name}", own, *arguments))
        assert type(error) is UserLifecycleError
        assert "your own account" in str(error)
    assert env.remote.fingerprint() == before


def test_an_account_named_in_other_records_is_kept(env) -> None:
    """Its name stays in the history, so it can only be deactivated."""
    linked = _error(env.rpc("admin", "PermissionService.delete_user", _user_id(env, "staff_a")))
    assert type(linked) is UserLifecycleError and "EMP-00002" in str(linked)
    # Accepted the seeded work registrations.
    named = _error(env.rpc("admin", "PermissionService.delete_user", _user_id(env, "all_reads")))
    assert type(named) is UserLifecycleError and "Deactivate" in str(named)
    assert env.remote.fingerprint() == env.remote.seeded


def test_unlocking_lets_the_user_sign_in_again(env) -> None:
    assert _sign_in(env, "staff_b").status_code == 423
    unlocked = env.result("admin", "PermissionService.unlock_user", env.ids.locked_user)
    assert unlocked.login_attempts == 0 and not unlocked.is_locked
    assert _sign_in(env, "staff_b").status_code == 200
    assert _audit(env, "USER_UNLOCKED").target_id == str(env.ids.locked_user)


def test_a_new_employee_account_signs_in_with_the_temporary_password(env) -> None:
    args, kwargs = WRITE_CASES["PermissionService.create_user_with_temp_password"](env.ids)
    created = env.result("admin", "PermissionService.create_user_with_temp_password",
                         *args, **kwargs)
    session = _sign_in(env, "newcomer", created._temporary_password)
    assert session.status_code == 200
    me = _me(env, session.json()).json()
    assert me["user"]["force_password_change"] is True and me["role"]["name"] == "teacher"
    with env.factory() as db:
        employee = db.query(Employee).filter(Employee.user_id == created.id).one()
    assert (employee.full_name, employee.employee_code) == ("New Comer", "EMP-00006")


def test_temporary_passwords_are_sent_once_and_stored_nowhere(env, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    args, kwargs = WRITE_CASES["PermissionService.create_user_with_temp_password"](env.ids)
    creation = env.rpc("admin", "PermissionService.create_user_with_temp_password",
                       *args, **kwargs)
    created = creation.json()["result"]["f"]["_temporary_password"]
    reset = env.rpc("admin", "PermissionService.reset_user_password", env.ids.target_user)
    replaced = reset.json()["result"]
    assert len(created) == len(replaced) == 10 and created != replaced
    for response, secret in ((creation, created), (reset, replaced)):
        assert response.text.count(secret) == 1
        assert response.json()["events"] == []

    new_user = _user_id(env, "newcomer")
    with env.factory() as db:
        assert verify_password(created, db.get(User, new_user).password_hash)[0]
        hashes = list(db.scalars(select(User.password_hash)))
        tables = [table for (table,) in db.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()"
        ))]
        assert "audit_logs" in tables
        stored = "\n".join(
            row for table in tables
            for row in db.scalars(text(f'SELECT t::text FROM "{table}" t'))
        )
        audit = "\n".join(db.scalars(text("SELECT t::text FROM audit_logs t")))
    assert "USER_CREATED" in audit and "USER_PASSWORD_RESET" in audit
    later = "".join(
        env.rpc("admin", name, *PARITY_CASES[name](env.ids)[0]).text
        for name in ("PermissionService.get_all_users", "AuditService.search_logs_page")
    ) + env.rpc("admin", "PermissionService.get_user", new_user).text
    assert "newcomer" in later
    for secret in (created, replaced):
        assert secret not in stored and secret not in later and secret not in caplog.text
    assert not any(item in caplog.text or item in audit for item in hashes)


def test_a_failed_account_query_does_not_log_its_values(env, caplog, monkeypatch) -> None:
    """The statement of a new account carries its password hash."""
    from centermanager.repositories.user_repository import UserRepository

    monkeypatch.setattr(UserRepository, "get_by_username", lambda self, username: None)
    before = env.remote.fingerprint()
    response = env.rpc("admin", "PermissionService.create_user_with_temp_password",
                       "target", "Secretname", "teacher")
    assert response.status_code == 500
    assert "RPC execution failed" in caplog.text and "uq_user_username" in caplog.text
    assert "Secretname" not in caplog.text and "$argon2" not in caplog.text
    assert env.remote.fingerprint() == before


@pytest.mark.parametrize(("name", "case", "status", "error"), [
    ("update_user", lambda i: (MISSING_ID, "X"), 404, UserNotFoundError),
    ("delete_user", lambda i: (MISSING_ID,), 404, UserNotFoundError),
    ("update_user_role", lambda i: (i.target_user, "nobody"), 422, ValueError),
    ("create_user_with_temp_password", lambda i: ("target", "Twice", "teacher"), 422, ValueError),
    ("create_role", lambda i: ("custom", "Twice", None, []), 422, ValueError),
    ("create_role", lambda i: ("Bad Name", "Bad", None, []), 422, ValueError),
    ("create_role", lambda i: ("fresh", "Fresh", None, ["no.such"]), 422, ValueError),
    ("delete_role", lambda i: (i.some_role,), 422, RoleLifecycleError),
])
def test_domain_error_reaches_the_client_as_its_own_class(env, name, case, status, error) -> None:
    response = env.rpc("admin", f"PermissionService.{name}", *case(env.ids))
    assert type(_error(response, status)) is error
    assert env.remote.fingerprint() == env.remote.seeded


# --- Roles and permissions ------------------------------------------------------------


def test_a_custom_role_is_created_changed_and_deleted(env) -> None:
    service = "PermissionService"
    role = env.result("admin", f"{service}.create_role", "helper", "Helper", None, ["student.view"])
    env.result("admin", f"{service}.update_role", role.id, "Helper 2", "Text",
               ["class.view", "student.view"])
    stored = env.result("admin", f"{service}.get_role", role.id)
    assert (stored.display_name, stored.permission_names) == (
        "Helper 2", {"class.view", "student.view"}
    )
    env.result("admin", f"{service}.delete_role", role.id)
    assert env.result("admin", f"{service}.get_role", role.id) is None


def test_permissions_of_a_system_role_do_not_change(env) -> None:
    with env.factory() as db:
        teacher = db.scalars(select(Role).where(Role.name == "teacher")).unique().one()
    for name, arguments in (
        ("update_role", ("Teacher", None, ["student.view"])), ("delete_role", ()),
    ):
        response = env.rpc("admin", f"PermissionService.{name}", teacher.id, *arguments)
        assert type(_error(response)) is RoleLifecycleError
    assert env.remote.fingerprint() == env.remote.seeded


# --- Audit log ------------------------------------------------------------------------


def test_the_log_is_filtered_and_paged_on_the_server(env) -> None:
    name = "AuditService.search_logs_page"
    env.result("admin", "PermissionService.update_user", env.ids.target_user, "100%_Real")
    env.result("admin", f"{SETTINGS}.save", {"center_name": "Trung tâm"})
    rows, total = env.result("admin", name, module="system")
    assert total == 1 and rows[0].action == "CENTER_SETTINGS_UPDATED"
    assert env.result("admin", name, result="failed") == ([], 0)
    # Every column the screen searches; % and _ are ordinary characters.
    assert env.result("admin", name, "OLD ADMIN")[1] == env.result("admin", name, "bulk_")[1] == 25
    assert env.result("admin", name, "Trung tâm")[1] == 1
    assert env.result("admin", name, "%")[1] == env.result("admin", name, "bulk%")[1] == 0
    assert env.result("admin", name, "bulk", page=3, per_page=10)[0][-1].action == "BULK_00"
    for bad in ({"page": 0}, {"per_page": 0}, {"per_page": 501}, {"unknown": 1}):
        assert env.rpc("admin", name, **bad).status_code == 422, bad


# --- Settings of the center --------------------------------------------------------------


def test_settings_start_with_the_defaults_and_are_shared(env) -> None:
    defaults = ConfigurationService.SYSTEM_DEFAULTS
    # The version belongs to the answer, not to the settings: None until they are saved.
    assert env.result("admin", f"{SETTINGS}.load") == {**defaults, "updated_at": None}
    saved = env.result("admin", f"{SETTINGS}.save", {
        **defaults, "center_name": " AnTech ", "currency": "usd", "academic_year": "2026-2027",
    })
    version = saved["updated_at"]
    assert saved == {
        **defaults, "center_name": "AnTech", "currency": "USD", "academic_year": "2026-2027",
        "updated_at": version,
    }
    assert env.result("admin", f"{SETTINGS}.load") == saved
    # Fields that are not given keep their value.
    again = env.result("admin", f"{SETTINGS}.save", {"phone": "0901"})
    assert again["updated_at"] > version
    assert env.result("admin", f"{SETTINGS}.load") == again == {
        **saved, "phone": "0901", "updated_at": again["updated_at"],
    }


def test_a_change_of_settings_is_audited_once(env) -> None:
    env.result("admin", f"{SETTINGS}.save", {"center_name": "AnTech"})
    env.result("admin", f"{SETTINGS}.save", {"center_name": "AnTech"})  # changes nothing
    entry = _audit(env, "CENTER_SETTINGS_UPDATED")
    assert (entry.actor_name, entry.module) == ("admin", "system")
    assert entry.details == '{"center_name": {"new": "AnTech", "old": ""}}'


@pytest.mark.parametrize(("values", "field"), [
    ({"email": "nobody"}, "email"),
    ({"academic_year": "2026-2028"}, "academic_year"),
    ({"academic_year": "2026"}, "academic_year"),
    ({"currency": "VNDD"}, "currency"),
    ({"timezone": "Asia/Tokyo"}, "timezone"),
    ({"heartbeat_interval": "5"}, "heartbeat_interval"),
    ({"center_name": 5}, "center_name"),
])
def test_invalid_settings_are_refused_by_field(env, values, field: str) -> None:
    error = _error(env.rpc("admin", f"{SETTINGS}.save", {"address": "Kept out", **values}))
    assert type(error) is ConfigurationValidationError
    assert list(error.args[0]) == [field]
    assert env.remote.fingerprint() == env.remote.seeded


def test_too_long_or_malformed_settings_are_invalid_arguments(env) -> None:
    for values in ({"center_name": "N" * 201}, "text", None):
        assert env.rpc("admin", f"{SETTINGS}.save", values).status_code == 422
    assert env.remote.fingerprint() == env.remote.seeded


# --- Time of signing in -------------------------------------------------------------------


def test_sign_in_and_lock_follow_the_time_of_the_center(env, at_center_time) -> None:
    """The operating system runs on UTC, seven hours behind."""
    at_center_time(2026, 12, 24, 8, 0)
    assert _sign_in(env, "target").status_code == 200
    seen = env.result("admin", "PermissionService.get_user", env.ids.target_user)
    assert seen.last_login == datetime(2026, 12, 24, 8, 0)

    for _ in range(5):
        assert _sign_in(env, "target", "wrong").status_code in {401, 423}
    seen = env.result("admin", "PermissionService.get_user", env.ids.target_user)
    assert seen.locked_until == datetime(2026, 12, 24, 8, 15) and seen.is_locked
    at_center_time(2026, 12, 24, 8, 14)
    assert _sign_in(env, "target").status_code == 423
    at_center_time(2026, 12, 24, 8, 15)
    assert _sign_in(env, "target").status_code == 200


# --- The account that accepted a registration ------------------------------------------------

ACCEPTER = {"email": "secret.accepter@example.com", "phone": "0987123987",
            "username": "secret_accepter"}
# Reads first, and a deletion after the other writes to the same row.
STAFF_METHODS = [
    *sorted(SERVICE_ENFORCED_READS), *sorted(SERVICE_ENFORCED_WRITES, reverse=True)
]


@pytest.fixture
def accepter(env) -> int:
    """An account with contact data and an employee profile accepted every registration."""
    with env.factory.begin() as db:
        role = db.scalar(select(Role.id).where(Role.name == "manager"))
        user = User(password_hash=hash_password("x"), full_name="Accepting Person", role_id=role,
                    is_active=True, force_password_change=False, login_attempts=0, **ACCEPTER)
        db.add(user)
        db.flush()
        db.add(Employee(employee_code="EMP-00900", full_name="Accepting Person", user_id=user.id,
                        employment_status="ACTIVE", email=ACCEPTER["email"],
                        phone=ACCEPTER["phone"]))
        db.execute(update(EmployeeWorkRegistration).values(
            accepted_by_user_id=user.id, accepted_at=get_clock().now() - timedelta(days=1)
        ))
        return user.id


def _accepters(value) -> list[dict]:
    """Every encoded ``accepted_by`` at any depth."""
    if isinstance(value, dict):
        found = [value["accepted_by"]] if isinstance(value.get("accepted_by"), dict) else []
        return found + [row for item in value.values() for row in _accepters(item)]
    return [row for item in value for row in _accepters(item)] if isinstance(value, list) else []


def test_no_answer_to_an_employee_carries_the_contact_of_the_accepter(env, accepter) -> None:
    ids = type(env.ids)(**{
        **vars(env.ids), "employee": env.ids.own_employee, "draft_employee": env.ids.own_employee,
        "draft_block": env.ids.own_block, "entry": env.ids.own_entry,
    })
    named = 0
    for name in STAFF_METHODS:
        args, kwargs = {**STAFF_READS, **STAFF_WRITES}[name](ids)
        response = env.rpc("staff_a", name, *args, **kwargs)
        assert [item for item in ACCEPTER.values() if item in response.text] == [], name
        for row in _accepters(response.json()):
            if "$ref" not in row:
                assert row["f"] == {"id": accepter, "full_name": "Accepting Person"}
                assert row["r"] == {}
            named += 1
    assert named, "the accepter is still named, so the scan saw the rows"


def test_only_a_user_who_manages_accounts_receives_the_accepting_account(env, accepter) -> None:
    name = "EmployeeWorkRegistrationService.list_for_employee"
    arguments = (env.ids.employee, env.ids.next_week)
    for username, full in (("manager", False), ("admin", True)):
        rows = _accepters(env.rpc(username, name, *arguments).json())
        assert rows and all(("email" in row["f"]) is full for row in rows), username
    # The screen reads the name from the decoded row.
    assert env.result("manager", name, *arguments).accepted_by.full_name == "Accepting Person"
