"""Who is limited at sign-in, behind a proxy and without one; API docs are off (#111)."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from centermanager_server.app import create_app
from centermanager_server.auth.models import AuthSession
from centermanager_server.client_address import client_address
from centermanager_server.settings import Settings
from test_auth_api import auth_client  # noqa: F401 - fixture

SERVER_PACKAGE = Path(__file__).resolve().parents[1] / "src" / "centermanager_server"
PROXY = "172.30.0.2"
HEADER = "CF-Connecting-IP"
BEHIND_PROXY = {"trusted_proxies": f"{PROXY}, fd00:30::/64", "client_ip_header": HEADER}
PASSWORD = "Correct-Horse-123!"


def _settings(**values) -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://unused/unused",
        jwt_secret="test-only-secret-with-at-least-32-characters",
        **values,
    )


def _seen(direct: str | None, *headers: tuple[str, str], **values) -> str:
    request = Request({
        "type": "http",
        "client": None if direct is None else (direct, 50000),
        "headers": [(name.lower().encode(), value.encode()) for name, value in headers],
    })
    return client_address(request, _settings(**(values or BEHIND_PROXY)))


@pytest.mark.parametrize(("direct", "header", "expected"), [
    (PROXY, "203.0.113.7", "203.0.113.7"),
    (PROXY, " 203.0.113.7 ", "203.0.113.7"),
    (f"::ffff:{PROXY}", "203.0.113.7", "203.0.113.7"),
    ("fd00:30::9", "2001:db8::7", "2001:db8::7"),
    (PROXY, "2001:0DB8:0:0::7", "2001:db8::7"),
    (PROXY, "::ffff:203.0.113.7", "203.0.113.7"),
])
def test_a_trusted_proxy_names_the_caller(direct, header, expected) -> None:
    assert _seen(direct, (HEADER, header)) == expected


@pytest.mark.parametrize("direct", ["198.51.100.4", "172.30.0.3", "2001:db8::1", "testclient"])
def test_a_header_from_anybody_else_is_ignored(direct) -> None:
    assert _seen(direct, (HEADER, "203.0.113.7")) == direct


@pytest.mark.parametrize("header", [
    "", "unknown", "203.0.113.7:443", "203.0.113", "[2001:db8::7]", "fe80::1%eth0",
    "203.0.113.7, 198.51.100.4", "203.0.113.7\n198.51.100.4", "203.0.113.0/24", "1" * 5000,
])
def test_a_malformed_header_gives_the_direct_address(header) -> None:
    assert _seen(PROXY, (HEADER, header)) == PROXY


def test_a_missing_repeated_or_other_header_gives_the_direct_address() -> None:
    assert _seen(PROXY) == PROXY
    assert _seen(PROXY, (HEADER, "203.0.113.7"), (HEADER, "203.0.113.8")) == PROXY
    assert _seen(PROXY, ("X-Forwarded-For", "203.0.113.7")) == PROXY
    assert _seen(None, (HEADER, "203.0.113.7")) == "unknown"


def test_by_default_no_header_counts() -> None:
    default = {"trusted_proxies": "", "client_ip_header": ""}
    for direct in (PROXY, "127.0.0.1", "2001:db8::1"):
        assert _seen(
            direct, (HEADER, "203.0.113.7"), ("X-Forwarded-For", "203.0.113.7"), **default
        ) == direct
    assert _settings().trusted_proxies == _settings().client_ip_header == ""


@pytest.mark.parametrize("values", [
    {"trusted_proxies": PROXY},
    {"client_ip_header": HEADER},
    {"trusted_proxies": "proxy.local", "client_ip_header": HEADER},
    {"trusted_proxies": "172.30.0.2/16", "client_ip_header": HEADER},
    {"trusted_proxies": PROXY, "client_ip_header": "CF Connecting"},
])
def test_an_unusable_proxy_setting_stops_the_start_without_quoting_secrets(values) -> None:
    with pytest.raises(ValidationError) as refused:
        _settings(**values)
    assert "test-only-secret" not in str(refused.value)
    assert "unused/unused" not in str(refused.value)


def test_a_short_secret_is_not_quoted() -> None:
    with pytest.raises(ValidationError) as refused:
        Settings(_env_file=None, database_url="postgresql://u:pw-of-db@h/d", jwt_secret="tiny-one")
    assert "tiny-one" not in str(refused.value) and "pw-of-db" not in str(refused.value)


def test_the_address_is_read_in_one_place() -> None:
    readers = {
        path.name
        for path in SERVER_PACKAGE.rglob("*.py")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Attribute) and node.attr == "client"
        and isinstance(node.value, ast.Name) and node.value.id == "request"
    }
    assert readers == {"client_address.py"}


@pytest.fixture
def server(auth_client):  # noqa: F811
    """The server of the authentication tests, reached from a chosen address."""
    client, usernames, _ = auth_client
    config = client.app.state.settings

    def connect(direct: str, **values) -> TestClient:
        app = create_app(config.model_copy(update=values or BEHIND_PROXY))
        connected = TestClient(app, client=(direct, 50000))
        opened.append(app.state.engine)
        return connected

    opened: list = []
    yield connect, usernames
    for engine in opened:
        engine.dispose()


def _login(client: TestClient, username: str, address: str | None, password: str = "wrong"):
    return client.post(
        "/api/v1/auth/login",
        headers={} if address is None else {HEADER: address},
        json={"username": username, "password": password, "client_version": "1.2.0"},
    )


def test_two_people_behind_one_proxy_do_not_lock_each_other_out(server) -> None:
    connect, usernames = server
    client = connect(PROXY)
    mistyped = [_login(client, f"nobody_{i}", "203.0.113.7").status_code for i in range(11)]
    assert mistyped == [401] * 10 + [429]

    other = _login(client, usernames[0], "203.0.113.8", PASSWORD)
    assert other.status_code == 200
    # Changing the password counts by the same address: one is limited, the other is not.
    signed_in = {"Authorization": f"Bearer {other.json()['access_token']}"}
    wrong = {"current_password": "wrong", "new_password": "Another-Horse-456!"}
    answers = {
        address: client.post(
            "/api/v1/auth/change-password", json=wrong, headers={**signed_in, HEADER: address}
        ).status_code
        for address in ("203.0.113.7", "203.0.113.8")
    }
    assert answers == {"203.0.113.7": 429, "203.0.113.8": 400}


def test_an_invented_header_does_not_escape_the_limit(server) -> None:
    connect, _ = server
    client = connect("198.51.100.4")
    answers = [_login(client, f"nobody_{i}", f"203.0.113.{i}").status_code for i in range(11)]
    assert answers == [401] * 10 + [429]


@pytest.mark.parametrize(("direct", "header", "stored"), [
    (PROXY, "2001:db8::7", "2001:db8::7"),
    (PROXY, "not an address", PROXY),
    ("198.51.100.4", "203.0.113.7", "198.51.100.4"),
])
def test_the_session_keeps_the_same_address(server, direct, header, stored) -> None:
    connect, usernames = server
    client = connect(direct)
    assert _login(client, usernames[0], header, PASSWORD).status_code == 200
    with sessionmaker(bind=client.app.state.engine)() as db:
        assert db.scalars(select(AuthSession.ip_address)).all() == [stored]


@pytest.mark.parametrize(("direct", "header", "seen"), [
    (PROXY, "203.0.113.7", "203.0.113.7"),
    (PROXY, None, PROXY),
    ("198.51.100.4", "203.0.113.7", "198.51.100.4"),
])
def test_the_installation_can_ask_whom_the_server_sees(server, direct, header, seen) -> None:
    connect, _ = server
    answer = connect(direct).get(
        "/api/v1/caller", headers={} if header is None else {HEADER: header}
    )
    assert (answer.status_code, answer.json()) == (200, {"address": seen})


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"])
def test_the_api_description_is_off_unless_it_is_switched_on(path, monkeypatch) -> None:
    def status() -> int:
        app = create_app(_settings())
        try:
            return TestClient(app).get(path).status_code
        finally:
            app.state.engine.dispose()

    assert status() == 404
    monkeypatch.setenv("CM_SERVER_API_DOCS", "true")
    assert status() == 200
