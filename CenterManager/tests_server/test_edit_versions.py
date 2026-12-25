"""D-017: an edit based on data that somebody has changed since is refused."""

from __future__ import annotations

import hashlib
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from decimal import Decimal

import pytest
from sqlalchemy import text

from centermanager.client.auth import AuthClient
from centermanager.client.backend import RemoteBackend
from centermanager.client.transport import HTTPTransport, RemoteHTTPError
from centermanager.core.based_on import RowVersion, based_on
from centermanager.core.current_user import set_current_user
from centermanager.database.base import Base
from centermanager.events.dispatcher import EventDispatcher
from centermanager.events.student_events import StudentUpdated
from centermanager.models.attendance import Attendance
from centermanager.models.student import Student
from centermanager.models.user import User
from centermanager.services.exceptions import ConcurrentModificationError
from centermanager.services.income_service import IncomeValidationError
from centermanager.services.permission_service import RoleLifecycleError
from centermanager.wire import decode, decode_exception, encode
from centermanager_server.rpc.registry import EDITED_TABLES
from test_concurrent_admin import _while_held
from test_remote_backend import MemoryTokenStore
from test_rpc_reads import PASSWORD
from test_rpc_writes import WRITE_CASES, env, write_env  # noqa: F401 (fixtures)

ROUNDS = 10
CONFIRM = "FinancialSettlementService.confirm"
DRAFT = "FinancialSettlementService.save_draft"
SETTINGS_ROW = 1


@dataclass(frozen=True)
class Edit:
    """How a form reads its rows, and two people's different edits of them."""

    read: Callable  # (read, ids) -> rows; read(name, *args) calls the server
    first: Callable  # (ids) -> (args, kwargs)
    second: Callable
    # The edited rows in the method's answer.
    answer: Callable = lambda result: [result]


def _texts(id_name: str, field: str) -> dict:
    return {
        "first": lambda i: ((getattr(i, id_name),), {field: "First"}),
        "second": lambda i: ((getattr(i, id_name),), {field: "Second"}),
    }


def _one(rows, row_id: int) -> list:
    return [row for row in rows if row.id == row_id]


def _settings(values: dict) -> list:
    if values["updated_at"] is None:
        return []
    return [RowVersion("center_settings", SETTINGS_ROW, values["updated_at"])]


def _draft(preview: dict) -> list:
    if preview["id"] is None:
        return []
    return [RowVersion("financial_settlements", preview["id"], preview["updated_at"])]


def _sheet(status: str) -> Callable:
    return lambda i: ((), {"session_id": i.second_session, "attendance_rows": {
        student: {"status": status} for student in i.second_roster
    }})


def _hours(start: int) -> dict:
    return {"start_time": time(start), "end_time": time(12), "work_type": "WORK"}


def _rule(start: int) -> Callable:
    return lambda i: ((i.rule,), {
        "day_of_week": 1, "start_time": time(start), "end_time": time(12),
        "effective_from": i.past_week,
    })


_ACCOUNT = lambda read, i: [read("PermissionService.get_user", i.target_user)]  # noqa: E731
_ATTENDANCE = lambda read, i: read(  # noqa: E731
    "AttendanceService.get_attendance_for_session", i.second_session
)

EDITS = {
    "StudentService.update_student": Edit(
        lambda read, i: [read("StudentService.get_student", i.student)], **_texts("student", "notes")
    ),
    "ParentService.update_parent": Edit(
        lambda read, i: _one(read("ParentService.get_parents_for_student", i.student), i.parent),
        **_texts("parent", "notes"),
    ),
    "AssessmentService.update_assessment": Edit(
        lambda read, i: [read("AssessmentService.get_assessment", i.assessment)],
        **_texts("assessment", "strengths"),
    ),
    "StudentNoteService.update_note": Edit(
        lambda read, i: [read("StudentNoteService.get_note_by_id", i.note)],
        **_texts("note", "content"),
    ),
    "ClassService.update_class": Edit(
        lambda read, i: [read("ClassService.get_class", i.class_)], **_texts("class_", "course")
    ),
    "SessionService.update_session": Edit(
        lambda read, i: [read("SessionService.get_session", i.due_session)],
        **_texts("due_session", "title"),
    ),
    "SessionNoteService.update_note": Edit(
        lambda read, i: [read("SessionNoteService.get_note", i.session)],
        **_texts("session", "homework"),
    ),
    "StudentHighlightService.update_highlight": Edit(
        lambda read, i: _one(
            read("StudentHighlightService.get_highlights_for_session", i.session), i.highlight
        ),
        **_texts("highlight", "title"),
    ),
    "AttendanceService.save_session_attendance": Edit(
        _ATTENDANCE, _sheet("Late"), _sheet("Absent"), answer=list
    ),
    "AttendanceService.batch_update_attendance": Edit(
        _ATTENDANCE,
        lambda i: ((i.second_session, {i.student: "Late"}), {}),
        lambda i: ((i.second_session, {i.student: "Absent"}), {}),
        answer=list,
    ),
    "IncomeService.update_income": Edit(
        lambda read, i: [read("IncomeService.get_income", i.income)], **_texts("income", "note")
    ),
    "ExpenseService.update_expense": Edit(
        lambda read, i: [read("ExpenseService.get_expense", i.expense)], **_texts("expense", "note")
    ),
    "FinancialSettlementService.save_draft": Edit(
        lambda read, i: _draft(
            read("FinancialSettlementService.get_preview", target_date=i.lesson_day)
        ),
        lambda i: ((), {"target_date": i.lesson_day, "opening_cash": Decimal("1000")}),
        lambda i: ((), {"target_date": i.lesson_day, "opening_cash": Decimal("2000")}),
    ),
    "TeacherService.update_teacher": Edit(
        lambda read, i: [read("TeacherService.get_teacher", i.teacher)],
        **_texts("teacher", "address"),
    ),
    "EmployeeService.update_employee": Edit(
        lambda read, i: [read("EmployeeService.get_employee", i.employee)],
        **_texts("employee", "position"),
    ),
    "EmployeeWorkingTimeService.update_booking": Edit(
        lambda read, i: _one(
            read("EmployeeWorkingTimeService.list_entries", i.employee), i.entry
        ),
        lambda i: ((i.entry,), {"work_date": i.worked_day, **_hours(9)}),
        lambda i: ((i.entry,), {"work_date": i.worked_day, **_hours(10)}),
    ),
    "EmployeeScheduleService.update_rule": Edit(
        lambda read, i: _one(read("EmployeeScheduleService.list_rules", i.employee), i.rule),
        _rule(9), _rule(10),
    ),
    "EmployeeWorkRegistrationService.update": Edit(
        lambda read, i: list(read(
            "EmployeeWorkRegistrationService.list_for_employee", i.draft_employee, i.next_week
        ).blocks),
        lambda i: ((i.draft_block,), {"work_date": i.next_week, **_hours(9)}),
        lambda i: ((i.draft_block,), {"work_date": i.next_week, **_hours(10)}),
        answer=lambda registration: list(registration.blocks),
    ),
    "PermissionService.update_user": Edit(_ACCOUNT, **_texts("target_user", "full_name")),
    "PermissionService.update_user_role": Edit(
        _ACCOUNT,
        lambda i: ((i.target_user, "teacher"), {}),
        lambda i: ((i.target_user, "finance"), {}),
    ),
    # Only the permissions differ, so the row of the role itself is not written.
    "PermissionService.update_role": Edit(
        lambda read, i: [read("PermissionService.get_role", i.custom_role)],
        lambda i: ((i.custom_role, "Custom", None, ["student.view"]), {}),
        lambda i: ((i.custom_role, "Custom", None, ["class.view"]), {}),
    ),
    "CenterSettingsService.save": Edit(
        lambda read, i: _settings(read("CenterSettingsService.load")),
        lambda i: (({"phone": "0901"},), {}),
        lambda i: (({"phone": "0902"},), {}),
        answer=_settings,
    ),
}
# Their forms open on nothing until somebody has saved once.
_STARTED_EMPTY = {
    "AttendanceService.save_session_attendance": _sheet("Present"),
    "AttendanceService.batch_update_attendance": _sheet("Present"),
    "FinancialSettlementService.save_draft": lambda i: ((), {"target_date": i.lesson_day}),
    "CenterSettingsService.save": lambda i: (({"phone": "0900"},), {}),
}
_FIRST_SAVE = sorted(_STARTED_EMPTY.keys() - {"AttendanceService.batch_update_attendance"})


def _versions(rows) -> list[dict]:
    """What the desktop sends for the rows its form shows."""
    return [
        {
            "type": row.table if isinstance(row, RowVersion) else row.__tablename__,
            "id": row.id, "updated_at": row.updated_at.isoformat(),
        }
        for row in rows
    ]


def _moments(rows) -> dict:
    return {row.id: row.updated_at for row in rows}


def _save(env, name: str, call: tuple, rows=None, *, username: str = "admin"):  # noqa: F811
    service, method = name.split(".")
    body = {"service": service, "method": method,
            "args": encode(call[0]), "kwargs": encode(call[1])}
    if rows is not None:
        body["based_on"] = _versions(rows)
    return env.client.post(
        "/api/v1/rpc", json=body, headers={"Authorization": f"Bearer {env.token(username)}"}
    )


def _open(env, name: str) -> list:  # noqa: F811
    return EDITS[name].read(lambda *args, **kwargs: env.result("admin", *args, **kwargs), env.ids)


def _result(response):
    assert response.status_code == 200, response.text
    return decode(response.json()["result"])


def _assert_conflict(response) -> None:
    assert response.status_code == 409, response.text
    assert set(response.json()) == {"error", "request_id"}  # no result and no events
    assert type(decode_exception(response.json()["error"])) is ConcurrentModificationError


def _start(env, name: str) -> None:  # noqa: F811
    """Give the form a row to show."""
    if name in _STARTED_EMPTY:
        creator = name.replace("batch_update", "save_session")
        _result(_save(env, creator, _STARTED_EMPTY[name](env.ids), _open(env, name)))


def _empty(env, name: str) -> None:  # noqa: F811
    """Go back to before the first save."""
    with env.remote.engine.begin() as connection:
        connection.execute(text(f"DELETE FROM {EDITED_TABLES[name]}"))


# --- The table -------------------------------------------------------------------


# How the names of the writes begin that add or remove a row or move it to another
# state. Their services check that state themselves.
_NO_EDIT = {
    "accept", "activate", "add", "archive", "assign", "cancel", "check", "close", "complete",
    "configure", "create", "credit", "deactivate", "delete", "enroll", "freeze", "import", "mark",
    "publish", "reconcile", "refund", "reimburse", "remove", "reopen", "reset", "restore",
    "resume", "seed", "submit", "transfer", "unassign", "unlock", "void", "withdraw",
}
_NO_EDIT_EITHER = {"PermissionService.set_user_active", "EmployeeService.get_current_employee"}


def test_every_edit_names_its_table_and_has_a_case_here() -> None:
    """A new write is an edit of a form, unless its name is known to say otherwise."""
    edits = {
        name for name in WRITE_CASES
        if name.split(".")[1].split("_")[0] not in _NO_EDIT and name not in _NO_EDIT_EITHER
    }
    assert edits == set(EDITED_TABLES) == {*EDITS, CONFIRM}
    assert set(EDITED_TABLES.values()) <= set(Base.metadata.tables)
    assert all("updated_at" in Base.metadata.tables[t].c for t in EDITED_TABLES.values())


# --- One after the other ------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(EDITS))
def test_an_edit_of_an_old_version_is_refused_and_writes_nothing(env, name: str) -> None:  # noqa: F811
    _start(env, name)
    edit, shown = EDITS[name], _open(env, name)
    assert shown
    saved = _result(_save(env, name, edit.first(env.ids), shown))
    before = env.remote.fingerprint()

    _assert_conflict(_save(env, name, edit.second(env.ids), shown, username="admin"))
    # Also when the old form happens to hold what is stored now.
    _assert_conflict(_save(env, name, edit.first(env.ids), shown))
    # No row changed: neither the data nor a timeline, an audit entry or a session.
    assert env.remote.fingerprint() == before

    # The answer carries the new version, so an open form can save again and again.
    answer = edit.answer(saved)
    assert _moments(answer) != _moments(shown)
    # The moments, because the same one can be written with another time zone.
    assert _moments(answer).items() <= _moments(_open(env, name)).items()
    again = _result(_save(env, name, edit.second(env.ids), answer))
    _result(_save(env, name, edit.first(env.ids), edit.answer(again)))


@pytest.mark.parametrize("name", sorted(EDITS))
def test_an_edit_without_a_version_is_refused(env, name: str) -> None:  # noqa: F811
    _start(env, name)
    before = env.remote.fingerprint()
    response = _save(env, name, EDITS[name].first(env.ids))
    assert response.status_code == 422
    assert response.json()["error"] == {"type": "INVALID_ARGUMENTS"}
    assert env.remote.fingerprint() == before


@pytest.mark.parametrize("name", _FIRST_SAVE)
def test_a_form_opened_before_the_first_save_does_not_overwrite_it(env, name: str) -> None:  # noqa: F811
    edit = EDITS[name]
    _empty(env, name)
    assert _open(env, name) == []
    saved = _result(_save(env, name, edit.first(env.ids), []))
    before = env.remote.fingerprint()
    _assert_conflict(_save(env, name, edit.second(env.ids), []))
    assert env.remote.fingerprint() == before
    _result(_save(env, name, edit.second(env.ids), edit.answer(saved)))


@pytest.mark.parametrize("value", ["Late", "Present"])
def test_one_row_added_or_changed_refuses_the_whole_sheet(env, value: str) -> None:  # noqa: F811
    """Also if the other person entered the same as this sheet."""
    name = "AttendanceService.save_session_attendance"
    batch = name.replace("save_session", "batch_update")
    sheet = _sheet("Present")(env.ids)
    _empty(env, name)
    assert len(env.ids.second_roster) > 1

    _result(_save(env, batch, ((env.ids.second_session, {env.ids.student: value}), {}), []))  # added
    before = env.remote.fingerprint()
    _assert_conflict(_save(env, name, sheet, []))
    assert env.remote.fingerprint() == before

    _result(_save(env, name, sheet, _open(env, name)))
    shown = _open(env, name)
    _result(_save(
        env, batch, ((env.ids.second_session, {env.ids.student: "Excused"}), {}), shown
    ))
    before = env.remote.fingerprint()
    _assert_conflict(_save(env, name, sheet, shown))  # changed
    _assert_conflict(_save(env, name, sheet, shown[1:]))  # one not named
    assert env.remote.fingerprint() == before


def test_a_row_deleted_since_is_a_conflict(env) -> None:  # noqa: F811
    sheet = "AttendanceService.save_session_attendance"
    _start(env, sheet)
    shown = _open(env, sheet)
    with env.remote.factory.begin() as db:
        db.delete(db.get(Attendance, shown[0].id))
    _assert_conflict(_save(env, sheet, _sheet("Late")(env.ids), shown))

    note = _open(env, "StudentNoteService.update_note")
    env.result("admin", "StudentNoteService.delete_note", env.ids.note)
    _assert_conflict(_save(
        env, "StudentNoteService.update_note", ((env.ids.note,), {"content": "x"}), note
    ))


def test_another_kind_of_change_also_makes_a_form_outdated(env) -> None:  # noqa: F811
    shown = _open(env, "StudentService.update_student")
    env.result("admin", "StudentService.archive_student", env.ids.student)
    _assert_conflict(_save(
        env, "StudentService.update_student", ((env.ids.student,), {"notes": "x"}), shown
    ))


def test_a_rule_broken_by_the_other_change_is_told_as_a_conflict(env) -> None:  # noqa: F811
    name = "IncomeService.update_income"
    shown = _open(env, name)
    env.result("admin", "IncomeService.void_income", env.ids.income, "Entered twice")
    _assert_conflict(_save(env, name, EDITS[name].first(env.ids), shown))
    # A form that shows the voided income breaks the rule itself.
    refused = _save(env, name, EDITS[name].first(env.ids), _open(env, name))
    assert refused.status_code == 422
    assert type(decode_exception(refused.json()["error"])) is IncomeValidationError


# --- Closing a period --------------------------------------------------------------


def _closing(ids, opening: int = 5000) -> tuple:
    return (), {"target_date": ids.lesson_day, "opening_cash": Decimal(opening),
                "actual_closing_cash": Decimal("1"), "actual_closing_bank": Decimal("1"),
                "comment": "Counted by the second"}


def _settlement(env) -> tuple:  # noqa: F811
    preview = env.result(
        "admin", "FinancialSettlementService.get_preview", target_date=env.ids.lesson_day
    )
    return preview["status"], preview["opening_cash"], preview["comment"]


def test_an_old_form_cannot_close_the_period_over_a_newer_draft(env) -> None:  # noqa: F811
    _start(env, DRAFT)
    shown = _open(env, DRAFT)
    args, kwargs = EDITS[DRAFT].first(env.ids)
    draft = _result(_save(env, DRAFT, (args, {**kwargs, "comment": "By the first"}), shown))
    before = env.remote.fingerprint()

    _assert_conflict(_save(env, CONFIRM, _closing(env.ids), shown))
    _assert_conflict(_save(env, CONFIRM, _closing(env.ids), []))
    assert _save(env, CONFIRM, _closing(env.ids)).status_code == 422
    assert env.remote.fingerprint() == before
    assert _settlement(env) == ("DRAFT", Decimal("1000"), "By the first")
    # The period is open: its entries can still be changed.
    income = "IncomeService.update_income"
    _result(_save(env, income, EDITS[income].first(env.ids), _open(env, income)))

    _result(_save(env, CONFIRM, _closing(env.ids), [draft]))
    assert _settlement(env) == ("CONFIRMED", Decimal("5000"), "Counted by the second")
    # Now the draft is the old form.
    _assert_conflict(_save(env, DRAFT, EDITS[DRAFT].second(env.ids), [draft]))


def test_a_period_without_a_draft_is_closed_once(env) -> None:  # noqa: F811
    _empty(env, DRAFT)
    _result(_save(env, CONFIRM, _closing(env.ids), []))
    before = env.remote.fingerprint()
    # The form names no row, so the rule of the service is what refuses it.
    for name, call in (
        (CONFIRM, _closing(env.ids, 6000)), (DRAFT, EDITS[DRAFT].second(env.ids)),
    ):
        refused = _save(env, name, call, [])
        assert refused.status_code == 422
        assert "immutable" in str(decode_exception(refused.json()["error"]))
    assert env.remote.fingerprint() == before
    assert _settlement(env)[1] == Decimal("5000")


@pytest.mark.parametrize("other", [CONFIRM, DRAFT])
def test_closing_and_another_change_at_the_same_moment(env, other: str) -> None:  # noqa: F811
    env.token("admin")
    calls = [(CONFIRM, _closing(env.ids)), (
        other, _closing(env.ids, 6000) if other == CONFIRM else EDITS[DRAFT].first(env.ids)
    )]
    for _ in range(ROUNDS):
        env.remote.restore()
        _start(env, DRAFT)
        shown = _open(env, DRAFT)
        responses = _at_once(*(
            lambda name=name, call=call: _save(env, name, call, shown) for name, call in calls
        ))
        assert Counter(r.status_code for r in responses) == {200: 1, 409: 1}, [
            r.text for r in responses
        ]


# --- Accounts and roles -----------------------------------------------------------


def test_signing_in_does_not_make_an_account_form_outdated(env) -> None:  # noqa: F811
    limiter = env.client.app.state.login_rate_limiter

    def sign_in(password: str) -> int:
        limiter._by_ip.clear()
        limiter._by_username.clear()
        return env.client.post("/api/v1/auth/login", json={
            "username": "target", "password": password, "client_version": "1.2.0",
        }).status_code

    def account() -> User:
        with env.remote.factory() as db:
            return db.get(User, env.ids.target_user)

    # An old hash is replaced while signing in, which is no edit either.
    with env.remote.factory.begin() as db:
        db.get(User, env.ids.target_user).password_hash = hashlib.sha256(
            PASSWORD.encode()
        ).hexdigest()

    shown = _open(env, "PermissionService.update_user")
    assert [sign_in("wrong"), sign_in(PASSWORD), sign_in("wrong")] == [401, 200, 401]
    seen = account()
    assert seen.last_login is not None and seen.login_attempts == 1
    assert seen.password_hash.startswith("$2b$")
    assert seen.updated_at == shown[0].updated_at
    saved = _result(_save(
        env, "PermissionService.update_user", ((env.ids.target_user,), {"full_name": "New"}), shown
    ))
    assert saved.updated_at > shown[0].updated_at
    # Deactivating is an edit of what the form shows.
    env.result("admin", "PermissionService.set_user_active", env.ids.target_user, False)
    assert account().updated_at > saved.updated_at


def test_a_role_changes_its_version_only_if_something_changed(env) -> None:  # noqa: F811
    name = "PermissionService.update_role"
    [before] = _open(env, name)
    same = _result(_save(env, name, (
        (env.ids.custom_role, before.display_name, before.description,
         sorted(before.permission_names)), {},
    ), [before]))
    assert same.updated_at == before.updated_at

    [system] = [role for role in env.result("admin", "PermissionService.get_all_roles")
                if role.name == "teacher"]
    refused = _save(env, name, ((system.id, "Teacher", None, []), {}), [system])
    assert type(decode_exception(refused.json()["error"])) is RoleLifecycleError


# --- At the same moment -----------------------------------------------------------


def _at_once(*calls: Callable) -> list:
    start = threading.Barrier(len(calls), timeout=20)
    responses = []

    def run(call) -> None:
        start.wait()
        responses.append(call())

    threads = [threading.Thread(target=run, args=(call,)) for call in calls]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return responses


def _both_at_once(env, name: str, shown: list) -> list:  # noqa: F811
    return _at_once(*(
        lambda call=call: _save(env, name, call(env.ids), shown)
        for call in (EDITS[name].first, EDITS[name].second)
    ))


@pytest.mark.parametrize("name", sorted(EDITS))
def test_of_two_edits_at_the_same_moment_exactly_one_is_saved(env, name: str) -> None:  # noqa: F811
    env.token("admin")
    for _ in range(ROUNDS):
        env.remote.restore()  # or one of them would find its text already stored
        _start(env, name)
        responses = _both_at_once(env, name, _open(env, name))
        assert Counter(r.status_code for r in responses) == {200: 1, 409: 1}, [
            r.text for r in responses
        ]


@pytest.mark.parametrize("name", _FIRST_SAVE)
def test_of_two_first_saves_at_the_same_moment_exactly_one_is_saved(env, name: str) -> None:  # noqa: F811
    env.token("admin")
    for _ in range(ROUNDS):
        _empty(env, name)
        assert _open(env, name) == []
        responses = _both_at_once(env, name, [])
        assert Counter(r.status_code for r in responses) == {200: 1, 409: 1}


def test_an_edit_waits_for_the_one_in_progress_and_is_then_refused(env, monkeypatch) -> None:  # noqa: F811
    name = "StudentService.update_student"
    env.token("admin")
    shown = _open(env, name)
    monkeypatch.setattr(env, "factory", env.remote.factory)

    def edit(db) -> None:
        db.get(Student, env.ids.student).notes = "First"

    _assert_conflict(_while_held(
        env, edit, lambda: _save(env, name, EDITS[name].second(env.ids), shown)
    ))
    with env.remote.factory() as db:
        assert db.get(Student, env.ids.student).notes == "First"


def test_what_follows_the_saved_edit_is_not_refused(env, monkeypatch) -> None:  # noqa: F811
    """The timeline is written in its own transaction, when the next edit may be saved."""
    name = "StudentService.update_student"
    shown = _open(env, name)
    service = env.client.app.state.rpc_registry._services["StudentService"]
    log_event = service._timeline_service.log_event
    logged = []

    def after_another_edit(**event):
        with env.remote.engine.begin() as connection:
            connection.execute(
                text("UPDATE students SET updated_at = updated_at + interval '1 hour'")
            )
        logged.append(log_event(**event))

    monkeypatch.setattr(service._timeline_service, "log_event", after_another_edit)
    _result(_save(env, name, EDITS[name].first(env.ids), shown))
    assert len(logged) == 1


# --- The request ------------------------------------------------------------------


def test_versions_that_would_not_be_checked_are_refused(env) -> None:  # noqa: F811
    [student] = _open(env, "StudentService.update_student")
    edit = EDITS["StudentService.update_student"].first(env.ids)
    before = env.remote.fingerprint()
    for name, call, rows in (
        # A method that edits no form, a row of another table, the same row twice.
        ("StudentService.archive_student", ((env.ids.student,), {}), [student]),
        ("StudentService.get_student", ((env.ids.student,), {}), [student]),
        ("StudentService.update_student", edit, _open(env, "ClassService.update_class")),
        ("StudentService.update_student", edit, [student, student]),
    ):
        response = _save(env, name, call, rows)
        assert response.status_code == 422, name
        assert response.json()["error"] == {"type": "INVALID_ARGUMENTS"}
    # Another row of the same table: the edited one is not named.
    other = env.result("admin", "StudentService.get_student", env.ids.archived_student)
    _assert_conflict(_save(env, "StudentService.update_student", edit, [other]))
    assert env.remote.fingerprint() == before


@pytest.mark.parametrize("stated", [
    "students", {}, [1], [{"type": "students", "id": 1}],
    [{"type": "students", "id": "1", "updated_at": "2026-01-01T00:00:00"}],
    [{"type": "students", "id": 1, "updated_at": "yesterday"}],
    [{"type": "students", "id": 1, "updated_at": "2026-01-01T00:00:00", "more": 1}],
    [{"type": "students", "id": 1, "updated_at": "2026-01-01T00:00:00"}] * 1001,
])
def test_malformed_versions_are_an_invalid_request(env, stated) -> None:  # noqa: F811
    response = env.client.post(
        "/api/v1/rpc", headers={"Authorization": f"Bearer {env.token('admin')}"},
        json={"service": "StudentService", "method": "update_student",
              "args": encode((env.ids.student,)), "kwargs": {"notes": "x"}, "based_on": stated},
    )
    assert response.status_code == 422
    assert response.json()["error"] == {"type": "INVALID_RPC_REQUEST"}


def test_permission_is_checked_before_the_version(env) -> None:  # noqa: F811
    shown = _open(env, "StudentService.update_student")
    call = EDITS["StudentService.update_student"].first(env.ids)
    _result(_save(env, "StudentService.update_student", call, shown))
    refused = _save(env, "StudentService.update_student", call, shown, username="finance")
    assert refused.status_code == 403


# --- From the desktop's proxies ------------------------------------------------------


@pytest.fixture
def desktop(env):  # noqa: F811
    env.client.app.state.login_rate_limiter._by_ip.clear()
    env.client.app.state.login_rate_limiter._by_username.clear()
    transport = HTTPTransport("http://localhost", "1.2.0", client=env.client)
    events = EventDispatcher()
    backend = RemoteBackend(
        AuthClient(transport, MemoryTokenStore()), "1.2.0", event_dispatcher=events
    )
    backend.login("admin", PASSWORD)
    yield backend, events
    set_current_user(None)


@pytest.mark.parametrize("name", sorted(EDITS))
def test_a_form_states_its_rows_with_based_on(env, desktop, name: str) -> None:  # noqa: F811
    """With the rows exactly as the desktop's proxies return them."""
    _start(env, name)
    backend, _ = desktop
    edit = EDITS[name]

    def call(name_: str, *args, **kwargs):
        service, method = name_.split(".")
        return getattr(backend.service(service), method)(*args, **kwargs)

    shown = edit.read(call, env.ids)
    args, kwargs = edit.first(env.ids)
    with based_on(*shown):
        saved = call(name, *args, **kwargs)
    args, kwargs = edit.second(env.ids)
    with pytest.raises(ConcurrentModificationError, match="người khác thay đổi"):
        with based_on(*shown):
            call(name, *args, **kwargs)
    with based_on(*edit.answer(saved)):
        call(name, *args, **kwargs)
    # A form that forgets the block is refused, so its first test shows the mistake.
    with pytest.raises(RemoteHTTPError) as refused:
        call(name, *args, **kwargs)
    assert refused.value.status_code == 422


def test_listeners_of_the_event_are_not_part_of_the_edit(env, desktop) -> None:  # noqa: F811
    """They run inside the block; their own writes must not carry its versions."""
    backend, events = desktop
    students = backend.service("StudentService")
    notes = backend.service("StudentNoteService")
    seen = []
    events.register(StudentUpdated, lambda event: seen.append(
        notes.create_note(event.student_id, "General", "By a listener")
    ))
    with based_on(students.get_student(env.ids.student)):
        students.update_student(env.ids.student, notes="x")
    assert len(seen) == 1
