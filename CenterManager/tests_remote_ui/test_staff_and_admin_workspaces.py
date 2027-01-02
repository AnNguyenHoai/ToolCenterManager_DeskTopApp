"""TECH-107c: Teacher, Employee and Administration on the server, by role."""

from __future__ import annotations

import time
from collections import Counter
from datetime import timedelta

import pytest
from PySide6.QtCore import QEvent, QPoint
from PySide6.QtWidgets import QApplication, QPushButton, QTabWidget

from centermanager.core.clock import get_clock, reset_clock
from centermanager.models.audit_log import AuditLog
from centermanager.models.employee import Employee
from centermanager.models.employee_work_registration import (
    EmployeeWorkRegistration, EmployeeWorkRegistrationBlock,
)
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.ui.admin_workspace import role_list_page, user_list_page
from centermanager.ui.admin_workspace.role_form_dialog import RoleFormDialog
from centermanager.ui.admin_workspace.temporary_password_dialog import TemporaryPasswordDialog
from centermanager.ui.admin_workspace.user_form_dialog import UserFormDialog
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT
from centermanager.ui.employee_workspace.employee_work_registration_widget import (
    WorkRegistrationDialog,
)
from centermanager.ui.remote_main_window import LockedWorkspacePage
from centermanager.ui.teacher_workspace import teacher_list_page
from centermanager.ui.unsaved_line import UnsavedLine
from test_buttons_by_role import _menu
from test_finance_workspace import _Clicker
from test_rpc_writes import ROLES

MANAGEMENT = ("admin", "manager")
SELF_PAGES = ("profile", "attendance", "registration", "schedule")
ADMIN_PAGES = ("users", "roles", "audit", "settings")
HIDDEN_ADMIN_PAGES = ("operations", "backup", "git", "diagnostics")


def give_profile(desktop, username: str) -> int:
    """An employee record for a seeded role account, with a draft for next week."""
    ids = desktop.ids
    with desktop.factory.begin() as db:
        user = db.query(User).filter_by(username=username).one()
        employee = Employee(
            employee_code="EMP-90001", full_name=f"Own {username}", employment_status="ACTIVE",
            user_id=user.id,
        )
        db.add(employee)
        db.flush()
        period = db.query(EmployeeWorkRegistrationPeriod).filter_by(week_start=ids.next_week).one()
        registration = EmployeeWorkRegistration(
            employee_id=employee.id, period_id=period.id, status="DRAFT"
        )
        db.add(registration)
        db.flush()
        for day in (1, 2):
            start = get_clock().now().replace(hour=8, minute=0, second=0, microsecond=0).time()
            db.add(EmployeeWorkRegistrationBlock(
                registration_id=registration.id, work_date=ids.next_week + timedelta(days=day),
                start_time=start, end_time=start.replace(hour=11),
            ))
        return employee.id


def _open(desktop, workspace: str, page_id: str):
    page = desktop.open_page(workspace, page_id)
    QApplication.processEvents()
    return page


def _show_tab(tabs: QTabWidget, title: str):
    tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == title))
    QApplication.processEvents()
    return tabs.currentWidget()


def _schedule_tab(desktop, employee_id: int, title: str):
    page = desktop.open_employee(employee_id, "Schedule")
    widget = page._schedule_widget
    _show_tab(widget.view_tabs, title)
    for table in (widget.weekly, widget.rules, widget.exceptions):
        if table.rowCount():
            table.selectRow(0)
    return page


def _attendance_tab(desktop, employee_id: int):
    page = desktop.open_employee(employee_id, "Attendance")
    table = page._working_time_widget.table
    if table.rowCount():
        table.selectRow(0)
    QApplication.processEvents()  # the tab has just got its content
    return page


def _registration(desktop, employee_id: int, *, detail: bool):
    page = _open(desktop, "employee", "registrations")
    row = next(
        (n for n, item in enumerate(page._filtered_rows) if item.employee_id == employee_id), None
    )
    if row is None:  # Its last block was deleted.
        return page
    page.table.selectRow(row)
    if not detail:
        return page
    page.open_detail()
    shown = desktop.window.employee_workspace.registration_detail_page
    shown.table.selectRow(0)
    return shown


def _with_first_row(page):
    table = getattr(page, "data_table", None) or getattr(page, "table", None)
    if table is not None:
        table = getattr(table, "table", table)
        if table.rowCount():
            table.selectRow(0)
    return page


def _press_every_button(clicker, open_page) -> None:
    """Open the page again before each press: most of them change what is on it."""
    done: set[tuple[str, int]] = set()
    for _ in range(80):
        # Buttons replaced by the last press wait here until they are deleted.
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        page = open_page()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        seen: Counter[str] = Counter()
        for control in page.findChildren(QPushButton):
            if not (control.isVisible() and control.isEnabled()):
                continue
            seen[control.text()] += 1
            key = (control.text(), seen[control.text()])
            if key not in done:
                done.add(key)
                clicker.pressed.add(control.text())
                control.click()
                QApplication.processEvents()
                break
        else:
            return
    raise AssertionError(f"The page never came to an end: {sorted(done)}")


# staff_a holds every right to its own rows, which no seeded role has complete.
@pytest.mark.parametrize("role", (*ROLES, "staff_a"))
def test_no_offered_button_fails(desktop, monkeypatch, tmp_path, role) -> None:
    opened = desktop(role)
    if role in ROLES and role != "admin":
        give_profile(opened, role)
    clicker = _Clicker(
        opened, monkeypatch, tmp_path, (teacher_list_page, user_list_page, role_list_page)
    )
    window, ids = opened.window, opened.ids

    # --- Teacher
    if opened.backend.can_call("TeacherService.list_teachers"):
        _press_every_button(clicker, lambda: _open(opened, "teacher", "dashboard"))
        _press_every_button(clicker, lambda: opened.open_teacher(ids.teacher))
        page = _open(opened, "teacher", "teachers")
        page.data_table.context_menu_requested.emit(QPoint(), 0)
        _press_every_button(clicker, lambda: _with_first_row(_open(opened, "teacher", "teachers")))
        assert "TeacherFormDialog" in clicker.dialogs or role not in MANAGEMENT
    else:
        assert window.teacher_workspace.message == NOT_PERMITTED_TEXT

    # --- Employee
    if role in MANAGEMENT:
        for tab in ("Week", "Template", "Exceptions"):
            _press_every_button(clicker, lambda tab=tab: _schedule_tab(opened, ids.employee, tab))
        _press_every_button(clicker, lambda: _attendance_tab(opened, ids.employee))
        for tab in ("Overview", "Documents"):
            _press_every_button(
                clicker, lambda tab=tab: opened.open_employee(ids.employee, tab)
            )
        for person in (ids.submitted_employee, ids.draft_employee, ids.employee):
            _press_every_button(
                clicker, lambda person=person: _registration(opened, person, detail=True)
            )
            _press_every_button(
                clicker, lambda person=person: _registration(opened, person, detail=False)
            )
        _press_every_button(clicker, lambda: _with_first_row(_open(opened, "employee", "employees")))
        assert {"ScheduleRuleDialog", "ScheduleExceptionDialog", "WeeklyAssignmentDialog",
                "WorkingTimeBookingDialog"} <= clicker.dialogs
        assert {"Publish Entire Week", "Save Changes", "Accept", "Check in"} <= {
            text.replace("Check In", "Check in") for text in clicker.pressed
        }
    else:
        for page_id in SELF_PAGES:
            _press_every_button(
                clicker, lambda page_id=page_id: _with_first_row(_open(opened, "employee", page_id))
            )
        assert "LazyEmployeeProfileDialog" in clicker.dialogs
        registers = window.employee_workspace.capabilities.registration_self
        assert ("WorkRegistrationDialog" in clicker.dialogs) is registers

    # --- Administration
    if role == "admin":
        page = _open(opened, "admin", "users")
        other = [n for n, user in enumerate(page._filtered) if user.username != "admin"][0]
        for row in range(len(page._filtered)):  # the own account too
            page.data_table.row_double_clicked.emit(row)
        page.data_table.context_menu_requested.emit(QPoint(), other)
        page = _open(opened, "admin", "roles")
        for row in range(len(page._filtered)):
            page.data_table.row_double_clicked.emit(row)
        page.data_table.context_menu_requested.emit(QPoint(), 0)
        for page_id in ADMIN_PAGES:
            _press_every_button(clicker, lambda page_id=page_id: _open(opened, "admin", page_id))
        assert {"UserFormDialog", "RoleFormDialog", "TemporaryPasswordDialog"} <= clicker.dialogs
        assert "Save Settings" in clicker.pressed
    else:
        assert window.admin_workspace.message == NOT_PERMITTED_TEXT
        window._on_workspace_selected("admin")
        window._on_global_navigation("settings")
        assert window.central_stack.currentWidget() is not window.admin_workspace

    assert clicker.errors == []
    assert [item for item in clicker.answers if item[1] in (401, 403) or item[1] >= 500] == []
    assert not window.connection_banner.isVisible()


def test_every_workspace_is_open_to_the_administrator(desktop) -> None:
    window = desktop("admin").window
    for name in ("student", "teacher", "class", "finance", "employee", "admin"):
        shell = getattr(window, f"{name}_workspace")
        assert not isinstance(shell, LockedWorkspacePage)
        window._on_workspace_selected(name)
        assert window.central_stack.currentWidget() is shell


def test_administration_shows_only_what_the_server_has(desktop) -> None:
    opened = desktop("admin")
    window, shell = opened.window, opened.window.admin_workspace
    assert tuple(page["id"] for page in shell.nav._pages) == ADMIN_PAGES
    window._on_workspace_selected("admin")
    for page_id in HIDDEN_ADMIN_PAGES:
        shell.navigate_to(page_id)
        assert shell.content_stack.currentWidget() is shell.users_page
    assert shell.content_stack.count() == len(ADMIN_PAGES)
    window._on_global_navigation("settings")  # "Quản trị" in the menu
    assert shell.content_stack.currentWidget() is shell.users_page
    shell.nav._buttons[ADMIN_PAGES.index("settings")].click()
    settings = shell.content_stack.currentWidget()
    assert settings is shell.settings_page
    assert [settings.tab_widget.tabText(n) for n in range(settings.tab_widget.count())] == ["General"]
    assert settings.timezone_edit.isReadOnly()
    assert settings.timezone_edit.text() == "Asia/Ho_Chi_Minh"


def test_the_manager_reads_no_audit_log_on_the_desktop(desktop) -> None:
    opened = desktop("manager")
    assert opened.backend.can_call("AuditService.search_logs_page")
    assert opened.window.admin_workspace.message == NOT_PERMITTED_TEXT


# --- Calls -----------------------------------------------------------------------------


def _calls_of(opened, action) -> list[str]:
    opened.calls.clear()
    action()
    QApplication.processEvents()
    return list(opened.calls)


def test_opening_a_page_reads_each_thing_once(broken) -> None:
    broken.restore_connection()
    window = broken.window

    def read(action) -> list[str]:
        calls = _calls_of(broken, action)
        assert len(calls) == len(set(calls)) and len(calls) <= 10, calls
        return calls

    assert sorted(read(lambda: window._on_workspace_selected("teacher"))) == [
        "TeacherService.list_teachers", "TeacherTimelineService.get_recent_events",
    ]
    assert read(lambda: window.teacher_workspace.navigate_to("teachers")) == [
        "TeacherService.list_teachers"
    ]
    read(lambda: window.teacher_workspace._on_teacher_selected(broken.ids.teacher))
    assert read(window.teacher_workspace.detail_page.back_clicked.emit) == [
        "TeacherService.list_teachers"
    ]
    for _ in ("first", "again"):
        assert read(lambda: window._on_workspace_selected("employee")) == [
            "EmployeeService.list_visible_employees"
        ]
        read(lambda: window.employee_workspace.navigate_to("registrations"))
        read(lambda: window._on_workspace_selected("admin"))
        for page_id in ("roles", "audit"):
            assert len(read(lambda page_id=page_id: window.admin_workspace.navigate_to(page_id))) == 1
        assert read(lambda: window.admin_workspace.navigate_to("settings")) == [
            "CenterSettingsService.load", "BackupStatusService.get_status"
        ]
    # Closing the program or opening it loads none of these pages.
    assert "PermissionService.get_all_users" not in _calls_of(
        broken, lambda: window._on_workspace_selected("class")
    )


def test_an_own_page_reads_each_thing_once(desktop, monkeypatch) -> None:
    opened = desktop("staff_a")
    calls: list[str] = []
    send = opened.transport.request

    def request(method, path, **kwargs):
        body = kwargs.get("json") or {}
        calls.append(f"{body.get('service')}.{body.get('method')}")
        return send(method, path, **kwargs)

    monkeypatch.setattr(opened.transport, "request", request)
    for _ in ("first", "again"):
        for page_id in SELF_PAGES:
            opened.window._on_workspace_selected("employee")
            calls.clear()
            opened.window.employee_workspace.navigate_to(page_id)
            assert len(calls) == len(set(calls)) and len(calls) <= 10, (page_id, calls)


# --- Administration --------------------------------------------------------------------


@pytest.mark.skipif(not hasattr(time, "tzset"), reason="needs a settable time zone")
@pytest.mark.parametrize("zone", ("Pacific/Kiritimati", "America/New_York"))
def test_locked_follows_the_clock_of_the_center(desktop, monkeypatch, zone) -> None:
    first = desktop("admin")
    now = get_clock().now()  # what the server shows
    with first.factory.begin() as db:
        for username, until in (
            ("teacher", now + timedelta(minutes=10)), ("finance", now - timedelta(minutes=10)),
        ):
            db.query(User).filter_by(username=username).one().locked_until = until
    monkeypatch.setenv("TZ", zone)
    time.tzset()
    try:
        reset_clock()  # A computer in another zone, before the app asks the server.
        assert abs(get_clock().now() - now) > timedelta(hours=5)
        opened = desktop("admin")
        page = _open(opened, "admin", "users")
        shown = {row["username"]: row["status"] for row in page.data_table._data}
        assert (shown["teacher"], shown["finance"]) == ("Locked", "Active")
        page.status_filter.setCurrentIndex(page.status_filter.findData("locked"))
        assert [user.username for user in page._filtered] == ["staff_b", "teacher"]
    finally:
        monkeypatch.delenv("TZ")
        time.tzset()


def test_new_account_shows_its_password_once_with_a_copy_button(desktop, monkeypatch) -> None:
    opened = desktop("admin")
    page = _open(opened, "admin", "users")
    shown: list[str] = []

    def fill(dialog) -> int:
        dialog.username_edit.setText("newcomer")
        dialog.full_name_edit.setText("New Comer")
        dialog.role_combo.setCurrentIndex(dialog.role_combo.findData("teacher"))
        dialog.save_btn.click()
        return dialog.result()

    def read(dialog) -> int:
        dialog.copy_btn.click()
        shown.append(dialog.password_edit.text())
        return 0

    monkeypatch.setattr(UserFormDialog, "exec", fill)
    monkeypatch.setattr(TemporaryPasswordDialog, "exec", read)
    page.add_btn.click()
    row = next(n for n, user in enumerate(page._filtered) if user.username == "newcomer")
    assert QApplication.clipboard().text() == shown[0] != ""
    first = page._filtered[row]
    assert first.force_password_change

    _menu(monkeypatch, user_list_page, lambda: page._on_context_menu(QPoint(), row))[
        "Reset Password"].trigger()
    assert len(set(shown)) == 2 and QApplication.clipboard().text() == shown[1]
    # Nothing but the dialog shows it.
    assert all(password not in text for password in shown for _title, text in opened.messages)


def test_role_with_permissions_is_saved(desktop, monkeypatch) -> None:
    opened = desktop("admin")
    page = _open(opened, "admin", "roles")

    def create(dialog) -> int:
        dialog.name_edit.setText("assistant")
        dialog.display_name_edit.setText("Assistant")
        for name in ("student.view", "class.view"):
            dialog._permission_checks[name].setChecked(True)
        dialog.save_btn.click()
        return dialog.result()

    monkeypatch.setattr(RoleFormDialog, "exec", create)
    page.add_btn.click()
    row = next(n for n, role in enumerate(page._filtered) if role.name == "assistant")
    assert page.data_table._data[row]["permissions"] == 2

    def edit(dialog) -> int:
        assert {n for n, box in dialog._permission_checks.items() if box.isChecked()} == {
            "student.view", "class.view"
        }
        # Opened to look at (FEAT-018); "Edit" unlocks it.
        assert dialog.save_btn.isHidden() and dialog.display_name_edit.isReadOnly()
        assert not any(box.isEnabled() for box in dialog._permission_checks.values())
        dialog.edit_btn.click()
        assert not dialog.display_name_edit.isReadOnly()
        dialog._permission_checks["class.view"].setChecked(False)
        dialog.save_btn.click()
        return dialog.result()

    monkeypatch.setattr(RoleFormDialog, "exec", edit)
    page._edit_row(row)
    with opened.factory() as db:
        role = db.query(Role).filter_by(name="assistant").one()
        assert [item.name for item in role.permissions] == ["student.view"]
    assert opened.messages == []


def test_audit_log_pages_and_filters_on_the_server(desktop) -> None:
    opened = desktop("admin")
    with opened.factory.begin() as db:
        total = db.query(AuditLog).count()
        db.add_all([
            AuditLog(created_at=get_clock().now(), actor_name="Someone", action=f"EXTRA_{n:03d}",
                     module="system", result="failed" if n % 2 else "success",
                     entity_type="x", entity_id="1", summary="x")
            for n in range(600)
        ])
    page = _open(opened, "admin", "audit")
    table = page.data_table
    assert table.total_rows >= total + 600 and table.table.rowCount() == 50
    first = table._data[0]
    table.next_btn.click()
    assert table.current_page in (1, 2) and table._data[0] != first
    page.result_filter.setCurrentText("failed")
    assert table.total_rows == 300 and {row["result"] for row in table._data} == {"failed"}
    # The oldest of the new records is beyond the 500 that the local page reads.
    page.result_filter.setCurrentText("All results")
    page.search_bar.setText("EXTRA_000")
    assert page._search_debounce.isActive()
    page._search_debounce.timeout.emit()
    assert [row["action"] for row in table._data] == ["EXTRA_000"]
    page.module_filter.setCurrentText("admin")
    assert table.total_rows == 0


def test_center_settings_are_saved_and_kept_while_editing(broken) -> None:
    page = _open(broken, "admin", "settings")
    page.center_name_edit.setText("AnTech Kids")
    broken.lose_connection()
    page.save_btn.click()
    QApplication.processEvents()
    line = page.findChild(UnsavedLine)
    assert line.isVisible() and line.text().startswith("Chưa lưu: mất kết nối")
    broken.restore_connection()
    broken.window.connection_banner.retry_button.click()
    assert page.center_name_edit.text() == "AnTech Kids", "Thử lại keeps what was entered"
    page.save_btn.click()
    assert broken.saved == ["CenterSettingsService.save"] and not line.isVisible()

    page.phone_edit.setText("0123")
    page.email_edit.setText("not an address")
    page.save_btn.click()
    assert broken.messages[-1][0] == "Invalid settings"
    again = _open(broken, "admin", "settings")
    assert again.phone_edit.text() == "0123", "refused values stay for correction"


def test_unread_settings_cannot_be_saved(broken) -> None:
    broken.lose_connection()
    page = _open(broken, "admin", "settings")
    assert not page.save_btn.isEnabled()
    broken.restore_connection()
    broken.window.connection_banner.retry_button.click()
    assert page.save_btn.isEnabled() and page.currency_edit.text() == "VND"


# --- Employee --------------------------------------------------------------------------


def test_saved_profile_shows_the_saved_values(desktop) -> None:
    opened = desktop("manager")
    page = opened.open_employee(opened.ids.employee)
    page.name.setText("Employee Renamed")
    page.save_btn.click()
    assert page.name.text() == "Employee Renamed"
    page.back_btn.click()
    listing = opened.window.employee_workspace.list_page
    assert "Employee Renamed" in [row["name"] for row in listing.filtered]
    assert opened.messages == []


def test_back_from_a_registration_returns_to_the_review(desktop) -> None:
    opened = desktop("manager")
    page = _registration(opened, opened.ids.submitted_employee, detail=True)
    page.back_btn.click()
    shell = opened.window.employee_workspace
    assert shell.stack.currentWidget() is shell.registration_review_page


def test_a_refused_entry_stays_in_its_dialog(desktop, monkeypatch) -> None:
    opened = desktop("teacher")
    give_profile(opened, "teacher")
    page = _open(opened, "employee", "registration")
    blocks = page.table.rowCount()
    results: list[int] = []

    def fill(dialog) -> int:
        dialog.end.setTime(dialog.start.time())
        dialog.accept()
        results.append(dialog.result())
        dialog.end.setTime(dialog.start.time().addSecs(3600))
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(WorkRegistrationDialog, "exec", fill)
    page.add.click()
    assert results == [0] and len(opened.messages) == 1
    assert page.table.rowCount() == blocks + 1
