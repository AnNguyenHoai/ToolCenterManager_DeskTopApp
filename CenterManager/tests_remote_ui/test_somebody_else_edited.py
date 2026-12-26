"""TECH-109b: a form that shows an old version is not saved and keeps its content.

Every form that edits is opened, somebody else saves the same data, and only then
the user presses save (D-017).
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass
from datetime import time
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from centermanager.ui.employee_workspace.employee_schedule_widget import ScheduleRuleDialog
from centermanager.ui.employee_workspace.employee_work_registration_widget import (
    WorkRegistrationDialog,
)
from centermanager.ui.employee_workspace.employee_working_time_widget import (
    WorkingTimeBookingDialog,
)
from centermanager.ui.unsaved_line import RELOAD_LABEL, UnsavedLine
from centermanager.wire import encode
from centermanager_server.rpc.registry import EDITED_TABLES
from stated_versions import current_versions
from test_rpc_reads import PASSWORD
from test_unsaved_line import FORMS, UI, _content, _dispose, _lines, _press_dialog_save

OTHER = "By somebody else"
CONFLICT = "dữ liệu đã được người khác thay đổi."
# The server offers these edits, but no screen of the application does.
WITHOUT_FORM = {
    "StudentHighlightService.update_highlight", "AttendanceService.batch_update_attendance",
    "PermissionService.update_user_role",
}


@dataclass(frozen=True)
class Edit:
    open: Callable  # (broken, use): calls use(form) while the form is open
    fill: Callable
    save: Callable
    method: str
    others: Callable  # (ids, form) -> (args, kwargs) of what somebody else saves
    action: str = "Chưa lưu"
    asked: tuple[str, ...] = ()
    username: str = "admin"


def _known(name: str, others: Callable) -> Edit:
    """The form that the tests of a lost connection already open and fill."""
    form = FORMS[name]

    def open_(broken, use) -> None:
        dialog = form.open(broken)
        dialog.show()
        use(dialog)
        _dispose(dialog)

    return Edit(open_, form.fill, form.save, form.method, others, form.action, form.asked)


def _field(id_name: str, field: str) -> Callable:
    return lambda ids, _form: ((getattr(ids, id_name),), {field: OTHER})


def _entry(dialog_class, press: Callable, method: str, others: Callable, **kwargs) -> Edit:
    """A dialog of the Employee workspace, opened by the edit button of its screen."""
    def open_(broken, use) -> None:
        used = []

        def run(dialog) -> int:
            dialog.setResult(0)
            dialog.show()
            use(dialog)
            used.append(dialog)
            return dialog.result()

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(dialog_class, "exec", run)
            press(broken, patch)
        assert len(used) == 1

    return Edit(
        open_, lambda form: form.notes.setText("Entered text"), _press_dialog_save, method,
        others, **kwargs,
    )


def _edit_booking(broken, _patch) -> None:
    widget = broken.open_employee(broken.ids.employee, "Attendance")._working_time_widget
    widget.month.setDate(broken.ids.worked_day)
    widget.table.selectRow(next(
        row for row in range(widget.table.rowCount())
        if widget.table.item(row, 0).data(0x0100) == broken.ids.entry
    ))
    widget.edit.click()


def _edit_rule(broken, _patch) -> None:
    widget = broken.open_employee(broken.ids.employee, "Schedule")._schedule_widget
    widget.rules.selectRow(0)
    widget.edit_rule.click()


def _edit_own_registration(broken, patch) -> None:
    def add(dialog) -> int:
        dialog.start.setTime(time(8))
        dialog.end.setTime(time(11))
        dialog.accept()
        return dialog.result()

    widget = broken.open_page("employee", "registration")
    with patch.context() as adding:
        adding.setattr(WorkRegistrationDialog, "exec", add)
        widget.add.click()
    widget.table.selectRow(0)
    widget.edit.click()


def _edit_registration_of_an_employee(broken, _patch) -> None:
    page = broken.open_page("employee", "registrations")
    page.table.selectRow(next(
        row for row, item in enumerate(page._filtered_rows)
        if item.employee_id == broken.ids.draft_employee
    ))
    page.detail_btn.click()
    detail = broken.window.employee_workspace.registration_detail_page
    detail.table.selectRow(0)
    detail.edit_btn.click()


def _hours(start: int, end: int) -> dict:
    return {"start_time": time(start), "end_time": time(end), "notes": OTHER}


def _others_block(_ids, form) -> tuple:
    return (form.entry.id,), {
        "work_date": form.entry.work_date, "work_type": "WORK", **_hours(9, 12),
    }


def _others_draft(ids, _form) -> tuple:
    return (), {"target_date": ids.lesson_day, "actual_closing_cash": Decimal("777"), "comment": OTHER}


def _others_sheet(ids, form) -> tuple:
    return (), {"session_id": ids.session, "attendance_rows": {
        student.id: {"status": "Late", "arrival_time": None, "teacher_note": OTHER}
        for student in form.attendance_widget._students
    }}


EDITS = {
    "student": _known("edit student", _field("student", "full_name")),
    "parent": _known("edit parent", _field("parent", "name")),
    "assessment": _known("edit assessment", _field("assessment", "strengths")),
    "note": _known("edit note", _field("note", "content")),
    "class": _known("edit class", _field("target_class", "course")),
    "session": _known("edit session", _field("second_session", "title")),
    "teaching note": _known("teaching note", _field("session", "homework")),
    "attendance": _known("attendance", _others_sheet),
    "income": _known("edit income", _field("income", "note")),
    "expense": _known("edit expense", _field("expense", "note")),
    "settlement draft": _known("settlement draft", _others_draft),
    "confirm settlement": _known("confirm settlement", _others_draft),
    "teacher": _known("edit teacher", _field("teacher", "full_name")),
    "employee profile": _known("employee profile", _field("employee", "position")),
    "user": _known("edit user", _field("target_user", "full_name")),
    "role": _known(
        "edit role", lambda ids, _form: ((ids.custom_role, OTHER, None, ["student.view"]), {})
    ),
    "center settings": _known(
        "center settings", lambda _ids, _form: (({"center_name": OTHER},), {})
    ),
    "working time": _entry(
        WorkingTimeBookingDialog, _edit_booking, "EmployeeWorkingTimeService.update_booking",
        _others_block,
    ),
    "schedule rule": _entry(
        ScheduleRuleDialog, _edit_rule, "EmployeeScheduleService.update_rule",
        lambda ids, _form: ((ids.rule,), {
            "day_of_week": 1, "effective_from": ids.past_week, **_hours(9, 12),
        }),
    ),
    "own registration": _entry(
        WorkRegistrationDialog, _edit_own_registration, "EmployeeWorkRegistrationService.update",
        _others_block, username="teacher",
    ),
    "registration of an employee": _entry(
        WorkRegistrationDialog, _edit_registration_of_an_employee,
        "EmployeeWorkRegistrationService.update", _others_block,
    ),
}
# These stay open after saving. Each entry changes the content once more.
SAVED_AGAIN = {
    "employee profile": lambda f: f.phone.setText("0966666666"),
    "center settings": lambda f: f.center_name_edit.setText("AnTech Kids 2"),
    "settlement draft": lambda f: f.comment_edit.setPlainText("Counted again"),
    "attendance": lambda f: f.attendance_widget._note_edits[0].setText("Left early"),
}


class _SomebodyElse:
    """Another computer, signed in to the same server."""

    def __init__(self, desktop, username: str) -> None:
        self._desktop, self._username = desktop, username

    def saves(self, method: str, call: tuple) -> None:
        client = self._desktop.client
        client.app.state.login_rate_limiter._by_ip.clear()
        signed_in = client.post("/api/v1/auth/login", json={
            "username": self._username, "password": PASSWORD, "client_version": "1.2.0",
        })
        service, name = method.split(".")
        response = client.post(
            "/api/v1/rpc",
            headers={"Authorization": f"Bearer {signed_in.json()['access_token']}"},
            json={"service": service, "method": name,
                  "args": encode(call[0]), "kwargs": encode(call[1]),
                  **current_versions(self._desktop.factory, method)},
        )
        assert response.status_code == 200, response.text


def _others_method(edit: Edit) -> str:
    # Somebody else saves a draft; closing the period would leave nothing to edit.
    return edit.method.replace(".confirm", ".save_draft")


def _shown_line(form) -> UnsavedLine:
    [line] = [item for item in form.findChildren(UnsavedLine) if item.isVisible()]
    return line


def _press(button) -> None:
    button.click()
    QApplication.processEvents()


def _attempt(broken, edit: Edit, form) -> None:
    broken.messages.clear()
    broken.calls.clear()
    broken.saved.clear()
    edit.save(form)
    QApplication.processEvents()


def _assert_refused(broken, edit: Edit, form, entered: list, stored: tuple) -> None:
    assert form.isVisible()
    line = _shown_line(form)
    assert line.text() == f"{edit.action}: {CONFLICT}"
    assert line.reload_button.isVisible() and line.reload_button.text() == RELOAD_LABEL
    assert [title for title, _text in broken.messages] == list(edit.asked), "no other message"
    # Reading the rows again right before saving would hide the change.
    assert broken.calls == [edit.method]
    assert broken.bands == [] and broken.unknown == []
    assert _content(form) == entered
    assert broken.database.fingerprint() == stored, "nothing was written"


@pytest.mark.parametrize(
    "broken, name", [(edit.username, name) for name, edit in EDITS.items()],
    indirect=["broken"], ids=list(EDITS),
)
def test_a_form_opened_before_the_change_of_somebody_else(broken, monkeypatch, name) -> None:
    edit = EDITS[name]
    broken.restore_connection()

    def use(form) -> None:
        call = edit.others(broken.ids, form)
        edit.fill(form)
        QApplication.processEvents()
        entered = _content(form)
        assert not any(OTHER in str(value) for value in entered) and _lines(form) == []
        _SomebodyElse(broken, edit.username).saves(_others_method(edit), call)
        stored = broken.database.fingerprint()

        for _ in range(2):  # pressing save again does not overwrite either
            _attempt(broken, edit, form)
            _assert_refused(broken, edit, form, entered, stored)
        reload = _shown_line(form).reload_button

        asked = []

        def answer(button) -> None:
            def question(_parent, title, text, *_args) -> QMessageBox.StandardButton:
                asked.append((title, text))
                return button
            monkeypatch.setattr(QMessageBox, "question", staticmethod(question))

        answer(QMessageBox.StandardButton.No)
        _press(reload)
        [(title, text)] = asked
        assert title == RELOAD_LABEL and "sẽ được thay" in text
        assert _content(form) == entered and _lines(form) == [f"{edit.action}: {CONFLICT}"]

        answer(QMessageBox.StandardButton.Yes)
        broken.lose_connection()
        _press(reload)
        assert _content(form) == entered, "nothing is lost for a version that was not loaded"
        assert _shown_line(form).text().startswith("Chưa tải được bản mới: mất kết nối")
        assert reload.isVisible()

        broken.restore_connection()
        _press(reload)
        assert _lines(form) == []
        assert any(OTHER in str(value) for value in _content(form)), "the new version is shown"
        assert _content(form) != entered

        edit.fill(form)
        _attempt(broken, edit, form)
        assert broken.saved == [edit.method] and _lines(form) == []

    edit.open(broken, use)


@pytest.mark.parametrize("name", SAVED_AGAIN)
def test_a_form_that_stays_open_is_saved_twice(broken, name) -> None:
    edit = EDITS[name]
    broken.restore_connection()

    def use(form) -> None:
        for fill in (edit.fill, SAVED_AGAIN[name], edit.fill):
            fill(form)
            _attempt(broken, edit, form)
            assert broken.saved == [edit.method] and _lines(form) == []
            assert broken.calls[0] == edit.method

    edit.open(broken, use)


def test_a_teaching_note_that_stays_open_is_saved_twice(broken) -> None:
    broken.restore_connection()

    def use(dialog) -> None:
        for page in ("Page 1", "Page 2", "Page 3"):
            broken.saved.clear()
            dialog.note_widget.homework_edit.setPlainText(page)
            assert dialog.note_widget.flush_pending()
            assert broken.saved == ["SessionNoteService.update_note"] and _lines(dialog) == []

    EDITS["teaching note"].open(broken, use)


def test_a_period_is_closed_right_after_its_draft_was_saved(broken) -> None:
    broken.restore_connection()

    def use(page) -> None:
        for name in ("settlement draft", "confirm settlement"):
            EDITS[name].fill(page)
            _attempt(broken, EDITS[name], page)
            assert broken.saved == [EDITS[name].method] and _lines(page) == []
        assert page.status_label.text() == "CONFIRMED"

    EDITS["settlement draft"].open(broken, use)


def test_reading_again_does_not_make_an_old_settlement_form_current(broken) -> None:
    """The page reads by itself, for example after another screen has saved something."""
    edit = EDITS["settlement draft"]
    broken.restore_connection()

    def use(page) -> None:
        edit.fill(page)
        entered = _content(page)
        _SomebodyElse(broken, "admin").saves(edit.method, _others_draft(broken.ids, page))
        stored = broken.database.fingerprint()
        _attempt(broken, edit, page)
        for _ in range(2):
            page.refresh()
            _attempt(broken, edit, page)
            _assert_refused(broken, edit, page, entered, stored)

    edit.open(broken, use)


def test_figures_kept_without_a_connection_are_still_the_old_version(broken) -> None:
    edit = EDITS["settlement draft"]

    def use(page) -> None:
        edit.fill(page)
        entered = _content(page)
        broken.lose_connection()
        _attempt(broken, edit, page)
        broken.restore_connection()
        _SomebodyElse(broken, "admin").saves(edit.method, _others_draft(broken.ids, page))
        stored = broken.database.fingerprint()
        _press(broken.window.connection_banner.retry_button)
        assert _content(page) == entered
        _attempt(broken, edit, page)
        _assert_refused(broken, edit, page, entered, stored)

    edit.open(broken, use)


def test_data_that_is_gone_keeps_the_content(broken) -> None:
    edit = EDITS["note"]
    broken.restore_connection()

    def use(form) -> None:
        edit.fill(form)
        entered = _content(form)
        _SomebodyElse(broken, "admin").saves(
            "StudentNoteService.delete_note", ((broken.ids.note,), {})
        )
        _attempt(broken, edit, form)
        assert _lines(form) == [f"Chưa lưu: {CONFLICT}"]
        _press(_shown_line(form).reload_button)
        assert _shown_line(form).text().startswith("Chưa tải được bản mới: ")
        assert _content(form) == entered

    edit.open(broken, use)


# --- No edit without its version ------------------------------------------------------


def test_every_edit_of_the_server_has_its_form_here() -> None:
    assert {edit.method for edit in EDITS.values()} | WITHOUT_FORM == set(EDITED_TABLES)


def _is_service(node: ast.expr) -> bool:
    name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")
    return name.endswith("service") or name in {"_rs", "s"}


def _edits_in(node: ast.AST, inside: bool = False):
    """Each call of an edit method in the source, and whether ``based_on`` is around it."""
    if isinstance(node, ast.With):
        inside = inside or any(
            isinstance(item.context_expr, ast.Call)
            and getattr(item.context_expr.func, "id", "") == "based_on"
            for item in node.items
        )
    if (
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
        and node.func.attr in {name.split(".")[1] for name in EDITED_TABLES}
        and _is_service(node.func.value)
    ):
        yield node.func.attr, node.lineno, inside
    for child in ast.iter_child_nodes(node):
        yield from _edits_in(child, inside)


def test_every_edit_in_the_screens_states_its_version() -> None:
    found = [
        (f"{path.name}:{line}", name, inside)
        for path in UI.rglob("*.py")
        for name, line, inside in _edits_in(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert [place for place, _name, inside in found if not inside] == []
    # The search sees every form; the two notes and the two registrations share a name.
    assert len(found) == len(EDITS)
    assert {name for _place, name, _inside in found} == {
        name.split(".")[1] for name in set(EDITED_TABLES) - WITHOUT_FORM
    }
