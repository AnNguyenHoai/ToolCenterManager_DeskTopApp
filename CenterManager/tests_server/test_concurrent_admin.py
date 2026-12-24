"""TECH-107b: administrators and signed-in users acting at the same moment."""

from __future__ import annotations

import threading
from collections import Counter

import pytest
from sqlalchemy import func, select

from centermanager.core.current_user import CurrentUserContext
from centermanager.models.audit_log import AuditLog
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.user_repository import UserRepository
from centermanager.security.password import hash_password
from centermanager.services.permission_service import UserLifecycleError
from centermanager_server.auth.models import AuthSession
from centermanager_server.auth.tokens import InvalidToken
from test_concurrent_codes import (  # noqa: F401 (fixtures)
    ROUNDS,
    WAIT_SECONDS,
    WORKERS,
    _at_the_same_time,
    env,
    seeded_env,
)
from test_concurrent_staff import _wait_until_blocked


def _together(*calls) -> list:
    """Results, or exceptions, of calls that start together."""
    start = threading.Barrier(len(calls), timeout=WAIT_SECONDS)
    results: list = [None] * len(calls)

    def run(index: int) -> None:
        start.wait()
        try:
            results[index] = calls[index]()
        except Exception as exc:
            results[index] = exc

    threads = [threading.Thread(target=run, args=(index,)) for index in range(len(calls))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=WAIT_SECONDS)
    assert not any(thread.is_alive() for thread in threads)
    return results


def _role_id(env, name: str) -> int:
    with env.factory() as db:
        return db.scalars(select(Role.id).where(Role.name == name)).one()


def _add_user(env, username: str, role: str) -> int:
    with env.factory.begin() as db:
        user = User(username=username, password_hash=hash_password("x"), full_name=username,
                    role_id=_role_id(env, role), is_active=True, force_password_change=False,
                    login_attempts=0)
        db.add(user)
        db.flush()
        return user.id


def _active_admins(env) -> int:
    with env.factory() as db:
        return db.scalar(select(func.count()).select_from(User).where(
            User.role_id == _role_id(env, "admin"), User.is_active.is_(True)
        ))


@pytest.mark.parametrize("action", ["demote", "edit", "deactivate", "delete"])
def test_two_administrators_removing_each_other_leave_one(env, monkeypatch, action: str) -> None:
    service = env.client.app.state.permission_service
    counted = threading.Barrier(2)
    count = UserRepository.count_active_by_role_id

    def count_then_wait(self, role_id: int) -> int:
        result = count(self, role_id)
        # Without the lock both arrive here and both have counted two.
        try:
            counted.wait(timeout=0.5)
        except threading.BrokenBarrierError:
            pass
        return result

    first = env.ids.target_user
    with env.factory.begin() as db:
        db.query(User).filter(User.username == "admin").one().is_active = False
        db.get(User, first).role_id = _role_id(env, "admin")
    second = _add_user(env, "second_admin", "admin")
    assert _active_admins(env) == 2
    monkeypatch.setattr(UserRepository, "count_active_by_role_id", count_then_wait)

    def remove(actor_id: int, target_id: int):
        def call() -> None:
            with CurrentUserContext(service.get_user(actor_id)):
                if action == "demote":
                    service.update_user_role(target_id, "teacher")
                elif action == "edit":
                    service.update_user(target_id, role_name="teacher")
                elif action == "deactivate":
                    service.set_user_active(target_id, False)
                else:
                    service.delete_user(target_id)
        return call

    results = _together(remove(first, second), remove(second, first))

    assert sorted(type(item) for item in results if item is not None) == [UserLifecycleError]
    assert _active_admins(env) == 1


def test_one_username_added_at_the_same_time_is_saved_once(env) -> None:
    responses = _at_the_same_time(lambda worker, round_: env.rpc(
        "admin", "PermissionService.create_user_with_temp_password",
        f"same-{round_}", "Same", "teacher",
    ))
    assert Counter(response.status_code for response in responses) == {
        200: ROUNDS, 422: (WORKERS - 1) * ROUNDS,
    }


def test_a_role_is_not_deleted_while_a_user_receives_it(env) -> None:
    service = env.client.app.state.permission_service
    for round_ in range(ROUNDS):
        role = service.create_role(f"round_{round_}", "Round", None, set())
        user = _add_user(env, f"round-{round_}", "teacher")
        results = _together(
            lambda: service.delete_role(role.id),
            lambda: service.update_user_role(user, role.name),
        )
        assert sum(isinstance(item, ValueError) for item in results) == 1, results
        with env.factory() as db:
            assert db.get(User, user).role_id is not None


@pytest.mark.parametrize("change", ["deactivate", "reset", "delete"])
def test_no_session_survives_a_refresh_or_sign_in_at_the_same_moment(env, change: str) -> None:
    state = env.client.app.state
    users, sessions = state.permission_service, state.session_service
    for round_ in range(ROUNDS):
        user = _add_user(env, f"round-{round_}", "teacher")
        password_hash = users.get_user(user).password_hash
        _, refresh = sessions.start(user)
        apply = {
            "deactivate": lambda: users.set_user_active(user, False),
            "reset": lambda: users.reset_user_password(user),
            "delete": lambda: users.delete_user(user),
        }[change]
        results = _together(
            apply,
            lambda: sessions.rotate(refresh),
            lambda: sessions.start(user, password_hash=password_hash),
        )
        assert not isinstance(results[0], Exception), results
        for item in results[1:]:
            assert isinstance(item, (tuple, InvalidToken)), item
        with env.factory() as db:
            assert db.scalars(select(AuthSession.id).where(
                AuthSession.user_id == user, AuthSession.revoked_at.is_(None)
            )).all() == []


def test_settings_saved_at_the_same_time_lose_nothing(env) -> None:
    fields = ("center_name", "address", "phone", "academic_year")
    values = ("AnTech", "1 Street", "0901", "2026-2027")
    responses = _together(*(
        lambda field=field, value=value: env.rpc(
            "admin", "CenterSettingsService.save", {field: value}
        )
        for field, value in zip(fields, values)
    ))
    assert [response.status_code for response in responses] == [200] * 4
    saved = env.result("admin", "CenterSettingsService.load")
    assert tuple(saved[field] for field in fields) == values
    with env.factory() as db:
        assert db.scalar(select(func.count()).where(
            AuditLog.action == "CENTER_SETTINGS_UPDATED"
        )) == 4


def _while_held(env, hold, call):
    """The outcome of a call that must wait until ``hold``'s transaction commits."""
    outcome = []

    def run() -> None:
        try:
            outcome.append(call())
        except Exception as exc:
            outcome.append(exc)

    thread = threading.Thread(target=run)
    with env.factory() as other:
        hold(other)
        other.flush()
        thread.start()
        try:
            _wait_until_blocked(env, thread)
            assert outcome == []
            other.commit()
        finally:
            other.rollback()
            thread.join(WAIT_SECONDS)
    return outcome[0]


@pytest.mark.parametrize("renew", [False, True])
def test_a_session_waits_for_the_account_change_in_progress(env, renew: bool) -> None:
    sessions = env.client.app.state.session_service
    user = env.ids.target_user
    _, refresh = sessions.start(user)

    def deactivate(db) -> None:
        UserRepository(db).get_for_change(user).is_active = False

    outcome = _while_held(
        env, deactivate,
        (lambda: sessions.rotate(refresh)) if renew else (lambda: sessions.start(user)),
    )
    assert isinstance(outcome, InvalidToken)


@pytest.mark.parametrize(("name", "arguments", "lock"), [
    ("CenterSettingsService.save", ({"phone": "0901"},), AllocationLock.CENTER_SETTINGS),
    ("PermissionService.create_role", ("late", "Late", None, []), AllocationLock.ACCOUNTS),
])
def test_an_administration_write_waits_for_the_one_in_progress(
    env, name: str, arguments, lock
) -> None:
    env.token("admin")
    response = _while_held(
        env, lambda db: lock_allocation(db, lock), lambda: env.rpc("admin", name, *arguments)
    )
    assert response.status_code == 200, response.text
