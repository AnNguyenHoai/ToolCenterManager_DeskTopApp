"""TECH-106c: the signed-in desktop session on top of the remote client."""

from __future__ import annotations

import logging
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect as sa_inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm.exc import DetachedInstanceError

import centermanager.models  # noqa: F401
from centermanager.client import (
    AuthClient,
    HTTPTransport,
    RemoteBackend,
    RemoteHTTPError,
    ServerUnavailable,
    SessionExpired,
    WriteOutcomeUnknown,
)
from centermanager.core.capabilities import LEGACY_CAPABILITY_ALIASES, Capability
from centermanager.core.based_on import based_on
from centermanager.core.current_user import get_current_user, set_current_user
from centermanager.database.base import Base
from centermanager.database.seed import seed_roles_and_permissions
from centermanager.events.dispatcher import EventDispatcher
from centermanager.events.student_events import StudentUpdated
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.income import Income
from centermanager.models.role import Role
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.security.password import hash_password
from centermanager.services.authorization_service import AuthorizationService
from centermanager.services.permission_service import (
    AuthenticationError,
    PermissionDeniedError,
    PermissionService,
)
from centermanager.wire import WireEncodeError, encode
from centermanager_server.app import create_app
from centermanager_server.auth import session_service
from centermanager_server.db import create_session_factory
from centermanager_server.rpc.registry import RPC_METHODS
from centermanager_server.settings import Settings

ROLES = ("admin", "manager", "teacher", "reception", "finance")
PASSWORD = "Correct-Horse-123!"
NEW_PASSWORD = "Another-Horse-456!"
LOGIN, ME, MANIFEST, RPC = (
    "/api/v1/auth/login", "/api/v1/auth/me", "/api/v1/rpc/manifest", "/api/v1/rpc",
)
REFRESH = "/api/v1/auth/refresh"
CHANGE_PASSWORD = "/api/v1/auth/change-password"


class MemoryTokenStore:
    def __init__(self) -> None:
        self.value = None

    def save(self, token, expiry) -> None:
        self.value = (token, expiry)

    def load(self):
        return self.value

    def clear(self) -> None:
        self.value = None


class RecordingTransport(HTTPTransport):
    """Record every request and optionally lose the answer of some of them."""

    def __init__(self, client: httpx.Client, url: str = "http://localhost") -> None:
        super().__init__(url, "1.2.0", client=client)
        self.paths: list[str] = []
        self.lose_answer_of: dict[str, Exception] = {}

    def request(self, method, path, **kwargs):
        self.paths.append(path)
        response = super().request(method, path, **kwargs)
        if path in self.lose_answer_of:
            raise self.lose_answer_of[path]
        return response


@pytest.fixture(autouse=True)
def _no_current_user():
    set_current_user(None)
    yield
    set_current_user(None)


# --- Real server ------------------------------------------------------------


class _Server:
    def __init__(self, client: TestClient, factory) -> None:
        self.client = client
        self.factory = factory
        self.local = PermissionService(factory)

    def backend(self, **kwargs) -> RemoteBackend:
        # Attempts of earlier tests must not count against this one.
        limiter = self.client.app.state.login_rate_limiter
        limiter._by_ip.clear()
        limiter._by_username.clear()
        transport = RecordingTransport(self.client)
        return RemoteBackend(AuthClient(transport, MemoryTokenStore()), "1.2.0", **kwargs)

    def add_user(self, role: str = "teacher", **fields) -> User:
        with self.factory.begin() as db:
            user = User(**{
                "username": "u_" + uuid.uuid4().hex[:10],
                "password_hash": hash_password(PASSWORD),
                "full_name": "Test User",
                "role_id": db.scalars(select(Role.id).where(Role.name == role)).one(),
                "is_active": True, "force_password_change": False, "login_attempts": 0,
                **fields,
            })
            db.add(user)
            db.flush()
            db.expunge(user)
        return user


@pytest.fixture(scope="module")
def server():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for remote backend tests.")
    schema = "cm_remote_backend_" + uuid.uuid4().hex[:12]
    admin_engine = create_engine(configured_url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    url = make_url(configured_url).update_query_dict(
        {"options": f"-csearch_path={schema}"}
    ).render_as_string(hide_password=False)
    engine = create_engine(url)
    try:
        Base.metadata.create_all(engine)
        factory = create_session_factory(engine)
        with factory() as db:
            seed_roles_and_permissions(db)
        app = create_app(Settings(
            _env_file=None, database_url=url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            yield _Server(client, factory)
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def test_all_proxies_share_one_manifest_request(server) -> None:
    backend = server.backend()
    backend.login(server.add_user("admin").username, PASSWORD)
    proxies = {name: backend.service(name) for name in RPC_METHODS}
    for service, methods in RPC_METHODS.items():
        for method in methods:
            assert callable(getattr(proxies[service], method))
    assert backend.auth.transport.paths == [LOGIN, ME, MANIFEST]


@pytest.mark.parametrize(("silence", "goes_on"), [(45, True), (75, False)])
def test_a_renewal_whose_answer_was_lost_does_not_end_the_session(
    server, monkeypatch, silence, goes_on
) -> None:
    """BUG-018: the server renewed, the client still holds the old token."""
    backend = server.backend()
    backend.login(server.add_user("teacher").username, PASSWORD)
    students = backend.service("StudentService")
    before = students.list_students()
    transport = backend.auth.transport
    backend.auth._access_token = "outdated"
    transport.lose_answer_of = {REFRESH: httpx.ReadTimeout("lost")}
    with pytest.raises(ServerUnavailable):
        students.list_students()

    transport.lose_answer_of = {}
    moment = session_service._utcnow() + timedelta(seconds=silence)
    monkeypatch.setattr(session_service, "_utcnow", lambda: moment)
    if goes_on:
        assert len(students.list_students()) == len(before)
        assert not backend.auth.session_expired.is_set()
    else:
        with pytest.raises(SessionExpired):
            students.list_students()
    assert transport.paths.count(REFRESH) == 2


def test_new_sign_in_reloads_the_manifest_for_existing_proxies(server) -> None:
    backend = server.backend()
    students = backend.service("StudentService")
    with pytest.raises(SessionExpired):
        students.get_student
    backend.login(server.add_user("admin").username, PASSWORD)
    assert callable(students.delete_student)
    backend.login(server.add_user("teacher").username, PASSWORD)
    assert callable(students.get_student)
    with pytest.raises(AttributeError):
        students.delete_student
    assert backend.auth.transport.paths.count(MANIFEST) == 2
    backend.logout()
    assert backend.user is None and get_current_user() is None
    with pytest.raises(SessionExpired):
        students.get_student


@pytest.mark.parametrize("role", ROLES)
def test_permission_checks_equal_the_real_service_without_requests(server, role) -> None:
    account = server.add_user(role)
    local, local_user = server.local, server.local.get_user(account.id)
    backend = server.backend()
    remote, user = backend.permission_service, backend.login(account.username, PASSWORD)
    sent = list(backend.auth.transport.paths)
    names = [item.value for item in Capability] + list(LEGACY_CAPABILITY_ALIASES)

    assert get_current_user() is user
    granted = {name for name in names if remote.has_permission(name)}
    assert granted == {name for name in names if local.has_permission(name, local_user)}
    assert granted and (role == "admin" or granted != set(names))
    for name in names:
        assert remote.has_permission(name, user) == (name in granted)
        assert AuthorizationService.allows(user, name) == (name in granted)
        for other in ("user.delete", "student.view"):
            pair = [name, other]
            assert remote.has_any_permission(pair) == local.has_any_permission(pair, local_user)
            assert remote.has_all_permissions(pair) == local.has_all_permissions(pair, local_user)
        if name not in granted:
            with pytest.raises(PermissionDeniedError):
                remote.require_permission(name)
    assert remote.get_user_permissions() == local.get_user_permissions(local_user)
    assert remote.get_user_role() == role == user.role.name
    for check in ("is_admin", "is_teacher", "is_reception"):
        assert getattr(remote, check)() == getattr(local, check)(local_user)
    with pytest.raises(ValueError):
        remote.has_permission("no.such.capability")
    assert backend.auth.transport.paths == sent


def test_signed_in_user_is_detached_and_carries_no_credentials(server) -> None:
    account = server.add_user("teacher", email="t@example.invalid", phone="0900000000")
    backend = server.backend()
    user = backend.login(account.username, PASSWORD)
    expected = server.local.get_user(account.id)
    for field in ("id", "username", "full_name", "email", "phone", "is_active", "role_id",
                  "force_password_change", "last_login"):
        assert getattr(user, field) == getattr(expected, field), field
    assert user.last_login is not None
    assert user.role.display_name == expected.role.display_name
    assert sa_inspect(user).detached
    with pytest.raises(DetachedInstanceError):
        user.password_hash
    assert backend.center_timezone == "Asia/Ho_Chi_Minh"
    raw = backend.auth.request("GET", ME, writes=False).text
    assert "password_hash" not in raw and expected.password_hash not in raw


def test_rejected_sign_ins_raise_the_same_error_as_the_local_service(server) -> None:
    off = server.add_user(is_active=False)
    for username, password in ((off.username, PASSWORD), ("nobody", PASSWORD), ("x" * 60, "p")):
        remote = server.backend().permission_service
        for service in (server.local, remote):
            with pytest.raises(AuthenticationError):
                service.authenticate_user(username, password)
    assert get_current_user() is None


def test_fifth_wrong_password_locks_the_account_as_locally(server) -> None:
    for make_service in (lambda: server.local, lambda: server.backend().permission_service):
        account = server.add_user()
        service = make_service()
        for _ in range(5):
            with pytest.raises(AuthenticationError):
                service.authenticate_user(account.username, "wrong")
        assert server.local.get_user(account.id).is_locked
        # The right password is refused too, also once the rate limit is over.
        with pytest.raises(AuthenticationError):
            service.authenticate_user(account.username, PASSWORD)
        with pytest.raises(AuthenticationError, match="(?i)locked"):
            make_service().authenticate_user(account.username, PASSWORD)


def test_outdated_application_is_told_to_update(server) -> None:
    backend = server.backend()
    backend.auth.transport._client.headers["X-Client-Version"] = "1.0.0"
    try:
        with pytest.raises(AuthenticationError, match="1.2.0"):
            backend.permission_service.authenticate_user(server.add_user().username, PASSWORD)
    finally:
        backend.auth.transport._client.headers["X-Client-Version"] = "1.2.0"


def test_forced_password_change_then_continue_like_the_login_dialog(server) -> None:
    account = server.add_user("reception", force_password_change=True)
    expired = []
    backend = server.backend()
    backend.auth.on_session_expired = lambda: expired.append(True)
    service = backend.permission_service
    user = service.authenticate_user(account.username, PASSWORD)
    assert user.force_password_change
    # As in the desktop dialog, nobody is signed in until the change succeeds.
    assert get_current_user() is None

    updated = service.change_password(user.id, PASSWORD, NEW_PASSWORD)
    assert isinstance(updated, User) and updated.id == user.id
    assert not updated.force_password_change
    assert service.get_user(user.id).force_password_change is False
    assert get_current_user() is updated is backend.user
    assert isinstance(backend.service("StudentService").list_students(), list)
    assert expired == []
    with pytest.raises(AuthenticationError):
        server.local.authenticate_user(account.username, PASSWORD)


@pytest.mark.parametrize(("current", "new"), [
    ("wrong-password", NEW_PASSWORD), (PASSWORD, "short"), (PASSWORD, PASSWORD),
])
def test_rejected_password_change_has_the_local_message(server, current, new) -> None:
    account = server.add_user()
    service = server.backend().permission_service
    service.authenticate_user(account.username, PASSWORD)
    with pytest.raises(AuthenticationError) as local:
        server.local.change_password(account.id, current, new)
    with pytest.raises(AuthenticationError) as remote:
        service.change_password(account.id, current, new)
    assert str(remote.value) == str(local.value)
    assert service.get_user(account.id).id == account.id


def test_password_of_another_account_cannot_be_changed(server) -> None:
    backend = server.backend()
    other = server.add_user()
    backend.login(server.add_user("admin").username, PASSWORD)
    with pytest.raises(AuthenticationError):
        backend.permission_service.change_password(other.id, PASSWORD, NEW_PASSWORD)
    assert CHANGE_PASSWORD not in backend.auth.transport.paths


def test_changed_password_with_failed_new_sign_in_asks_to_sign_in_again(server) -> None:
    account = server.add_user()
    backend = server.backend()
    backend.login(account.username, PASSWORD)
    backend.auth.transport.lose_answer_of[LOGIN] = httpx.ConnectError("down")
    with pytest.raises(AuthenticationError, match="was changed"):
        backend.permission_service.change_password(account.id, PASSWORD, NEW_PASSWORD)
    assert backend.user is None and get_current_user() is None
    assert backend.auth.access_token is None
    backend.auth.transport.lose_answer_of.clear()
    assert backend.login(account.username, NEW_PASSWORD).id == account.id


def test_administration_is_forwarded_to_the_server(server) -> None:
    target = server.add_user()
    backend = server.backend()
    backend.login(server.add_user("admin").username, PASSWORD)
    backend.permission_service.set_user_active(target.id, False)
    assert server.local.get_user(target.id).is_active is False


def test_saved_write_with_lost_answer_is_unknown_and_not_repeated(server) -> None:
    with server.factory.begin() as db:
        student = Student(student_code="HS-LOST", full_name="Before", status="ACTIVE")
        db.add(student)
        db.flush()
        student_id = student.id
    seen = []
    dispatcher = EventDispatcher()
    dispatcher.subscribe(StudentUpdated, seen.append)
    backend = server.backend(event_dispatcher=dispatcher)
    backend.login(server.add_user("admin").username, PASSWORD)
    students = backend.service("StudentService")
    transport = backend.auth.transport
    shown = students.get_student(student_id)
    transport.paths.clear()

    transport.lose_answer_of[RPC] = httpx.ReadTimeout("slow")
    with pytest.raises(WriteOutcomeUnknown), based_on(shown):
        students.update_student(student_id, full_name="After")
    assert transport.paths.count(RPC) == 1 and seen == []
    with pytest.raises(ServerUnavailable):
        students.get_student(student_id)
    assert transport.paths.count(RPC) == 2

    transport.lose_answer_of.clear()
    stored = students.get_student(student_id)
    assert stored.full_name == "After"
    with based_on(stored):
        students.update_student(student_id, full_name="Again")
    assert [(event.student_id, event.student_name) for event in seen] == [(student_id, "Again")]


@pytest.fixture
def unencodable(monkeypatch):
    """Names of the classes whose results the server cannot encode."""
    names: set[str] = set()

    def encode_result(value, **kwargs):
        if type(value).__name__ in names:
            raise WireEncodeError("forced")
        return encode(value, **kwargs)

    monkeypatch.setattr("centermanager_server.app.wire_encode", encode_result)
    return names


def test_a_saved_write_whose_result_cannot_be_sent_is_unknown(server, unencodable) -> None:
    with server.factory.begin() as db:
        db.add(FinancePeriod(duration_months=1, status="ACTIVE", effective_from=date(2026, 1, 1)))
    backend = server.backend()
    backend.login(server.add_user("finance").username, PASSWORD)
    incomes = backend.service("IncomeService")
    entered = (Decimal("1000.50"), "Other", "CASH", date(2026, 2, 3))

    def saved() -> list[int]:
        with server.factory() as db:
            return db.scalars(select(Income.id)).all()

    unencodable.add("Income")
    with pytest.raises(WriteOutcomeUnknown):
        incomes.create_income(*entered, idempotency_key="lost-1", invoice_status="NOT_INVOICED")
    (income_id,) = saved()

    # A read saved nothing, so it stays a plain server error.
    with pytest.raises(RemoteHTTPError) as failure:
        incomes.get_income(income_id)
    assert (failure.value.status_code, str(failure.value)) == (500, "INTERNAL_ERROR")

    unencodable.clear()
    assert incomes.create_income(*entered, idempotency_key="lost-1", invoice_status="NOT_INVOICED").id == income_id
    assert saved() == [income_id]


def test_a_write_that_failed_in_the_service_is_not_unknown(server, monkeypatch) -> None:
    service = server.client.app.state.rpc_registry._services["IncomeService"]

    def fail(*_args, **_kwargs):
        raise RuntimeError("nothing was saved")

    monkeypatch.setattr(service, "create_income", fail)
    backend = server.backend()
    backend.login(server.add_user("finance").username, PASSWORD)
    with pytest.raises(RemoteHTTPError) as failure:
        backend.service("IncomeService").create_income(
            Decimal("1"), "Other", "CASH", date(2026, 2, 3), invoice_status="NOT_INVOICED"
        )
    assert failure.value.status_code == 500


# --- Scripted server --------------------------------------------------------


READ, WRITE, UNCLASSIFIED = "StudentService.get_student", "StudentService.update_student", \
    "StudentService.archive_student"


def _expiry() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()


def _tokens(access: str) -> dict:
    return {"access_token": access, "refresh_token": "r-" + access,
            "refresh_expires_at": _expiry()}


def _signed_in(answer_rpc, *, overrides=None, **kwargs):
    """A signed-in backend whose RPC calls are answered by ``answer_rpc``."""
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        calls.append(path)
        if overrides and path in overrides:
            return overrides[path](request)
        if path == LOGIN:
            return httpx.Response(200, json=_tokens("first"))
        if path == "/api/v1/auth/refresh":
            return httpx.Response(200, json=_tokens("second"))
        if path == MANIFEST:
            return httpx.Response(200, json={
                "methods": [READ, WRITE, UNCLASSIFIED],
                "access": {READ: "read", WRITE: "write"},
            })
        if path == ME:
            return httpx.Response(200, json={
                "user": {
                    "id": 1, "username": "a", "full_name": "A", "role": "admin",
                    "email": None, "phone": None, "is_active": True, "role_id": 1,
                    "force_password_change": False, "last_login": None,
                },
                "role": {"id": 1, "name": "admin", "display_name": "Admin",
                         "description": None, "is_system": True, "permissions": []},
                "permissions": [],
            })
        return answer_rpc(request)

    transport = HTTPTransport("https://server.test", "1.2.0", client=httpx.Client(
        base_url="https://server.test", transport=httpx.MockTransport(handler)
    ))
    backend = RemoteBackend(AuthClient(transport, MemoryTokenStore()), "1.2.0", **kwargs)
    return backend, calls


def _failing(error):
    def answer(request):
        raise error("lost", request=request)
    return answer


def _call(backend: RemoteBackend, name: str):
    service, method = name.split(".")
    return getattr(backend.service(service), method)(1)


@pytest.mark.parametrize("answer", [
    _failing(httpx.ReadTimeout),
    _failing(httpx.WriteTimeout),
    _failing(httpx.ReadError),
    _failing(httpx.RemoteProtocolError),
    lambda request: httpx.Response(502, text="bad gateway"),
    lambda request: httpx.Response(504, text="gateway timeout"),
])
def test_lost_answer_is_unknown_for_writes_and_unavailable_for_reads(answer) -> None:
    backend, calls = _signed_in(answer)
    backend.login("a", "p")
    for name, error in ((WRITE, WriteOutcomeUnknown), (UNCLASSIFIED, WriteOutcomeUnknown),
                        (READ, ServerUnavailable)):
        calls.clear()
        with pytest.raises(error):
            _call(backend, name)
        assert calls == [RPC]


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout])
def test_write_that_was_never_sent_is_plainly_unavailable(error) -> None:
    backend, calls = _signed_in(_failing(error))
    backend.login("a", "p")
    calls.clear()
    with pytest.raises(ServerUnavailable):
        _call(backend, WRITE)
    assert calls == [RPC]


def test_write_is_repeated_only_after_401() -> None:
    def answer(request):
        if request.headers["Authorization"] == "Bearer first":
            return httpx.Response(401, json={"detail": "expired"})
        raise httpx.ReadTimeout("lost", request=request)

    backend, calls = _signed_in(answer)
    backend.login("a", "p")
    calls.clear()
    with pytest.raises(WriteOutcomeUnknown):
        _call(backend, WRITE)
    assert calls == [RPC, "/api/v1/auth/refresh", RPC]


@pytest.mark.parametrize("body", [b"{", b"[]", b"{}", b'{"result": {"$unknown": 1}}'])
def test_unreadable_success_of_a_write_is_not_reported_as_a_failure(body) -> None:
    backend, _ = _signed_in(lambda request: httpx.Response(200, content=body))
    backend.login("a", "p")
    with pytest.raises(WriteOutcomeUnknown):
        _call(backend, WRITE)
    with pytest.raises((RemoteHTTPError, ValueError)):
        _call(backend, READ)


@pytest.mark.parametrize("path", [LOGIN, ME, MANIFEST])
def test_connection_lost_while_signing_in_leaves_no_session(path) -> None:
    backend, _ = _signed_in(None, overrides={path: _failing(httpx.ReadTimeout)})
    with pytest.raises(ServerUnavailable):
        backend.permission_service.authenticate_user("a", "p")
    assert backend.user is None and get_current_user() is None
    assert backend.auth.access_token is None and backend.auth.token_store.load() is None


def test_logout_without_connection_still_forgets_the_user() -> None:
    backend, _ = _signed_in(
        None, overrides={"/api/v1/auth/logout": _failing(httpx.ConnectError)}
    )
    backend.login("a", "p")
    with pytest.raises(ServerUnavailable):
        backend.logout()
    assert backend.user is None and get_current_user() is None
    assert backend.auth.access_token is None


def test_unreadable_event_is_logged_and_dropped(caplog) -> None:
    def event(name: str) -> StudentUpdated:
        return StudentUpdated(student_id=1, student_code="HS1", student_name=name, changes=[])

    broken = encode(event("PRIVATE-NAME"))
    broken["f"]["unknown_field"] = 1
    events = [encode(event("one")), broken, {"$dc": "os.path.Evil", "f": {}}, 7,
              encode(event("two"))]
    seen = []
    dispatcher = EventDispatcher()
    dispatcher.subscribe(StudentUpdated, seen.append)
    answer = lambda request: httpx.Response(200, json={"result": 5, "events": events})  # noqa: E731
    backend, _ = _signed_in(answer, event_dispatcher=dispatcher)
    backend.login("a", "p")
    with caplog.at_level(logging.WARNING):
        assert _call(backend, WRITE) == 5
    assert [item.student_name for item in seen] == ["one", "two"]
    assert caplog.text.count("Dropped an event of StudentService.update_student") == 3
    assert "PRIVATE-NAME" not in caplog.text


# --- What the desktop window builds on ----------------------------------------


class _Observer:
    def __init__(self) -> None:
        self.seen: list[object] = []
        self.sending = True

    def may_send(self) -> bool:
        return self.sending

    def call_succeeded(self) -> None:
        self.seen.append("ok")

    def call_failed(self, error: Exception) -> None:
        self.seen.append(type(error))


def test_can_call_follows_the_manifest_of_the_signed_in_user(server) -> None:
    backend = server.backend()
    assert not backend.can_call("StudentService.get_student")
    backend.login(server.add_user("teacher").username, PASSWORD)
    assert backend.can_call("StudentService.update_student")
    assert not backend.can_call("StudentService.delete_student")
    assert not backend.can_call("StudentService.no_such_method")
    assert backend.has_capability("student.update")
    assert not backend.has_capability("student.delete")
    backend.logout()
    assert not backend.can_call("StudentService.update_student")


def test_observer_hears_every_outcome_once(server) -> None:
    observer = _Observer()
    backend = server.backend(observer=observer)
    students = backend.service("StudentService")
    with pytest.raises(SessionExpired):
        students.get_student
    backend.login(server.add_user("admin").username, PASSWORD)
    students.list_students()
    transport = backend.auth.transport
    transport.lose_answer_of = {RPC: httpx.ReadTimeout("lost")}
    with pytest.raises(ServerUnavailable):
        students.list_students()
    with pytest.raises(WriteOutcomeUnknown):
        students.create_student(full_name="Somebody")
    assert observer.seen == [SessionExpired, "ok", ServerUnavailable, WriteOutcomeUnknown]


def test_refused_call_is_not_sent_and_not_an_unknown_outcome(server) -> None:
    observer = _Observer()
    backend = server.backend(observer=observer)
    backend.login(server.add_user("admin").username, PASSWORD)
    students = backend.service("StudentService")
    backend.auth.transport.paths.clear()
    observer.sending = False
    with pytest.raises(ServerUnavailable):
        students.list_students()
    with pytest.raises(ServerUnavailable):
        students.create_student(full_name="Somebody")
    assert backend.auth.transport.paths == []
    assert observer.seen == [ServerUnavailable, ServerUnavailable]

    observer.sending = True
    students.list_students()
    assert backend.auth.transport.paths == [RPC]


@pytest.mark.parametrize("total, connect", [(15.0, 5.0), (2.0, 2.0)])
def test_connecting_gives_up_before_reading_does(total, connect) -> None:
    transport = HTTPTransport("https://server.test", "1.2.0", timeout=total)
    try:
        assert transport._client.timeout == httpx.Timeout(total, connect=connect)
    finally:
        transport.close()
