"""PostgreSQL-backed acceptance tests for TECH-105b RPC endpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from datetime import timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from sqlalchemy import inspect as sa_inspect

from centermanager.database.base import Base
import centermanager.models  # noqa: F401
from centermanager.models.permission import Permission
from centermanager.models.parent import Parent
from centermanager.models.role import Role
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.security.password import hash_password
from centermanager.dto.student_summary_dto import StudentSummaryDTO
from centermanager.services.exceptions import StudentNotFoundError
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager_server.rpc.registry import RPC_METHODS, Requires, ServiceEnforced
from centermanager.wire import decode, decode_exception, encode as wire_encode
from centermanager_server.app import create_app
from centermanager_server.settings import Settings
from centermanager.client.auth import AuthClient, MemoryTokenStore, SessionExpired
from centermanager.client.proxy import RemoteServiceProxy
from centermanager.client.transport import HTTPTransport


@pytest.fixture
def rpc_client():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for RPC API tests.")

    schema = "cm_rpc_api_" + uuid.uuid4().hex[:12]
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
        allowed_role = Role(name="rpc_allowed", display_name="RPC Allowed")
        denied_role = Role(name="rpc_denied", display_name="RPC Denied")
        student_view = Permission(
            name="student.view", description="Read student data", category="student"
        )
        allowed_role.permissions.append(student_view)
        db.add_all([allowed_role, denied_role])
        db.flush()

        allowed_user = User(
            username="rpc_allowed_" + uuid.uuid4().hex[:8],
            password_hash=hash_password("Correct-Horse-123!"),
            full_name="RPC Allowed User",
            role_id=allowed_role.id,
            is_active=True,
            force_password_change=False,
            login_attempts=0,
        )
        denied_user = User(
            username="rpc_denied_" + uuid.uuid4().hex[:8],
            password_hash=hash_password("Correct-Horse-123!"),
            full_name="RPC Denied User",
            role_id=denied_role.id,
            is_active=True,
            force_password_change=False,
            login_attempts=0,
        )
        student = Student(
            student_code="HS-RPC-" + uuid.uuid4().hex[:6].upper(),
            full_name="RPC Student Sensitive Result",
            status="ACTIVE",
        )
        db.add_all([allowed_user, denied_user, student])
        db.flush()
        parent = Parent(
            student_id=student.id,
            name="RPC Parent",
            relation_type="Mother",
            phone="0900000000",
            is_primary_contact=True,
        )
        db.add(parent)
        db.flush()
        allowed_username = allowed_user.username
        denied_username = denied_user.username
        student_id = student.id

    settings = Settings(
        _env_file=None,
        database_url=scoped_url,
        jwt_secret="test-only-secret-with-at-least-32-characters",
        min_client_version="1.2.0",
    )
    app = create_app(settings)
    try:
        with TestClient(app) as client:
            yield client, allowed_username, denied_username, student_id
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def _login(client: TestClient, username: str) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={
            "username": username,
            "password": "Correct-Horse-123!",
            "client_version": "1.2.0",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def _rpc(client: TestClient, token: str, service: str, method: str, *args, **kwargs):
    return client.post(
        "/api/v1/rpc",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "service": service,
            "method": method,
            "args": wire_encode(args),
            "kwargs": wire_encode(kwargs),
            "request_id": "rpc-test-001",
        },
    )


def test_rpc_requires_token_and_rejects_methods_outside_allowlist(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client
    unauthenticated = client.post(
        "/api/v1/rpc",
        json={"service": "StudentService", "method": "get_student", "args": [student_id]},
    )
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["www-authenticate"] == "Bearer"

    token = _login(client, allowed_username)
    denied = _rpc(client, token, "StudentService", "set_profile_image", student_id, None)
    assert denied.status_code == 403
    assert denied.json()["error"] == {"type": "RPC_NOT_ALLOWED"}


def test_rpc_service_checks_student_capability(rpc_client) -> None:
    client, _, denied_username, student_id = rpc_client
    token = _login(client, denied_username)
    response = _rpc(client, token, "StudentService", "get_student", student_id)
    assert response.status_code == 403
    error = decode_exception(response.json()["error"])
    assert type(error).__name__ == "PermissionDeniedError"


def test_rpc_returns_detached_orm_graph_with_loaded_relationships(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client
    token = _login(client, allowed_username)
    response = _rpc(client, token, "StudentService", "get_student_with_relations", student_id)
    assert response.status_code == 200, response.text
    assert response.json()["request_id"] == "rpc-test-001"

    student = decode(response.json()["result"])
    assert student.id == student_id
    assert sa_inspect(student).detached
    assert [parent.name for parent in student.parents] == ["RPC Parent"]
    assert all(sa_inspect(parent).detached for parent in student.parents)


def test_rpc_domain_exception_is_encoded_and_maps_to_not_found(rpc_client) -> None:
    client, allowed_username, _, _ = rpc_client
    token = _login(client, allowed_username)
    response = _rpc(client, token, "StudentService", "get_student", 99999999)
    assert response.status_code == 404
    error = decode_exception(response.json()["error"])
    assert isinstance(error, StudentNotFoundError)


def _by_capability(methods: list[str]) -> list[str]:
    """Without the methods listed for everyone because their service decides."""
    def policy(name: str):
        service, method = name.split(".")
        return RPC_METHODS[service][method]

    return [name for name in methods if not isinstance(policy(name), ServiceEnforced)]


def test_rpc_manifest_requires_token_and_lists_only_read_methods(rpc_client) -> None:
    client, allowed_username, _, _ = rpc_client
    assert client.get("/api/v1/rpc/manifest").status_code == 401
    token = _login(client, allowed_username)
    response = client.get(
        "/api/v1/rpc/manifest",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    methods = response.json()["methods"]
    assert "StudentService.get_student" in methods
    assert "ParentService.get_parents_for_student" in methods
    assert "StudentSummaryService.get_summary" in methods
    assert not any("delete" in method for method in _by_capability(methods))


def test_rpc_rejects_oversized_and_deep_json_bodies(rpc_client) -> None:
    client, allowed_username, _, _ = rpc_client
    token = _login(client, allowed_username)
    headers = {"Authorization": f"Bearer {token}"}
    too_large = client.post(
        "/api/v1/rpc",
        headers=headers,
        content=b'{"service":"StudentService","method":"search_students","args":["'
        + (b"x" * (1024 * 1024))
        + b'"]}',
    )
    assert too_large.status_code == 413

    nested = 0
    for _ in range(65):
        nested = [nested]
    deep = client.post(
        "/api/v1/rpc",
        headers=headers,
        content=json.dumps({
            "service": "StudentService",
            "method": "search_students",
            "args": [nested],
            "kwargs": {},
        }),
    )
    assert deep.status_code == 422


def test_rpc_decode_error_is_redacted_422(rpc_client) -> None:
    client, allowed_username, _, _ = rpc_client
    token = _login(client, allowed_username)
    response = client.post(
        "/api/v1/rpc",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "service": "StudentService",
            "method": "search_students",
            "args": {
                "$tuple": [
                    {"$dc": "centermanager.services.not_loaded.FilterDTO", "f": {}}
                ]
            },
            "kwargs": {},
            "request_id": "bad-wire",
        },
    )
    assert response.status_code == 422
    assert "not_loaded" not in response.text


def test_rpc_logs_never_include_arguments_or_results(rpc_client, caplog) -> None:
    client, allowed_username, _, student_id = rpc_client
    caplog.set_level(logging.INFO, logger="centermanager_server.app")
    token = _login(client, allowed_username)
    response = _rpc(client, token, "StudentService", "get_student", student_id)
    assert response.status_code == 200
    assert "StudentService.get_student" in caplog.text
    assert "rpc-test-001" in caplog.text
    assert "duration_ms=" in caplog.text
    assert "RPC Student Sensitive Result" not in caplog.text


def test_slow_rpc_does_not_block_health(rpc_client, monkeypatch) -> None:
    client, allowed_username, _, student_id = rpc_client
    token = _login(client, allowed_username)
    service = client.app.state.rpc_registry._services["StudentService"]
    original = service.get_student

    def slow_get_student(value: int):
        time.sleep(0.3)
        return original(value)

    monkeypatch.setattr(service, "get_student", slow_get_student)

    async def exercise() -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as async_client:
            rpc_task = asyncio.create_task(
                async_client.post(
                    "/api/v1/rpc",
                    headers={"Authorization": f"Bearer {token}"},
                    json={
                        "service": "StudentService",
                        "method": "get_student",
                        "args": [student_id],
                        "kwargs": {},
                        "request_id": "slow-rpc",
                    },
                )
            )
            await asyncio.sleep(0.05)
            health = await async_client.get("/api/v1/health")
            assert health.status_code == 200
            assert not rpc_task.done()
            response = await rpc_task
            assert response.status_code == 200

    asyncio.run(exercise())

def test_rpc_parent_and_summary_methods_return_typed_results(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client
    token = _login(client, allowed_username)

    parents_response = _rpc(
        client, token, "ParentService", "get_parents_for_student", student_id
    )
    assert parents_response.status_code == 200
    parents = decode(parents_response.json()["result"])
    assert [parent.name for parent in parents] == ["RPC Parent"]
    assert all(sa_inspect(parent).detached for parent in parents)

    summary_response = _rpc(
        client, token, "StudentSummaryService", "get_summary", student_id
    )
    assert summary_response.status_code == 200
    summary = decode(summary_response.json()["result"])
    assert isinstance(summary, StudentSummaryDTO)
    assert summary.student_name == "RPC Student Sensitive Result"
    assert summary.parent_count == 1


def test_rpc_registry_declares_a_valid_policy_for_every_service_method(rpc_client) -> None:
    registry = rpc_client[0].app.state.rpc_registry
    assert set(RPC_METHODS) == set(registry._services)
    for service_name, policies in RPC_METHODS.items():
        service = registry._services[service_name]
        for method_name, policy in policies.items():
            assert callable(getattr(service, method_name))
            assert isinstance(policy, (Requires, ServiceEnforced))
            if isinstance(policy, Requires):
                assert isinstance(policy.capability, Capability)
            else:
                assert policy.note.strip()


@pytest.mark.parametrize(
    ("service_name", "method_name"),
    [
        (service_name, method_name)
        for service_name, policies in RPC_METHODS.items()
        for method_name, policy in policies.items()
        if isinstance(policy, Requires)
    ],
)
def test_rpc_denies_each_method_without_required_capability(
    rpc_client, service_name: str, method_name: str
) -> None:
    client, _, denied_username, student_id = rpc_client
    token = _login(client, denied_username)
    if method_name in {"list_students", "list_active_non_archived_students"}:
        args = ()
    elif method_name in {"set_user_active", "update_user_role", "update_role"}:
        args = (99999999, False if method_name == "set_user_active" else "rpc_denied")
    elif method_name == "update_user":
        args = (99999999,)
    else:
        args = (99999999,)
    response = _rpc(client, token, service_name, method_name, *args)
    assert response.status_code == 403
    error = decode_exception(response.json()["error"])
    assert type(error).__name__ == "PermissionDeniedError"


def test_rpc_manifest_filters_methods_without_required_capability(rpc_client) -> None:
    client, _, denied_username, _ = rpc_client
    token = _login(client, denied_username)
    response = client.get(
        "/api/v1/rpc/manifest",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    # ServiceEnforced methods are listed for everyone: their services decide per call.
    assert _by_capability(response.json()["methods"]) == []
    assert "HomeDashboardService.get_workspace_summaries" in response.json()["methods"]


def test_remote_client_auth_proxy_round_trip_and_domain_exception(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client

    class MemoryTokenStore:
        def __init__(self):
            self.value = None
        def save(self, token, expiry):
            self.value = (token, expiry)
        def load(self):
            return self.value
        def clear(self):
            self.value = None

    transport = HTTPTransport("http://localhost", "1.2.0", client=client)
    auth = AuthClient(transport, MemoryTokenStore())
    auth.login(allowed_username, "Correct-Horse-123!", "1.2.0")
    proxy = RemoteServiceProxy("StudentService", auth)
    try:
        student = proxy.get_student_with_relations(student_id)
        assert student.id == student_id
        assert sa_inspect(student).detached
        assert [parent.name for parent in student.parents] == ["RPC Parent"]
        assert all(sa_inspect(parent).detached for parent in student.parents)
        with pytest.raises(StudentNotFoundError):
            proxy.get_student(99999999)
    finally:
        auth.logout()

def test_role_permission_change_blocks_next_request_without_revoking_session(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client
    login = client.post(
        "/api/v1/auth/login",
        json={
            "username": allowed_username,
            "password": "Correct-Horse-123!",
            "client_version": "1.2.0",
        },
    )
    assert login.status_code == 200
    data = login.json()
    with client.app.state.session_factory() as db:
        user = db.query(User).filter(User.username == allowed_username).one()
        role_id = user.role_id

    client.app.state.permission_service.update_role(
        role_id, "RPC Allowed Updated", None, set()
    )
    denied = _rpc(
        client, data["access_token"], "StudentService", "get_student", student_id
    )
    assert denied.status_code == 403

    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": data["refresh_token"]},
    )
    assert refreshed.status_code == 200




def test_admin_deactivation_expires_real_auth_client_and_clears_the_session(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client

    store = MemoryTokenStore()
    auth = AuthClient(HTTPTransport("http://localhost", "1.2.0", client=client), store)
    auth.login(allowed_username, "Correct-Horse-123!", "1.2.0")
    proxy = RemoteServiceProxy("StudentService", auth)
    assert store.load() is not None

    with client.app.state.session_factory() as db:
        user = db.query(User).filter(User.username == allowed_username).one()
        user_id = user.id
    client.app.state.permission_service.set_user_active(user_id, False)

    with pytest.raises(SessionExpired):
        proxy.get_student(student_id)

    assert auth.access_token is None
    assert auth.session_expired.is_set()
    assert store.load() is None


def test_temporary_lockout_preserves_existing_rpc_and_refresh_sessions(rpc_client) -> None:
    client, allowed_username, _, student_id = rpc_client
    login = client.post(
        "/api/v1/auth/login",
        json={
            "username": allowed_username,
            "password": "Correct-Horse-123!",
            "client_version": "1.2.0",
        },
    )
    assert login.status_code == 200
    data = login.json()

    with client.app.state.session_factory() as db:
        with db.begin():
            user = db.query(User).filter(User.username == allowed_username).one()
            user.locked_until = get_clock().now() + timedelta(minutes=15)

    rpc_response = _rpc(
        client, data["access_token"], "StudentService", "get_student", student_id
    )
    assert rpc_response.status_code == 200

    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": data["refresh_token"]},
    )
    assert refreshed.status_code == 200

    password_login = client.post(
        "/api/v1/auth/login",
        json={
            "username": allowed_username,
            "password": "Correct-Horse-123!",
            "client_version": "1.2.0",
        },
    )
    assert password_login.status_code == 423


# --- Several reads in one request (D-030) -------------------------------------


def _batch(client: TestClient, token: str | None, calls: object):
    return client.post(
        "/api/v1/rpc/batch", json={"calls": calls},
        headers={} if token is None else {"Authorization": f"Bearer {token}"},
    )


def _call(service: str, method: str, *args, **kwargs) -> dict:
    return {
        "service": service, "method": method,
        "args": wire_encode(tuple(args)), "kwargs": wire_encode(kwargs),
    }


def test_a_batch_answers_each_call_as_a_single_request_does(rpc_client, caplog) -> None:
    client, allowed, denied, student_id, *_ = rpc_client
    token = _login(client, allowed)
    calls = [
        _call("StudentService", "get_student", student_id),
        _call("StudentService", "get_student", 999_999),  # not found
        _call("AdminManagementService", "get_all_users"),  # not permitted
        _call("StudentService", "no_such_method"),
        {**_call("StudentService", "get_student"), "args": {"$t": "nonsense"}},
        _call("ParentService", "get_parents_for_student", student_id),
    ]
    with caplog.at_level(logging.INFO, logger="centermanager_server.app"):
        caplog.clear()
        response = _batch(client, token, calls)
        lines = [item.getMessage() for item in caplog.records if "RPC call " in item.getMessage()]
    assert response.status_code == 200
    answers = response.json()["answers"]
    single = [
        client.post("/api/v1/rpc", json=call, headers={"Authorization": f"Bearer {token}"})
        for call in calls
    ]
    assert [item["status"] for item in answers] == [item.status_code for item in single]
    assert [item["status"] for item in answers] == [200, 404, 403, 403, 422, 200]
    for answer, alone in zip(answers, single):
        for part in ("result", "error", "events"):
            assert answer.get(part) == alone.json().get(part)
    assert decode(answers[0]["result"]).id == student_id
    assert isinstance(decode_exception(answers[1]["error"]), StudentNotFoundError)
    # One line for each call, each with its own id and outcome.
    assert len(lines) == len(calls) == len({item["request_id"] for item in answers})
    assert "RPC Student Sensitive Result" not in "\n".join(lines)

    nothing = _batch(client, _login(client, denied), calls[:1]).json()["answers"]
    assert [item["status"] for item in nothing] == [403] and "result" not in nothing[0]


def test_a_write_refuses_the_whole_batch(rpc_client, monkeypatch) -> None:
    client, allowed, _denied, student_id, *_ = rpc_client
    called = []
    monkeypatch.setattr(
        "centermanager.services.student_service.StudentService.get_student",
        lambda *_args, **_kwargs: called.append(1),
    )
    response = _batch(client, _login(client, allowed), [
        _call("StudentService", "get_student", student_id),
        _call("StudentService", "create_student", full_name="Never stored"),
    ])
    assert response.status_code == 422
    assert response.json()["error"] == {"type": "WRITE_IN_BATCH"}
    assert "answers" not in response.json() and called == []


@pytest.mark.parametrize("calls", (
    [], "calls", None, [{"service": "StudentService"}],
    [_call("StudentService", "get_student", 1)] * 13,
), ids=("none", "text", "null", "incomplete", "too many"))
def test_a_malformed_batch_is_refused(rpc_client, calls) -> None:
    client, allowed, *_ = rpc_client
    response = _batch(client, _login(client, allowed), calls)
    assert response.status_code == 422
    assert response.json()["error"] == {"type": "INVALID_RPC_REQUEST"}


def test_a_batch_has_the_limits_of_one_request(rpc_client) -> None:
    client, allowed, *_ = rpc_client
    token = _login(client, allowed)
    large = _batch(client, token, [_call("StudentService", "get_student", "x" * 1024 * 1024)])
    assert large.status_code == 413
    nested: object = 1
    for _ in range(70):
        nested = [nested]
    deep = {**_call("StudentService", "get_student", 1), "args": nested}
    assert _batch(client, token, [deep]).status_code == 422


def test_a_batch_needs_a_living_session(rpc_client) -> None:
    client, allowed, *_ = rpc_client
    calls = [_call("StudentService", "get_student", 1)]
    assert _batch(client, None, calls).status_code == 401
    token = _login(client, allowed)
    assert _batch(client, token, calls).status_code == 200
    with client.app.state.session_factory() as db:
        user_id = db.query(User).filter(User.username == allowed).one().id
    client.app.state.permission_service.set_user_active(user_id, False)
    assert _batch(client, token, calls).status_code == 401


def test_the_manifest_tells_how_many_calls_go_together(rpc_client) -> None:
    client, allowed, *_ = rpc_client
    token = _login(client, allowed)
    limit = client.get(
        "/api/v1/rpc/manifest", headers={"Authorization": f"Bearer {token}"}
    ).json()["batch_limit"]
    assert limit == 12
    answer = _batch(client, token, [_call("StudentService", "get_student", 1)] * limit)
    assert answer.status_code == 200 and len(answer.json()["answers"]) == limit
