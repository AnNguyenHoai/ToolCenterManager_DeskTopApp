"""TECH-109c (D-018): every session hears which areas the others have changed."""

from __future__ import annotations

import logging
import re
from decimal import Decimal

import pytest

import centermanager_server.app as server_app
from centermanager.core.data_areas import DataArea
from centermanager.database.base import Base
from centermanager_server.changes import ChangeLog, keep_change_requests_out_of_the_access_log
from centermanager_server.rpc.registry import CHANGED_AREAS
from test_rpc_reads import PASSWORD, TODAY
from test_rpc_writes import ALLOWED_ROLES, ROLES, WRITE_CASES, env, write_env  # noqa: F401

CHANGES = "/api/v1/changes"
UPDATE = "StudentService.update_student"
STUDENTS = ["students"]

# The area of every table. A new table belongs here, and thereby to an area.
AREA_OF_TABLE = {
    **dict.fromkeys(
        ("students", "parents", "assessments", "notes", "documents", "timeline_events",
         "progress", "student_products", "attachments", "reports", "report_cache"),
        DataArea.STUDENTS,
    ),
    **dict.fromkeys(("classes", "class_fee_history", "class_timeline_events"), DataArea.CLASSES),
    **dict.fromkeys(
        ("enrollments", "enrollment_freezes", "enrollment_transfers"), DataArea.ENROLLMENTS
    ),
    **dict.fromkeys(
        ("sessions", "session_notes", "attendances", "student_highlights"), DataArea.SESSIONS
    ),
    **dict.fromkeys(
        ("incomes", "expenses", "expense_timeline_events", "tuition_adjustments",
         "finance_periods", "financial_settlements", "finance_attachments"),
        DataArea.FINANCE,
    ),
    **dict.fromkeys(
        ("teachers", "teacher_assignments", "teacher_documents", "teacher_timeline_events"),
        DataArea.TEACHERS,
    ),
    **dict.fromkeys(
        ("employees", "employee_documents", "employee_schedule_assignments",
         "employee_schedule_exceptions", "employee_schedule_rules", "employee_schedule_weeks",
         "employee_work_registration_blocks", "employee_work_registration_periods",
         "employee_work_registrations", "employee_working_time_entries"),
        DataArea.EMPLOYEES,
    ),
    **dict.fromkeys(
        ("users", "roles", "permissions", "role_permissions", "center_settings"),
        DataArea.ADMINISTRATION,
    ),
}
# Not shown as data that somebody edits; see CHANGED_AREAS.
NO_AREA = {"audit_logs", "auth_sessions", "recovery_change_outbox"}


def _ask(env, username: str, since: str | None = None, *, token: str | None = None) -> dict:  # noqa: F811
    response = env.client.get(
        CHANGES, params={} if since is None else {"since": since},
        headers={"Authorization": f"Bearer {token or env.token(username)}"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _heard(env, username: str, since: str) -> list[str]:  # noqa: F811
    answer = _ask(env, username, since)
    assert answer["all"] is False
    return answer["areas"]


def _tables(env) -> dict:  # noqa: F811
    return {name: digest for name, *digest in env.remote.fingerprint()}


# --- The declaration ----------------------------------------------------------------


def test_every_write_declares_the_areas_it_changes() -> None:
    assert set(CHANGED_AREAS) == set(WRITE_CASES)
    assert all(areas and areas <= set(DataArea) for areas in CHANGED_AREAS.values())


def test_every_table_belongs_to_an_area() -> None:
    assert AREA_OF_TABLE.keys() | NO_AREA == set(Base.metadata.tables)
    assert not AREA_OF_TABLE.keys() & NO_AREA


@pytest.mark.parametrize("name", sorted(WRITE_CASES))
def test_a_write_reaches_the_other_sessions_and_not_its_own(  # noqa: F811
    env, at_center_time, name: str
) -> None:
    # A check-out has to be on the day of the seeded check-in, also around midnight.
    at_center_time(*TODAY.timetuple()[:3], 10, 30)
    author = next(role for role in ("admin", *ROLES) if role in ALLOWED_ROLES[name])
    listener = "teacher" if author != "teacher" else "admin"
    args, kwargs = env.write_case(name)
    mark, before = _ask(env, listener)["mark"], _tables(env)

    response = env.rpc(author, name, *args, **kwargs)
    assert response.status_code == 200, response.text

    changed = {table for table, digest in _tables(env).items() if digest != before[table]}
    assert {AREA_OF_TABLE[table] for table in changed - NO_AREA} == CHANGED_AREAS[name]
    assert _heard(env, listener, mark) == sorted(CHANGED_AREAS[name])
    assert _heard(env, author, mark) == []


# --- The answer ---------------------------------------------------------------------


@pytest.mark.parametrize("username", [*ROLES, "no_reads"])
def test_every_role_may_ask_and_receives_names_of_areas_only(env, username: str) -> None:  # noqa: F811
    mark = _ask(env, username)["mark"]
    author = "admin" if username != "admin" else "manager"
    env.result(author, UPDATE, env.ids.student, full_name="Nguyen Secret", notes="Private")
    env.result(author, "IncomeService.update_income", env.ids.income, amount=Decimal("987654"))
    answer = _ask(env, username, mark)
    assert answer.keys() == {"mark", "all", "areas"}
    assert answer["all"] is False and answer["areas"] == ["finance", "students"]
    assert re.fullmatch(r"[0-9a-f]{32}\.\d+", answer["mark"])


def test_asking_needs_a_living_session(env) -> None:  # noqa: F811
    assert env.client.get(CHANGES).status_code == 401
    assert env.client.get(CHANGES, headers={"Authorization": "Bearer x"}).status_code == 401
    session = _sign_in(env, "teacher")
    _ask(env, "teacher", token=session["access_token"])
    env.client.post("/api/v1/auth/logout", json={"refresh_token": session["refresh_token"]})
    assert env.client.get(
        CHANGES, headers={"Authorization": f"Bearer {session['access_token']}"}
    ).status_code == 401


def _sign_in(env, username: str) -> dict:  # noqa: F811
    limiter = env.client.app.state.login_rate_limiter
    limiter._by_ip.clear()
    limiter._by_username.clear()
    response = env.client.post("/api/v1/auth/login", json={
        "username": username, "password": PASSWORD, "client_version": "1.2.0",
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_the_same_user_on_another_computer_is_another_session(env) -> None:  # noqa: F811
    second = _sign_in(env, "manager")
    mark = _ask(env, "manager")["mark"]
    env.result("manager", UPDATE, env.ids.student, notes="x")
    assert _heard(env, "manager", mark) == []
    assert _ask(env, "manager", mark, token=second["access_token"])["areas"] == STUDENTS
    # Renewing the access token does not start another session.
    renewed = env.client.post(
        "/api/v1/auth/refresh", json={"refresh_token": second["refresh_token"]}
    ).json()["access_token"]
    env.client.post("/api/v1/rpc", headers={"Authorization": f"Bearer {second['access_token']}"},
                    json={"service": "StudentService", "method": "archive_student",
                          "args": [env.ids.student]}).raise_for_status()
    assert _heard(env, "manager", mark) == ["enrollments", "students"]
    after_own = _ask(env, "manager", mark, token=renewed)
    assert after_own["areas"] == STUDENTS  # of the first computer
    assert _ask(env, "manager", after_own["mark"], token=renewed)["areas"] == []


def test_the_sign_in_gives_the_mark_to_start_from(env) -> None:  # noqa: F811
    me = env.client.get(
        "/api/v1/auth/me", headers={"Authorization": f"Bearer {env.token('teacher')}"}
    ).json()
    env.result("manager", UPDATE, env.ids.student, notes="x")
    assert _heard(env, "teacher", me["changes_mark"]) == STUDENTS


# --- What counts as a change --------------------------------------------------------


def test_a_refused_or_failed_write_is_not_told(env, monkeypatch) -> None:  # noqa: F811
    mark = _ask(env, "teacher")["mark"]
    service = env.client.app.state.rpc_registry._services["StudentService"]
    for username, name, args, status in (
        ("finance", "StudentService.archive_student", (env.ids.student,), 403),
        ("admin", UPDATE, (2_000_000_000,), 404),
        ("admin", UPDATE, ("abc",), 422),
        ("admin", "StudentService.delete_student", (env.ids.deleted_student,), 409),
    ):
        assert env.rpc(username, name, *args).status_code == status
    outdated = env.client.post(
        "/api/v1/rpc", headers={"Authorization": f"Bearer {env.token('admin')}"},
        json={"service": "StudentService", "method": "update_student", "args": [env.ids.student],
              "kwargs": {"notes": "x"}, "based_on": [{
                  "type": "students", "id": env.ids.student,
                  "updated_at": "2020-01-01T00:00:00+00:00"}]},
    )
    assert outdated.status_code == 409

    def fail_before_the_commit(student_id: int) -> None:
        with env.remote.factory() as db:
            from centermanager.models.student import Student

            db.get(Student, student_id).notes = "never saved"
            db.flush()
            raise RuntimeError("broken")

    monkeypatch.setattr(service, "archive_student", fail_before_the_commit)
    assert env.rpc("admin", "StudentService.archive_student", env.ids.student).status_code == 500
    assert _heard(env, "teacher", mark) == []
    assert _ask(env, "teacher", mark)["mark"] == mark


def test_a_write_that_fails_after_it_has_saved_something_is_told(
    env, monkeypatch,  # noqa: F811
) -> None:
    from centermanager.models.student import Student

    service = env.client.app.state.rpc_registry._services["StudentService"]
    mark = _ask(env, "teacher")["mark"]

    def fail_after(save):
        def archive(student_id: int) -> None:
            with env.remote.factory() as db:
                save(db, db.get(Student, student_id))
            raise RuntimeError("broken")
        return archive

    def in_a_savepoint_only(db, student) -> None:
        with db.begin_nested():
            student.notes = "never saved"
        db.rollback()

    def committed(db, student) -> None:
        student.notes = "saved"
        db.commit()

    for save, heard in ((in_a_savepoint_only, []), (committed, ["enrollments", "students"])):
        monkeypatch.setattr(service, "archive_student", fail_after(save))
        assert env.rpc("admin", "StudentService.archive_student", env.ids.student).status_code == 500
        assert _heard(env, "teacher", mark) == heard


def test_a_saved_write_whose_answer_is_lost_is_told(env, monkeypatch) -> None:  # noqa: F811
    mark = _ask(env, "teacher")["mark"]

    def refuse(*_args, **_kwargs):
        raise ValueError("cannot be encoded")

    monkeypatch.setattr(server_app, "wire_encode", refuse)
    response = env.rpc("admin", UPDATE, env.ids.student, notes="Saved")
    assert response.json()["error"] == {"type": "WRITE_RESULT_LOST"}
    assert _heard(env, "teacher", mark) == STUDENTS


def test_a_read_and_a_write_with_nothing_to_store_are_not_told(env) -> None:  # noqa: F811
    """Two open profiles would otherwise make each other reload for ever."""
    profile = "EmployeeService.get_current_employee"
    mark = _ask(env, "manager")["mark"]
    env.result("teacher", profile)  # creates the profile of an old account
    assert _heard(env, "manager", mark) == ["employees"]
    mark = _ask(env, "manager")["mark"]
    env.result("teacher", profile)
    env.result("teacher", "StudentService.get_student", env.ids.student)
    assert _heard(env, "manager", mark) == []


# --- Marks --------------------------------------------------------------------------


def test_areas_add_up_until_the_client_asks_and_are_told_once() -> None:
    log = ChangeLog()
    start = log.mark
    log.record({DataArea.STUDENTS}, "a")
    log.record({DataArea.FINANCE, DataArea.STUDENTS}, "b")
    log.record({DataArea.CLASSES}, "c")
    mark, areas = log.since(start, "c")
    assert areas == {DataArea.STUDENTS, DataArea.FINANCE}
    assert log.since(start, "a") == (mark, {DataArea.STUDENTS, DataArea.FINANCE, DataArea.CLASSES})
    assert log.since(mark, "c") == (mark, frozenset())


def test_a_mark_older_than_the_list_means_everything() -> None:
    log = ChangeLog(kept=3)
    marks = [log.mark]
    for _ in range(5):
        log.record({DataArea.TEACHERS}, "a")
        marks.append(log.mark)
    # Two changes are forgotten: a client that knows them misses nothing.
    assert [log.since(mark, "b")[1] for mark in marks] == [
        None, None, *[{DataArea.TEACHERS}] * 3, frozenset(),
    ]
    assert log.since(marks[0], "a") == (log.mark, None)


def test_a_mark_that_is_not_of_this_run_means_everything() -> None:
    log, restarted = ChangeLog(), ChangeLog()
    run = log.mark.partition(".")[0]
    for mark in (None, "", ".", "x", run, f"{run}.", f"{run}.-1", f"{run}.1", f"{run}.x",
                 f"{run}.٠", f"{run}." + "0" * 5000, restarted.mark):
        assert log.since(mark, "a") == (log.mark, None), mark


def test_an_unknown_mark_is_answered_and_not_refused(env) -> None:  # noqa: F811
    for since in (None, "", "nonsense", "0" * 32 + ".0"):
        answer = _ask(env, "teacher", since)
        assert answer["all"] is True and answer["areas"] == []
        assert _heard(env, "teacher", answer["mark"]) == []


def test_the_access_log_keeps_everything_but_answered_questions() -> None:
    keep_change_requests_out_of_the_access_log()
    keep_change_requests_out_of_the_access_log()
    logger = logging.getLogger("uvicorn.access")
    assert len(logger.filters) == 1

    def is_logged(path: str, status: int) -> bool:
        return bool(logger.filter(logger.makeRecord(
            logger.name, logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d',
            ("10.0.0.1:5", "GET", path, "1.1", status), None,
        )))

    assert not is_logged(CHANGES + "?since=x.1", 200)
    assert is_logged(CHANGES, 401) and is_logged("/api/v1/rpc", 200)
