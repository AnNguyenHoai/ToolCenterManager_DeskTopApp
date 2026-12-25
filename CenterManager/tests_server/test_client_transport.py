"""Qt-free acceptance tests for the TECH-105c remote client."""
from __future__ import annotations
import ast, logging, sys, threading, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
import httpx
import pytest
from centermanager.client.auth import (
    AuthClient,
    MemoryTokenStore,
    SessionExpired,
    forget_stored_session,
)
from centermanager.client.proxy import RemoteServiceProxy
from centermanager.client.transport import HTTPTransport, RemoteHTTPError, ServerUnavailable
from centermanager.wire import RemoteServiceError, WireDecodeError, decode_exception

def future_expiry(): return (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
def make_auth(handler, callback=None):
    http = httpx.Client(base_url="https://server.test", transport=httpx.MockTransport(handler))
    transport = HTTPTransport("https://server.test", "1.2.3", client=http)
    auth = AuthClient(transport, MemoryTokenStore(), on_session_expired=callback)
    auth._access_token = "access-old"
    auth.token_store.save("refresh-old", future_expiry())
    return auth

def test_unresolvable_remote_exception_falls_back_only_when_import_enabled():
    payload = {"type": "centermanager.services.future_feature.FutureDomainError", "message": "future validation", "args": {"$tuple": ["future validation"]}}
    with pytest.raises(WireDecodeError): decode_exception(payload)
    error = decode_exception(payload, allow_import=True)
    assert isinstance(error, RemoteServiceError) and error.remote_type == payload["type"]
    assert "future validation" in str(error)

def test_manifest_gates_unknown_methods_without_rpc_request():
    rpc = []
    def handler(request):
        if request.url.path.endswith("/manifest"): return httpx.Response(200, json={"methods": ["StudentService.get_student"]})
        rpc.append(request); return httpx.Response(200, json={"result": 1})
    proxy = RemoteServiceProxy("StudentService", make_auth(handler))
    with pytest.raises(AttributeError): proxy.delete_student(1)
    assert rpc == []

def test_five_concurrent_401s_share_one_refresh_and_retry_once():
    lock = threading.Lock()
    all_initial_401s = threading.Event()
    counts = {"refresh": 0, "rpc": 0}

    def handler(request):
        if request.url.path.endswith("/manifest"):
            return httpx.Response(200, json={"methods": ["StudentService.get_student"]})
        if request.url.path.endswith("/auth/refresh"):
            with lock:
                counts["refresh"] += 1
            assert all_initial_401s.wait(timeout=3)
            return httpx.Response(200, json={
                "access_token": "access-new",
                "refresh_token": "refresh-new",
                "refresh_expires_at": future_expiry(),
            })
        if request.url.path.endswith("/rpc"):
            with lock:
                counts["rpc"] += 1
                if counts["rpc"] == 5:
                    all_initial_401s.set()
            if request.headers.get("Authorization") == "Bearer access-old":
                return httpx.Response(401, json={"detail": "expired"})
            return httpx.Response(200, json={"result": {"student_id": 42}})
        raise AssertionError(request.url.path)

    auth = make_auth(handler)
    proxy = RemoteServiceProxy("StudentService", auth)
    barrier = threading.Barrier(5)
    results, failures = [], []

    def worker():
        try:
            barrier.wait(timeout=2)
            results.append(proxy.get_student(42))
        except Exception as exc:
            failures.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(5)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    assert all(not thread.is_alive() for thread in threads)
    assert failures == []
    assert results == [{"student_id": 42}] * 5
    assert counts == {"refresh": 1, "rpc": 10}
def test_refresh_failure_clears_credentials_and_signals_login():
    calls = []; notified = []
    def handler(request):
        if request.url.path.endswith("/manifest"): return httpx.Response(200, json={"methods": ["StudentService.get_student"]})
        if request.url.path.endswith("/auth/refresh"): return httpx.Response(401, json={"detail": "invalid refresh"})
        calls.append(request); return httpx.Response(401, json={"detail": "expired"})
    auth = make_auth(handler, lambda: notified.append(True)); proxy = RemoteServiceProxy("StudentService", auth)
    with pytest.raises(SessionExpired): proxy.get_student(1)
    assert auth.access_token is None and auth.token_store.load() is None
    assert auth.session_expired.is_set() and notified == [True] and len(calls) == 1

def test_absolute_refresh_expiry_blocks_refresh_attempt():
    calls = []
    def handler(request):
        calls.append(request)
        if request.url.path.endswith("/manifest"): return httpx.Response(200, json={"methods": ["StudentService.get_student"]})
        return httpx.Response(401, json={"detail": "expired"})
    auth = make_auth(handler)
    auth.token_store.save("refresh-old", (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat())
    proxy = RemoteServiceProxy("StudentService", auth)
    with pytest.raises(SessionExpired): proxy.get_student(1)
    assert not any(r.url.path.endswith("/auth/refresh") for r in calls)

class _CredentialStore:
    """Stands in for the ``keyring`` module."""

    def __init__(self, values, error=None):
        self.values, self.error = values, error

    def delete_password(self, service, account):
        if self.error is not None:
            raise self.error
        del self.values[(service, account)]


def test_two_clients_on_one_computer_do_not_share_a_session():
    def signed_in(user):
        def handler(request):
            return httpx.Response(200, json={
                "access_token": f"access-{user}", "refresh_token": f"refresh-{user}",
                "refresh_expires_at": future_expiry(), "user": {"username": user}})
        http = httpx.Client(base_url="https://server.test", transport=httpx.MockTransport(handler))
        auth = AuthClient(HTTPTransport("https://server.test", "1.2.3", client=http))
        auth.login(user, "p", "1.2.3")
        return auth

    first, second = signed_in("first"), signed_in("second")
    assert first.token_store.load()[0] == "refresh-first"
    second.logout()
    assert second.token_store.load() is None
    assert first.token_store.load()[0] == "refresh-first"


def test_the_session_an_older_version_stored_is_removed_and_nothing_else(monkeypatch, caplog):
    values = {("CenterManager", "default"): "OLD-TOKEN", ("CenterManager", "database"): "local"}
    monkeypatch.setitem(sys.modules, "keyring", _CredentialStore(values))
    caplog.set_level(logging.DEBUG)
    forget_stored_session()
    assert values == {("CenterManager", "database"): "local"}
    forget_stored_session()  # nothing is left to remove
    monkeypatch.setitem(sys.modules, "keyring", _CredentialStore({}, OSError("OLD-TOKEN")))
    forget_stored_session()  # no credential store on this computer
    assert "OLD-TOKEN" not in caplog.text


def test_rpc_arguments_and_results_are_not_logged(caplog):
    sentinel = "PRIVATE-RPC-SENTINEL"
    def handler(request):
        if request.url.path.endswith("/manifest"): return httpx.Response(200, json={"methods": ["StudentService.search_students"]})
        return httpx.Response(200, json={"result": sentinel})
    proxy = RemoteServiceProxy("StudentService", make_auth(handler)); caplog.set_level(logging.DEBUG)
    assert proxy.search_students(sentinel) == sentinel
    assert sentinel not in caplog.text

def test_client_package_import_boundary_is_qt_server_and_platform_free():
    root = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "client"
    forbidden = ("centermanager_server", "PySide", "PyQt", "centermanager.platform")
    violations = []
    for path in root.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else ([node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            violations.extend(f"{path.name}: {n}" for n in names if any(n == x or n.startswith(x + ".") for x in forbidden))
    assert violations == []

def test_transport_requires_tls_except_localhost():
    with pytest.raises(ValueError, match="HTTPS"): HTTPTransport("http://remote.example", "1.2.3")
    HTTPTransport("http://localhost:8000", "1.2.3").close()

def test_backend_config_defaults_to_local():
    from centermanager.core.config import Config
    config = Config({"application": {"name": "CenterManager"}})
    assert config.get("backend.mode") == "local" and config.get("backend.server_url") == ""



@pytest.mark.parametrize(
    ("error_type", "status_code"),
    [
        ("INVALID_ARGUMENTS", 422),
        ("INVALID_RPC_REQUEST", 400),
        ("RPC_NOT_ALLOWED", 403),
        ("PAYLOAD_TOO_LARGE", 413),
    ],
)
def test_non_domain_rpc_errors_preserve_http_status(error_type, status_code):
    def handler(request):
        if request.url.path.endswith("/manifest"):
            return httpx.Response(
                200, json={"methods": ["StudentService.get_student"]}
            )
        return httpx.Response(
            status_code,
            json={"error": {"type": error_type, "message": "request rejected"}},
        )

    proxy = RemoteServiceProxy("StudentService", make_auth(handler))
    with pytest.raises(RemoteHTTPError) as raised:
        proxy.get_student(1)
    assert raised.value.status_code == status_code
    assert error_type in str(raised.value)


@pytest.mark.parametrize("failure", ["server_error", "connect_error"])
def test_transient_refresh_failure_preserves_session_and_can_retry(failure):
    refresh_attempts = []
    store = MemoryTokenStore()

    def handler(request):
        if request.url.path.endswith("/manifest"):
            return httpx.Response(
                200, json={"methods": ["StudentService.get_student"]}
            )
        if request.url.path.endswith("/auth/refresh"):
            refresh_attempts.append(True)
            if len(refresh_attempts) == 1:
                if failure == "connect_error":
                    raise httpx.ConnectError(
                        "temporary connection failure", request=request
                    )
                return httpx.Response(503, json={"detail": "deploying"})
            return httpx.Response(
                200,
                json={
                    "access_token": "access-new",
                    "refresh_token": "refresh-new",
                    "refresh_expires_at": future_expiry(),
                },
            )
        if request.headers.get("Authorization") == "Bearer access-old":
            return httpx.Response(401, json={"detail": "expired"})
        return httpx.Response(200, json={"result": {"student_id": 42}})

    http = httpx.Client(
        base_url="https://server.test",
        transport=httpx.MockTransport(handler),
    )
    auth = AuthClient(
        HTTPTransport("https://server.test", "1.2.3", client=http),
        store,
    )
    auth._access_token = "access-old"
    store.save("refresh-old", future_expiry())
    proxy = RemoteServiceProxy("StudentService", auth)

    with pytest.raises(ServerUnavailable):
        proxy.get_student(42)

    assert store.load() is not None
    assert store.load()[0] == "refresh-old"
    assert not auth.session_expired.is_set()
    assert auth.access_token == "access-old"

    assert proxy.get_student(42) == {"student_id": 42}
    assert refresh_attempts == [True, True]
    assert store.load()[0] == "refresh-new"
    assert not auth.session_expired.is_set()
