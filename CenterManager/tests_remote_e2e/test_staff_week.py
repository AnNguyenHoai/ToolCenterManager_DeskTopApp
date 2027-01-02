"""A new teacher account from its first sign-in to the day it is closed."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest
from PySide6.QtCore import QTime
from sqlalchemy import select

from centermanager.client import AuthClient, HTTPTransport, RemoteBackend, SessionExpired
from centermanager.models.employee import Employee
from centermanager.models.employee_schedule import EmployeeScheduleAssignment, EmployeeScheduleWeek
from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.user import User
from centermanager.ui.admin_workspace.temporary_password_dialog import TemporaryPasswordDialog
from centermanager.ui.admin_workspace.user_form_dialog import UserFormDialog
from centermanager.ui.change_password_dialog import ChangePasswordDialog
from centermanager.ui.employee_workspace.employee_work_registration_widget import (
    WorkRegistrationDialog,
)
from centermanager.ui.employee_workspace.employee_working_time_widget import (
    WorkingTimeBookingDialog,
)
from desktop_app import DesktopApp
from test_rpc_reads import PASSWORD

NAME, FULL_NAME, OWN_PASSWORD = "new.teacher", "Nora Newteacher", "chosen by Nora"


def _open(app: DesktopApp, workspace: str, page_id: str):
    app.window._on_workspace_selected(workspace)
    shell = getattr(app.window, f"{workspace}_workspace")
    shell.navigate_to(page_id)
    app.settle()
    return (shell.stack if workspace == "employee" else shell.content_stack).currentWidget()


def _row(table, text: str) -> int:
    return next(
        row for row in range(table.rowCount())
        if any(table.item(row, column).text() == text for column in range(table.columnCount())
               if table.item(row, column))
    )


def test_from_a_new_account_to_a_closed_one(server, database) -> None:
    given: dict[str, str] = {}

    def one(statement):
        with database.factory() as db:
            return db.scalars(statement).unique().one()

    # The administrator creates the account.
    def create(dialog) -> None:
        dialog.username_edit.setText(NAME)
        dialog.full_name_edit.setText(FULL_NAME)
        dialog.role_combo.setCurrentIndex(dialog.role_combo.findData("teacher"))
        dialog.save_btn.click()

    def read_password(dialog) -> None:
        given["password"] = dialog.password_edit.text()
        dialog.close_btn.click()

    def administrator(app) -> None:
        page = _open(app, "admin", "users")
        app.answer(UserFormDialog, create)
        app.answer(TemporaryPasswordDialog, read_password)
        page.add_btn.click()
        assert NAME in [user.username for user in page._filtered]

    admin = DesktopApp(server.url)
    admin.run("admin", PASSWORD, administrator)
    assert given["password"] and admin.boxes == []
    user = one(select(User).where(User.username == NAME))
    employee = one(select(Employee).where(Employee.user_id == user.id))
    assert user.force_password_change

    # The teacher must choose a password, then registers for next week.
    def change_password(dialog) -> None:
        dialog.current_password_edit.setText(given["password"])
        dialog.new_password_edit.setText(OWN_PASSWORD)
        dialog.confirm_password_edit.setText(OWN_PASSWORD)
        dialog.save_btn.click()

    def available(dialog) -> None:
        dialog.start.setTime(QTime(14, 0))
        dialog.end.setTime(QTime(18, 0))
        dialog._accept_if_valid()

    def teacher(app) -> None:
        page = _open(app, "employee", "registration")
        app.answer(WorkRegistrationDialog, available)
        page.add.click()
        page.submit.click()
        assert page.status.text() == "Đã gửi"
        assert not page.add.isEnabled()

    desktop = DesktopApp(server.url)
    desktop.answer(ChangePasswordDialog, change_password)
    desktop.run(NAME, given["password"], teacher)
    assert not one(select(User).where(User.username == NAME)).force_password_change
    # The day of the server, not of this computer, which may be on UTC.
    today = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
    monday = today - timedelta(days=today.weekday())
    next_week = monday + timedelta(days=7)

    # The manager accepts it, plans and publishes the week, and books hours worked.
    def worked(dialog) -> None:
        dialog.start.setTime(QTime(8, 0))
        dialog.end.setTime(QTime(11, 0))
        dialog.accept()

    def manager(app) -> None:
        page = _open(app, "employee", "registrations")
        page.table.selectRow(_row(page.table, FULL_NAME))
        page.accept_btn.click()
        assert page._selected().status == "ACCEPTED"

        listing = _open(app, "employee", "employees")
        listing.edit_selected(next(
            n for n, row in enumerate(listing.filtered) if row["_id"] == employee.id
        ))
        app.settle()
        profile = app.window.employee_workspace.profile_page
        titles = [profile.tabs.tabText(n) for n in range(profile.tabs.count())]
        profile.tabs.setCurrentIndex(titles.index("Lịch làm việc"))
        app.settle()
        schedule = profile._schedule_widget
        schedule.seed_registration.click()
        assert schedule.weekly.rowCount() == 1
        assert schedule.weekly.item(0, 1).text() == "14:00 – 18:00"
        schedule.publish_week.click()
        assert schedule._week_status == "PUBLISHED"

        profile.tabs.setCurrentIndex(titles.index("Chấm công"))
        app.settle()
        app.answer(WorkingTimeBookingDialog, worked)
        profile._working_time_widget.add.click()
        assert profile._working_time_widget.table.rowCount() == 1

    planner = DesktopApp(server.url)
    planner.run("manager", PASSWORD, manager)
    assert not [text for title, text in planner.boxes if "Chưa" in title + text], planner.boxes
    assert one(select(EmployeeWorkRegistration).where(
        EmployeeWorkRegistration.employee_id == employee.id)).status == "ACCEPTED"
    planned = one(select(EmployeeScheduleAssignment).where(
        EmployeeScheduleAssignment.employee_id == employee.id))
    assert (planned.work_date, planned.start_time, planned.end_time) == (
        next_week, time(14), time(18))
    assert one(select(EmployeeScheduleWeek).where(
        EmployeeScheduleWeek.week_start == next_week)).status == "PUBLISHED"
    hours = one(select(EmployeeWorkingTimeEntry).where(
        EmployeeWorkingTimeEntry.employee_id == employee.id))
    assert (hours.start_time, hours.end_time) == (time(8), time(11))

    # The administrator closes the account while the teacher is signed in elsewhere.
    working = RemoteBackend(
        AuthClient(HTTPTransport(server.url, "1.2.0")), "1.2.0"
    )
    working.login(NAME, OWN_PASSWORD)
    registrations = working.service("EmployeeWorkRegistrationService")
    assert registrations.list_for_employee(employee.id, next_week).status == "ACCEPTED"

    def close_account(app) -> None:
        page = _open(app, "admin", "users")
        page._toggle_active(user.id, False)
        app.settle()
        assert not next(item for item in page._filtered if item.id == user.id).is_active
        with pytest.raises(SessionExpired):
            registrations.list_for_employee(employee.id, next_week)

    closing = DesktopApp(server.url)
    closing.run("admin", PASSWORD, close_account)
    assert [title for title, _text in closing.boxes] == ["Ngừng dùng tài khoản"]
