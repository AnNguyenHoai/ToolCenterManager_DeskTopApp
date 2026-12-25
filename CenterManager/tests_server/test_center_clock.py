"""TECH-108a: the server's "today" and "now" are the center's, not the computer's."""

from __future__ import annotations

import ast
import inspect
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy.orm import sessionmaker

import centermanager
from centermanager.core.clock import Clock, get_clock, set_clock, zoned_clock
from centermanager.models.user import User
from centermanager_server.app import create_app
from centermanager_server.composition import build_auth_services, build_rpc_services
from centermanager_server.settings import Settings

SECRET = "test-only-secret-with-at-least-32-characters"


def _settings(**values) -> Settings:
    return Settings(
        _env_file=None, database_url="postgresql+psycopg://unused/unused",
        jwt_secret=SECRET, **values,
    )


@pytest.fixture(autouse=True)
def restore_clock():
    installed = get_clock()
    yield
    set_clock(installed)


# --- Setting --------------------------------------------------------------------


def test_the_center_is_in_vietnam_by_default(monkeypatch) -> None:
    monkeypatch.delenv("CM_SERVER_TIMEZONE", raising=False)
    assert _settings().timezone == "Asia/Ho_Chi_Minh"


def test_the_environment_chooses_the_zone(monkeypatch) -> None:
    monkeypatch.setenv("CM_SERVER_TIMEZONE", "Asia/Tokyo")
    assert _settings().timezone == "Asia/Tokyo"


@pytest.mark.parametrize("name", ["Asia/Hanoi", "GMT+7", "", "Asia", "../etc/passwd", "/etc/localtime"])
def test_the_server_does_not_start_with_an_unknown_zone(monkeypatch, name: str) -> None:
    monkeypatch.setenv("CM_SERVER_DATABASE_URL", "postgresql+psycopg://unused/unused")
    monkeypatch.setenv("CM_SERVER_JWT_SECRET", SECRET)
    monkeypatch.setenv("CM_SERVER_TIMEZONE", name)
    with pytest.raises(ValidationError, match="IANA time zone"):
        create_app()


# --- Clock ----------------------------------------------------------------------


@pytest.mark.parametrize(("zone", "hours"), [("Asia/Ho_Chi_Minh", 7), ("Pacific/Kiritimati", 14)])
def test_starting_the_server_sets_the_clock_of_the_services(zone: str, hours: int) -> None:
    create_app(_settings(timezone=zone))
    expected = datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=hours)
    assert get_clock().now().tzinfo is None
    assert abs(get_clock().now() - expected) < timedelta(seconds=30)


@pytest.mark.parametrize("system_zone", ["UTC", "America/New_York", "Asia/Tokyo"])
def test_the_zone_of_the_operating_system_does_not_matter(
    at_center_time, monkeypatch, system_zone: str
) -> None:
    import time

    instant = at_center_time(2026, 12, 5, 1, 30)
    monkeypatch.setenv("TZ", system_zone)
    time.tzset()
    assert instant == datetime(2026, 12, 4, 18, 30, tzinfo=timezone.utc)
    assert get_clock().now() == datetime(2026, 12, 5, 1, 30)
    assert get_clock().today() == date(2026, 12, 5)
    assert get_clock().to_local(instant) == datetime(2026, 12, 5, 1, 30)


def test_the_default_clock_still_follows_the_computer(at_center_time, monkeypatch) -> None:
    import time

    monkeypatch.setenv("TZ", "Asia/Tokyo")
    time.tzset()
    instant = datetime(2026, 12, 4, 18, 30, tzinfo=timezone.utc)
    assert Clock().to_local(instant) == datetime(2026, 12, 5, 3, 30)
    assert abs(Clock().now() - datetime.now()) < timedelta(seconds=30)


# --- Every exposed service uses it --------------------------------------------------


def _reads_computer_time(tree: ast.AST) -> list[int]:
    """Lines calling date.today(), datetime.today() or datetime.now() without a zone."""
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in ("date", "datetime")
        and (node.func.attr == "today" or (node.func.attr == "now" and not (node.args or node.keywords)))
    ]


def test_the_scan_finds_calls_that_follow_the_computer() -> None:
    source = "date.today()\ndatetime.now()\ndatetime.now(timezone.utc)\nget_clock().now()\n"
    assert _reads_computer_time(ast.parse(source)) == [1, 2]


def test_no_exposed_service_or_repository_reads_the_time_of_the_computer() -> None:
    factory = sessionmaker()  # never opened
    permission_service, _ = build_auth_services(factory, _settings())
    services = build_rpc_services(
        factory, permission_service, timezone="Asia/Ho_Chi_Minh", attachments_root=Path("unused")
    )
    files = {
        Path(inspect.getfile(cls))
        for service in services.values()
        for cls in type(service).__mro__
        if cls.__module__.startswith("centermanager")
    }
    assert {
        "teacher_service.py", "employee_service.py", "employee_working_time_service.py",
        "employee_schedule_service.py", "employee_work_registration_service.py",
        "employee_admin_management_service.py", "permission_service.py", "audit_service.py",
    } <= {path.name for path in files}
    # Holds the end of an account lock.
    files.add(Path(inspect.getfile(User)))
    files |= set((Path(centermanager.__file__).parent / "repositories").glob("*.py"))
    found = {
        path.name: lines
        for path in sorted(files)
        if (lines := _reads_computer_time(ast.parse(path.read_text(encoding="utf-8"))))
    }
    assert found == {}


def test_zoned_clock_reads_the_instant_every_time() -> None:
    from zoneinfo import ZoneInfo

    instants = iter([
        datetime(2026, 12, 4, 16, 59, tzinfo=timezone.utc),
        datetime(2026, 12, 4, 17, 0, tzinfo=timezone.utc),
    ])
    clock = zoned_clock(ZoneInfo("Asia/Ho_Chi_Minh"), lambda: next(instants))
    assert [clock.today(), clock.today()] == [date(2026, 12, 4), date(2026, 12, 5)]
