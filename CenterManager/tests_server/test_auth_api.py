"""HTTP acceptance tests for TECH-103c authentication endpoints."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from centermanager.database.base import Base
import centermanager.models  # noqa: F401
import centermanager_server.auth.models  # noqa: F401
from centermanager.models.role import Role
from centermanager.services.permission_service import PermissionService
from centermanager.models.user import User
from centermanager.security.password import hash_password
from centermanager_server.app import create_app
from centermanager_server.settings import Settings


@pytest.fixture
def auth_client():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for auth API tests.")

    schema = "cm_auth_api_" + uuid.uuid4().hex[:12]
    admin_engine = create_engine(configured_url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    scoped_url = make_url(configured_url).update_query_dict(
        {"options": f"-csearch_path={schema}"}
    ).render_as_string(hide_password=False)
    engine = create_engine(scoped_url)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        role = Role(name="auth_test_role", display_name="Auth Test Role")
        db.add(role)
        db.flush()
        user = User(
            username="auth_api_" + uuid.uuid4().hex[:8],
            password_hash=hash_password("Correct-Horse-123!"),
            full_name="Auth API Test",
            role_id=role.id,
            is_active=True,
            force_password_change=False,
            login_attempts=0,
        )
        second = User(
            username="auth_api_" + uuid.uuid4().hex[:8],
            password_hash=hash_password("Correct-Horse-123!"),
            full_name="Second Auth User",
            role_id=role.id,
            is_active=True,
            force_password_change=False,
            login_attempts=0,
        )
        db.add_all([user, second])
        db.flush()
        user_ids = (user.id, second.id)
        usernames = (user.username, second.username)

    settings = Settings(
        _env_file=None,
        database_url=scoped_url,
        jwt_secret="test-only-secret-with-at-least-32-characters",
        min_client_version="1.2.0",
    )
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            yield client, usernames, user_ids
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def _login(client: TestClient, username: str, password: str = "Correct-Horse-123!", version: str = "1.2.0"):
    return client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": password,
            "client_version": version,
        },
    )


def test_login_me_refresh_logout_full_flow(auth_client) -> None:
    client, usernames, _ = auth_client
    login = _login(client, usernames[0])
    assert login.status_code == 200
    first = login.json()
    assert first["user"]["username"] == usernames[0]
    assert first["expires_in"] == 900
    expiry = datetime.fromisoformat(first["refresh_expires_at"].replace("Z", "+00:00"))
    assert expiry.tzinfo is not None

    headers = {"Authorization": f"Bearer {first['access_token']}"}
    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["user"]["username"] == usernames[0]
    assert me.json()["permissions"] == []
    assert me.json()["timezone"] == client.app.state.settings.timezone

    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": first["refresh_token"]},
    )
    assert refreshed.status_code == 200
    second = refreshed.json()
    assert second["refresh_expires_at"] == first["refresh_expires_at"]
    new_me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {second['access_token']}"},
    )
    assert new_me.status_code == 200
    assert new_me.json()["user"]["id"] == first["user"]["id"]

    logout = client.post(
        "/api/v1/auth/logout",
        json={"refresh_token": second["refresh_token"]},
    )
    assert logout.status_code == 200
    rejected = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": second["refresh_token"]},
    )
    assert rejected.status_code == 401
    assert rejected.headers["www-authenticate"] == "Bearer"


def test_bad_credentials_are_generic_and_fifth_failure_locks_account(auth_client) -> None:
    client, usernames, _ = auth_client
    unknown = _login(client, "not-a-real-account", "wrong")
    wrong = _login(client, usernames[0], "wrong")
    assert unknown.status_code == wrong.status_code == 401
    assert unknown.json()["detail"] == wrong.json()["detail"]

    for attempt in range(3):
        response = _login(client, usernames[0], "wrong")
        assert response.status_code == 401, attempt
    locked = _login(client, usernames[0], "wrong")
    assert locked.status_code == 423


def test_login_rate_limit_returns_retry_after(auth_client) -> None:
    client, _, _ = auth_client
    username = "rate_limit_" + uuid.uuid4().hex[:8]
    responses = [
        _login(client, username, "wrong")
        for _ in range(6)
    ]
    limited = responses[-1]
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1


def test_old_client_version_is_rejected_before_authentication(auth_client) -> None:
    client, usernames, _ = auth_client
    response = _login(client, usernames[0], version="1.1.99")
    assert response.status_code == 426
    assert response.json()["min_client_version"] == "1.2.0"


def test_access_token_requires_bearer_and_active_unlocked_user(auth_client) -> None:
    client, usernames, _ = auth_client
    missing = client.get("/api/v1/auth/me")
    assert missing.status_code == 401
    assert missing.headers["www-authenticate"] == "Bearer"

    login = _login(client, usernames[0])
    token = login.json()["access_token"]
    invalid = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}garbage"},
    )
    assert invalid.status_code == 401
    assert invalid.headers["www-authenticate"] == "Bearer"


def test_parallel_requests_bind_distinct_current_users(auth_client) -> None:
    client, usernames, _ = auth_client
    first = _login(client, usernames[0]).json()
    second = _login(client, usernames[1]).json()

    def read_me(token: str):
        return client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {token}"},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        responses = list(
            executor.map(
                read_me,
                [first["access_token"], second["access_token"]],
            )
        )
    assert [response.json()["user"]["username"] for response in responses] == [
        usernames[0],
        usernames[1],
    ]




def test_logout_all_revokes_every_session_for_authenticated_user(auth_client) -> None:
    client, usernames, _ = auth_client
    first = _login(client, usernames[0]).json()
    second = _login(client, usernames[0]).json()
    response = client.post(
        "/api/v1/auth/logout-all",
        headers={"Authorization": f"Bearer {second['access_token']}"},
    )
    assert response.status_code == 200
    assert response.json()["revoked_sessions"] == 2
    for token in (first["refresh_token"], second["refresh_token"]):
        rejected = client.post("/api/v1/auth/refresh", json={"refresh_token": token})
        assert rejected.status_code == 401


def test_ip_rate_limit_is_independent_of_username_limit(auth_client) -> None:
    client, _, _ = auth_client
    responses = [
        _login(client, "ip_limit_" + uuid.uuid4().hex[:10], "wrong")
        for _ in range(11)
    ]
    assert all(response.status_code == 401 for response in responses[:10])
    assert responses[10].status_code == 429
    assert int(responses[10].headers["retry-after"]) >= 1


def test_access_token_is_rejected_after_user_is_deactivated(auth_client) -> None:
    client, usernames, user_ids = auth_client
    login = _login(client, usernames[0])
    assert login.status_code == 200
    token = login.json()["access_token"]
    with client.app.state.session_factory() as db:
        with db.begin():
            user = db.get(User, user_ids[0])
            assert user is not None
            user.is_active = False
    response = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 401


def test_x_client_version_header_is_enforced(auth_client) -> None:
    client, usernames, _ = auth_client
    response = client.post(
        "/api/v1/auth/login",
        headers={"X-Client-Version": "1.1.0"},
        json={
            "username": usernames[0],
            "password": "Correct-Horse-123!",
            "client_version": "1.2.0",
        },
    )
    assert response.status_code == 426

def test_authentication_logs_never_contain_passwords_or_tokens(
    auth_client, caplog: pytest.LogCaptureFixture
) -> None:
    client, usernames, _ = auth_client
    password = "Correct-Horse-123!"
    login = _login(client, usernames[0], password)
    assert login.status_code == 200
    refresh_token = login.json()["refresh_token"]
    access_token = login.json()["access_token"]
    client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
    client.post("/api/v1/auth/logout", json={"refresh_token": refresh_token})

    assert password not in caplog.text
    assert refresh_token not in caplog.text
    assert access_token not in caplog.text



def test_slow_user_lookup_does_not_block_concurrent_health_request(
    auth_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, usernames, _ = auth_client
    login = _login(client, usernames[0])
    assert login.status_code == 200
    token = login.json()["access_token"]

    permission_service = client.app.state.permission_service
    original_get_user = permission_service.get_user

    def slow_get_user(user_id: int):
        time.sleep(0.3)
        return original_get_user(user_id)

    monkeypatch.setattr(permission_service, "get_user", slow_get_user)

    async def exercise_concurrent_requests() -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as async_client:
            me_task = asyncio.create_task(
                async_client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {token}"},
                )
            )
            # Give /me time to enter the deliberately slow user lookup.
            await asyncio.sleep(0.05)
            health_response = await async_client.get("/api/v1/health")

            assert health_response.status_code == 200
            assert not me_task.done(), (
                "/health should complete while the slow authenticated lookup "
                "is still running"
            )

            me_response = await me_task
            assert me_response.status_code == 200
            assert me_response.json()["user"]["username"] == usernames[0]

    asyncio.run(exercise_concurrent_requests())

def test_permission_service_emits_only_decided_security_events(auth_client) -> None:
    client, _, user_ids = auth_client
    events = []
    service = PermissionService(
        client.app.state.session_factory,
        on_security_event=lambda _session, ids, reason: events.append((tuple(ids), reason)),
    )

    with client.app.state.session_factory() as db:
        with db.begin():
            role = Role(
                name="auth_revocation_role_" + uuid.uuid4().hex[:8],
                display_name="Auth Revocation Role",
            )
            db.add(role)
            db.flush()
            new_role_name = role.name
            new_role_id = role.id

    service.change_password(
        user_ids[0], "Correct-Horse-123!", "Changed-Correct-123!"
    )
    service.reset_user_password(user_ids[1], "Reset-Correct-123!")
    service.set_user_active(user_ids[1], False)
    service.update_user_role(user_ids[0], new_role_name)
    service.update_user(user_ids[0], role_name="auth_test_role")

    assert events == [
        ((user_ids[0],), "password_changed"),
        ((user_ids[1],), "password_reset"),
        ((user_ids[1],), "user_deactivated"),
        ((user_ids[0],), "role_changed"),
        ((user_ids[0],), "role_changed"),
    ]

    # Permission-set changes are deliberately not a session-revocation event.
    events.clear()
    service.update_role(new_role_id, "Updated Role", None, set())
    assert events == []

def test_self_password_change_revokes_access_and_refresh_sessions(auth_client) -> None:
    client, usernames, _ = auth_client
    login = _login(client, usernames[0])
    assert login.status_code == 200
    data = login.json()
    headers = {"Authorization": f"Bearer {data['access_token']}"}

    wrong = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={"current_password": "wrong-password", "new_password": "New-Correct-123!"},
    )
    assert wrong.status_code == 400
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200
    assert client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    ).status_code == 200

    changed = client.post(
        "/api/v1/auth/change-password",
        headers=headers,
        json={
            "current_password": "Correct-Horse-123!",
            "new_password": "New-Correct-123!",
        },
    )
    assert changed.status_code == 204
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 401
    assert client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    ).status_code == 401
    assert _login(client, usernames[0], "New-Correct-123!").status_code == 200


def test_security_event_callback_failure_rolls_back_user_deactivation(auth_client) -> None:
    client, _, user_ids = auth_client

    def fail_callback(_session, _user_ids, _reason):
        raise RuntimeError("revocation storage unavailable")

    service = PermissionService(
        client.app.state.session_factory,
        on_security_event=fail_callback,
    )
    with pytest.raises(RuntimeError, match="revocation storage unavailable"):
        service.set_user_active(user_ids[1], False)

    with client.app.state.session_factory() as db:
        user = db.get(User, user_ids[1])
        assert user is not None and user.is_active


def test_update_user_without_role_change_does_not_emit_security_event(auth_client) -> None:
    client, _, user_ids = auth_client
    events = []
    service = PermissionService(
        client.app.state.session_factory,
        on_security_event=lambda _session, ids, reason: events.append((tuple(ids), reason)),
    )
    service.update_user(user_ids[1], full_name="Renamed Auth User")
    assert events == []

@pytest.mark.parametrize("operation", ["password_reset", "deactivate", "role_change"])
def test_admin_security_operations_revoke_old_access_and_refresh(
    auth_client, operation: str
) -> None:
    client, usernames, user_ids = auth_client
    login = _login(client, usernames[1])
    assert login.status_code == 200
    data = login.json()
    permission_service = client.app.state.permission_service

    if operation == "password_reset":
        permission_service.reset_user_password(user_ids[1], "Admin-Reset-123!")
    elif operation == "deactivate":
        permission_service.set_user_active(user_ids[1], False)
    else:
        with client.app.state.session_factory() as db:
            with db.begin():
                role = Role(
                    name="auth_role_change_" + uuid.uuid4().hex[:8],
                    display_name="Role Change",
                )
                db.add(role)
                db.flush()
                role_name = role.name
        permission_service.update_user_role(user_ids[1], role_name)

    assert client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    ).status_code == 401
    assert client.post(
        "/api/v1/auth/refresh", json={"refresh_token": data["refresh_token"]}
    ).status_code == 401

