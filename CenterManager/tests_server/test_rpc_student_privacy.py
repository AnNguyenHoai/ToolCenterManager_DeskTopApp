"""Issue #64: a finance answer names the student and carries no other personal data.

Every finance method of the allowlist is scanned, so a new one is covered as
soon as it has the parity or write case that the other test modules demand.
"""

from __future__ import annotations

import os
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, update
from sqlalchemy.orm.exc import DetachedInstanceError

from centermanager.models.income import Income
from centermanager.models.parent import Parent
from centermanager.models.student import Student
from centermanager.wire import decode, encode
from centermanager_server.app import create_app
from centermanager_server.rpc.registry import RPC_METHODS, Requires
from centermanager_server.settings import Settings
from test_rpc_reads import PARITY_CASES, READ_METHODS, _Env
from test_rpc_writes import ALLOWED_ROLES, ROLES, WRITE_CASES, _Database

VISIBLE = {"id", "student_code", "full_name", "status"}
PERSONAL = {
    "preferred_name": "Secretnick", "date_of_birth": date(1909, 9, 9), "gender": "Secretgender",
    "current_level": "Secretlevel", "enrollment_date": date(1908, 8, 8),
    "notes": "Secretnotes", "profile_image_path": "secret/photo.png",
}
PARENT = {"name": "Secretparent", "phone": "0987123987"}
SECRETS = [str(value) for value in (*PERSONAL.values(), *PARENT.values())]
# Holds everything except student.view, and everything.
CUSTOM = ("without_student_view", "all_reads")
SEES_STUDENTS = {"admin", "manager", "teacher", "reception", "all_reads"}


def _finance(name: str) -> bool:
    service, method = name.split(".")
    policy = RPC_METHODS[service][method]
    return isinstance(policy, Requires) and any(
        capability.value.startswith("finance.") for capability in policy.capabilities
    )


FINANCE_READS = sorted(name for name in READ_METHODS if _finance(name))
FINANCE_WRITES = sorted(name for name in WRITE_CASES if _finance(name))
# The reads that return rows with their whole student.
CARRY_STUDENTS = (
    "IncomeService.get_income", "IncomeService.list_incomes",
    "FinanceDashboardService.get_dashboard_data",
)


@pytest.fixture(scope="module")
def seeded_env():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for RPC privacy tests.")
    admin_engine = create_engine(configured_url)
    database = _Database(admin_engine, configured_url)
    try:
        app = create_app(Settings(
            _env_file=None, database_url=database.url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            env = _Env(client, database.factory, database.ids)
            with database.factory.begin() as db:
                db.execute(update(Student).values(**PERSONAL))
                db.execute(update(Parent).values(**PARENT))
                # As the services save them, so the dashboard lists them.
                db.execute(update(Income).values(
                    finance_period_start=env.ids.lesson_day.replace(day=1)
                ))
            env.ids.second_roster = []
            for username in (*ROLES, *CUSTOM):
                env.token(username)
            database.snapshot()
            env.database = database
            yield env
    finally:
        database.drop()
        admin_engine.dispose()


@pytest.fixture
def env(seeded_env):
    seeded_env.database.restore()
    return seeded_env


def _students(value) -> list[dict]:
    """Every encoded Student, at any depth."""
    if isinstance(value, dict):
        found = [value] if str(value.get("$orm", "")).endswith(".Student") else []
        return found + [row for item in value.values() for row in _students(item)]
    if isinstance(value, list):
        return [row for item in value for row in _students(item)]
    return []


def _leaks(text: str) -> list[str]:
    return [secret for secret in SECRETS if secret in text]


def _assert_only_identity(response) -> None:
    assert _leaks(response.text) == []
    for row in _students(response.json()):
        assert set(row["f"]) == VISIBLE and row["r"] == {}


@pytest.mark.parametrize("username", (*ROLES, *CUSTOM))
@pytest.mark.parametrize("name", FINANCE_READS)
def test_a_finance_read_names_the_student_and_no_more(env, name: str, username: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    response = env.rpc(username, name, *args, **kwargs)
    if username == "without_student_view":
        assert response.status_code == 200, response.text
    if username not in SEES_STUDENTS or response.status_code != 200:
        _assert_only_identity(response)


@pytest.mark.parametrize("username", (*ROLES, "without_student_view"))
@pytest.mark.parametrize("name", FINANCE_WRITES)
def test_a_finance_write_names_the_student_and_no_more(env, name: str, username: str) -> None:
    args, kwargs = WRITE_CASES[name](env.ids)
    response = env.rpc(username, name, *args, **kwargs)
    if username in ALLOWED_ROLES.get(name, ()):
        assert response.status_code == 200, response.text
    if username not in SEES_STUDENTS or response.status_code != 200:
        _assert_only_identity(response)


@pytest.mark.parametrize("name", CARRY_STUDENTS)
def test_the_scan_finds_the_data_of_a_user_who_may_see_students(env, name: str) -> None:
    """Otherwise a scan that finds nothing would prove nothing."""
    args, kwargs = PARITY_CASES[name](env.ids)
    for username in ("manager", "all_reads"):
        response = env.rpc(username, name, *args, **kwargs)
        assert _leaks(response.text), username
        assert any(set(row["f"]) > VISIBLE for row in _students(response.json()))
    limited = env.rpc("finance", name, *args, **kwargs)
    assert _students(limited.json()), "the student is still named"


def test_a_user_who_may_see_students_receives_the_unchanged_answer(env) -> None:
    for name in CARRY_STUDENTS:
        args, kwargs = PARITY_CASES[name](env.ids)
        local = env.direct("manager", name, *args, **kwargs)
        assert env.rpc("manager", name, *args, **kwargs).json()["result"] == encode(local)


def test_withheld_columns_are_not_loaded_rather_than_empty(env) -> None:
    income = env.result("finance", "IncomeService.get_income", env.ids.income)
    assert income.student.full_name == "Student Main"
    for column in (*PERSONAL, "parents"):
        with pytest.raises(DetachedInstanceError):
            getattr(income.student, column)


def test_events_of_a_finance_write_are_limited_too(env) -> None:
    """No event carries a row today; the same limit applies if one ever does."""
    bus = env.client.app.state.rpc_registry._services["ExpenseService"]._event_bus
    from centermanager.events.finance_events import FinanceDataChanged

    with env.factory() as db:
        student = db.get(Student, env.ids.student)

    def publish_row(event) -> None:
        if event.entity == "expense":
            bus.publish(FinanceDataChanged(entity="student", action="x", entity_id=student))

    bus.register(FinanceDataChanged, publish_row)
    try:
        response = env.rpc("finance", "ExpenseService.delete_expense", env.ids.expense)
    finally:
        bus.unregister(FinanceDataChanged, publish_row)
    assert response.status_code == 200, response.text
    assert len(_students(response.json()["events"])) == 1
    _assert_only_identity(response)
    assert decode(response.json()["events"][0])
