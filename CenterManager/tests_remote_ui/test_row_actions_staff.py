"""FEAT-018, second part: the tables of classes, attendance, teachers, employees and accounts."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from centermanager.models.audit_log import AuditLog
from centermanager.models.class_ import Class
from centermanager.models.class_timeline_event import ClassTimelineEvent
from centermanager.models.employee import Employee
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_assignment import TeacherAssignment
from centermanager.models.teacher_timeline_event import TeacherTimelineEvent
from centermanager.models.user import User
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from test_row_actions import (
    LESSON_MONTH, MANY, OF_DIALOG, ROLES, Case, _by_name, _cell, _double_click, _enter, _grid,
    _key, _look, _second_page, _sort, filled,  # noqa: F401
)

ENTRY_DIALOGS = (
    "WorkRegistrationDialog", "WorkingTimeBookingDialog", "ScheduleRuleDialog",
)
OF_DIALOG.update({
    "StudentMonthSessionsDialog": lambda dialog: dialog.windowTitle(),
    "AuditLogDetailDialog": lambda dialog: dialog.details.toPlainText(),
    "RoleFormDialog": lambda dialog: dialog._role_id,
    "ScheduleExceptionDialog": lambda dialog: dialog.windowTitle(),
    "WeeklyAssignmentDialog": lambda dialog: dialog.windowTitle(),
    **{name: lambda dialog: dialog.entry.id for name in ENTRY_DIALOGS},
})


def _fill_staff(desktop) -> None:
    """More than one page of teachers, employees, accounts and roles."""
    with desktop.factory.begin() as db:
        role_id = db.query(Role.id).filter_by(name="teacher").scalar()
        for n in range(MANY):
            role = Role(name=f"many_{n:02d}", display_name=f"Many {n:02d}")
            user = User(username=f"many_{n:02d}", password_hash="-", full_name=f"Many {n:02d}",
                        role_id=role_id, is_active=True, force_password_change=False,
                        login_attempts=0)
            teacher = Teacher(teacher_code=f"MANY-{n:02d}", full_name=f"Many {n:02d}",
                              status="ACTIVE")
            db.add_all([role, user, teacher])
            db.flush()
            db.add_all([
                Employee(employee_code=f"MANY-{n:02d}", full_name=f"Many {n:02d}",
                         employment_status="ACTIVE", user_id=user.id),
                AuditLog(created_at=datetime(2026, 2, 1) + timedelta(minutes=n), action="MANY",
                         actor_name="Many", module="admin", details=f"Whole text {n}",
                         target_type="user", target_id=str(n), summary="Many", result="success"),
            ])
            if n < 5:
                db.add_all([
                    TeacherAssignment(teacher_id=teacher.id, class_id=desktop.ids.class_),
                    ClassTimelineEvent(
                        class_id=_by_name(Class, "name", f"Many {n:02d}")(db), title=f"Newest {n}",
                        event_type="ClassUpdated", created_at=datetime(2030, 1, 1, n)),
                    TeacherTimelineEvent(
                        teacher_id=teacher.id, title=f"Newest {n}", event_type="TeacherUpdated",
                        created_at=datetime(2030, 1, 1, n)),
                ])


@pytest.fixture
def staffed(filled, monkeypatch):  # noqa: F811
    def open_as(username: str):
        desktop, watch = filled(username)
        _fill_staff(desktop)
        seen = watch.opened_by

        def opened_by(act):
            """The detail of an account is a message."""
            found = seen(act)
            if desktop.messages and desktop.messages[-1][0] == "User Profile":
                name = desktop.messages.pop()[1].splitlines()[0].removeprefix("Username: ")
                return "account", name
            return found

        watch.opened_by = opened_by
        return desktop, watch

    return open_as


# ----- The tables -----


def _listed(workspace, page_id, sort, search="many"):
    """The second page of a list, filtered and in descending order."""
    def open_(desktop):
        page = desktop.open_page(workspace, page_id)
        table = getattr(page, "data_table", None) or page.table
        table._sort_column = None
        box = getattr(page, "search_bar")
        box = box if hasattr(box, "setText") else box.search_input
        box.setText(search)
        QTest.qWait(350)  # The search box waits for the next letter.
        _sort(table, sort, ascending=False)
        _second_page(table)
        return table
    return open_


def _month(desktop):
    page = desktop.open_page("class", "monthly_attendance")
    page.year.setValue(LESSON_MONTH.year)
    page.month.setValue(LESSON_MONTH.month)
    page.threshold.setValue(100)
    page.refresh()
    page.tabs.setCurrentIndex(0)
    return page


def _month_students(desktop):
    return _month(desktop).table


def _month_sessions(desktop):
    page = _month(desktop)
    page.tabs.setCurrentIndex(1)
    return page.session_table


def _dashboard(workspace):
    def open_(desktop):
        page = desktop.open_page(workspace, "overview" if workspace == "none" else "dashboard")
        page.refresh()
        return page.recent_list
    return open_


def _class_part(name):
    def open_(desktop):
        page = desktop.open_class(desktop.ids.class_)
        return page.schedule_widget.table if name == "schedule" else getattr(page, name)
    return open_


def _audit(desktop):
    page = desktop.open_page("admin", "audit")
    page.search_bar.setText("MANY")
    QTest.qWait(350)
    assert page.data_table.table.rowCount() == MANY
    return page.data_table


def _profile_table(tab, name):
    def open_(desktop):
        profile = desktop.open_employee(desktop.ids.employee, tab)
        widget = profile._schedule_widget if tab == "Schedule" else profile._working_time_widget
        if tab == "Attendance":
            day = desktop.ids.worked_day
            widget.month.setDate(date(day.year, day.month, 1))
        else:
            tabs = widget.view_tabs
            tabs.setCurrentIndex(("weekly", "rules", "exceptions").index(name))
        QApplication.processEvents()
        return getattr(widget, name)
    return open_


def _named(kind, model, column, cell):
    return lambda db, table, row: (kind, _by_name(model, column, _cell(table, row, cell))(db))


def _event(kind, model, column):
    """The newest event stands first."""
    return lambda db, table, row: (
        kind, db.query(getattr(model, column)).filter_by(id=_key(table, row)).scalar())


def _month_title(db, table, row):
    return "StudentMonthSessionsDialog", (
        f"{_cell(table, row, 1)} · {_cell(table, row, 2)} · tháng {LESSON_MONTH:%m/%Y}")


CASES = {
    "classes": Case(_listed("class", "classes", "name"), _named("class", Class, "name", 0),
                    ("View Class",)),
    "teachers": Case(_listed("teacher", "teachers", "full_name"),
                     _named("teacher", Teacher, "full_name", 1), ("View Teacher",)),
    "employees": Case(_listed("employee", "employees", "name"),
                      _named("employee", Employee, "full_name", 1), ("Xem hồ sơ", "Mở tài khoản")),
    "accounts": Case(
        _listed("admin", "users", "username"),
        lambda db, table, row: ("account", _cell(table, row, 0)),
        ("View Details", "Mở hồ sơ nhân viên"),
    ),
    "roles": Case(_listed("admin", "roles", "name"), _named("RoleFormDialog", Role, "name", 1),
                  ("View / Edit",)),
    "audit": Case(
        _audit,
        lambda db, table, row: ("AuditLogDetailDialog", _cell(table, row, 6)), ("Xem chi tiết",)),
    "month by student": Case(_month_students, _month_title,
                             ("Xem các buổi trong tháng", "Mở học sinh", "Mở lớp")),
    "class students": Case(_class_part("student_list"),
                           lambda db, table, row: ("student", _key(table, row)),
                           ("Mở học sinh", "Xem học phí"), row=1),
    "class teachers": Case(_class_part("teacher_list"),
                           lambda db, table, row: ("teacher", _key(table, row)), ("Mở giáo viên",)),
    "class schedule": Case(
        _class_part("schedule"),
        lambda db, table, row: ("SessionDetailDialog", db.query(Session.id).filter_by(
            title=_cell(table, row, 3)).filter(Session.class_id == db.query(Class.id).filter_by(
                name="CLS001").scalar_subquery()).scalar()),
        ("Xem buổi học",)),
    "class dashboard": Case(_dashboard("class"), _event("class", ClassTimelineEvent, "class_id"),
                            ("Mở lớp",)),
    "student dashboard": Case(
        _dashboard("student"), _event("class", ClassTimelineEvent, "class_id"), ("Mở lớp",)),
    "teacher dashboard": Case(
        _dashboard("teacher"), _event("teacher", TeacherTimelineEvent, "teacher_id"),
        ("Mở giáo viên",)),
    "working time": Case(
        _profile_table("Attendance", "table"),
        lambda db, table, row: ("WorkingTimeBookingDialog", _key(table, row)), ("Sửa", "Xóa"), row=0),
    "schedule rules": Case(
        _profile_table("Schedule", "rules"),
        lambda db, table, row: ("ScheduleRuleDialog", _key(table, row)), ("Sửa", "Xóa"), row=0),
    "schedule exceptions": Case(
        _profile_table("Schedule", "exceptions"),
        lambda db, table, row: ("ScheduleExceptionDialog", "Schedule Template Exception (chỉ xem)"),
        ("Xem chi tiết", "Xóa"), row=0),
    "schedule week": Case(
        _profile_table("Schedule", "weekly"),
        lambda db, table, row: ("WeeklyAssignmentDialog", "Weekly Schedule Assignment (chỉ xem)"),
        ("Xem chi tiết", "Xóa"), row=0),
}


@pytest.mark.parametrize("name", CASES)
def test_double_click_enter_and_the_first_entry_open_the_record_of_the_row(staffed, name) -> None:
    case = CASES[name]
    desktop, watch = staffed("admin")
    for act in (
        lambda table: _double_click(table, case.row),
        lambda table: _enter(table, case.row),
        lambda table: watch.menu_of(table, case.row).actions()[0].trigger(),
    ):
        table = case.open(desktop)
        with desktop.factory() as db:
            expected = case.expected(db, table, case.row)
        assert expected[1] is not None
        assert watch.opened_by(lambda: act(table)) == expected, desktop.messages
    menu = watch.menu_of(case.open(desktop), case.row)
    entries = [action for action in menu.actions() if not action.isSeparator()]
    assert tuple(action.text() for action in entries)[:len(case.menu)] == case.menu
    assert menu.defaultAction() is entries[0]
    assert [action.font().bold() for action in entries] == [True] + [False] * (len(entries) - 1)
    assert desktop.messages == []


def test_a_session_without_attendance_opens_in_its_class(staffed, monkeypatch) -> None:
    desktop, watch = staffed("admin")
    sheets = []
    monkeypatch.setattr(SessionDetailDialog, "exec", lambda dialog: sheets.append(
        (dialog._session_id, dialog.attendance_widget.isEnabled())) or 0)
    for act in (
        lambda table: _double_click(table, 0),
        lambda table: _enter(table, 0),
        lambda table: watch.menu_of(table, 0).actions()[0].trigger(),
    ):
        table = _month_sessions(desktop)
        session_id = _key(table, 0)
        act(table)
        assert sheets.pop() == (session_id, True) and sheets == []
    table = _month_sessions(desktop)
    menu = watch.menu_of(table, 0)
    assert [action.text() for action in menu.actions()] == ["Mở buổi học", "Mở lớp"]
    with desktop.factory() as db:
        class_id = db.get(Session, session_id).class_id
    assert watch.opened_by(menu.actions()[1].trigger) == ("class", class_id)
    assert sheets == []


def test_the_sessions_of_a_month_are_those_the_report_counts(staffed, monkeypatch) -> None:
    desktop, _watch = staffed("admin")
    page = _month(desktop)
    row = next(n for n, item in enumerate(page._rows) if (item["student_id"], item["class_id"]) == (
        desktop.ids.student, desktop.ids.class_))
    shown, opened = [], []

    def look(dialog) -> int:
        if isinstance(dialog, SessionDetailDialog):
            opened.append((dialog._session_id, dialog.attendance_widget.isEnabled()))
            return 0
        shown.extend(dialog.data_table._data)
        _double_click(dialog.data_table, 0)
        return 0

    monkeypatch.setattr(QDialog, "exec", look)
    # The boxes may already show another month than the rows.
    page.month.setValue(LESSON_MONTH.month % 12 + 1)
    _double_click(page.table, row)
    counted = page._rows[row]
    assert [item["status"] for item in shown] == ["Có mặt", "Vắng", "Chưa nhập"]
    assert (counted["required"], counted["present"], counted["absent"], counted["missing"]) == (
        3, 1, 1, 1)
    assert opened == [(desktop.ids.session, False)]  # Only to look at.
    monkeypatch.setattr(QDialog, "exec", lambda dialog: shown.append(len(dialog.data_table._data)))
    shown.clear()
    for n in range(len(page._rows)):
        _double_click(page.table, n)
    assert shown == [item["required"] for item in page._rows]


# ----- Looking does not change -----


def _is_view_only(dialog) -> bool:
    buttons = dialog.findChild(QDialogButtonBox)
    fields = [field for field in dialog.findChildren(QLineEdit) if field.isEnabled()]
    return (
        dialog.windowTitle().endswith("(chỉ xem)")
        and buttons.standardButtons() == QDialogButtonBox.StandardButton.Close
        and all(field.isReadOnly() for field in fields)
        and not any(getattr(dialog, name).isEnabled() for name in ("day", "start", "end"))
    )


def test_an_employee_sees_the_own_rows_and_edits_only_the_draft(staffed, monkeypatch) -> None:
    desktop, watch = staffed("staff_a")
    looks = []
    names = (*ENTRY_DIALOGS, "ScheduleExceptionDialog", "WeeklyAssignmentDialog")
    for name in names:
        monkeypatch.setitem(OF_DIALOG, name, lambda dialog: looks.append(_is_view_only(dialog)))
    shell = desktop.window.employee_workspace

    def texts(table) -> list[str]:
        return [action.text() for action in watch.menu_of(table, 0).actions()]

    registration = desktop.open_page("employee", "registration")
    assert texts(registration.table) == ["Sửa", "Xóa"]
    _double_click(registration.table, 0)
    assert looks == [False]
    registration._submit_week()
    desktop.messages.clear()
    assert registration.registration.status == "SUBMITTED"
    assert texts(registration.table) == ["Xem chi tiết"]
    _double_click(registration.table, 0)
    assert looks.pop() is True

    working_time = desktop.open_page("employee", "attendance")
    day = desktop.ids.worked_day
    working_time.month.setDate(date(day.year, day.month, 1))
    assert working_time.editable and texts(working_time.table) == ["Xem chi tiết"]
    _enter(working_time.table, 0)
    assert looks.pop() is True

    week = desktop.open_page("employee", "schedule")._widget
    week._week_start = desktop.ids.past_week
    week.refresh()
    for number, table in enumerate((week.weekly, week.rules, week.exceptions)):
        week.view_tabs.setCurrentIndex(number)
        assert texts(table) == ["Xem chi tiết"]
        _double_click(table, 0)
        assert looks.pop() is True
    assert shell.current_record() is None and desktop.messages == []


def test_a_day_off_shows_no_hours(staffed, monkeypatch) -> None:
    desktop, _watch = staffed("admin")
    seen = []
    monkeypatch.setitem(OF_DIALOG, "ScheduleExceptionDialog", lambda dialog: seen.append(
        (dialog.typ.currentText(), dialog.start.isVisible(), dialog.end.isVisible())))
    _double_click(_profile_table("Schedule", "exceptions")(desktop), 0)
    assert seen == [("OFF", False, False)]


def test_the_menu_of_an_own_table_changes_the_row_it_was_opened_on(staffed) -> None:
    desktop, watch = staffed("admin")
    table = _profile_table("Attendance", "table")(desktop)
    entry_id = _key(table, 0)
    menu = {action.text(): action for action in watch.menu_of(table, 0).actions()}
    table.clearSelection()
    table.setCurrentCell(-1, -1)
    menu["Xóa"].trigger()
    assert [title for title, _text in desktop.messages] == ["Delete working time"]
    with desktop.factory() as db:
        entry = db.get(EmployeeWorkingTimeEntry, entry_id)
        assert entry is None or entry.status not in ("BOOKED", "OPEN")


# ----- Other parts of the app, and back -----

BACK = {
    "employees": ("employees", "Xem hồ sơ"), "accounts": ("accounts", "Mở hồ sơ nhân viên"),
    "month to student": ("month by student", "Mở học sinh"),
    "month to class": ("month by student", "Mở lớp"),
    "class list": ("classes", "View Class"), "teacher list": ("teachers", "View Teacher"),
}


def _press_back(desktop, kind) -> None:
    shell = getattr(desktop.window, f"{kind}_workspace")
    if kind == "employee":
        shell.profile_page.back_requested.emit()
    else:
        shell.detail_page.back_clicked.emit()
    QApplication.processEvents()


def _look_at(desktop, table) -> dict:
    shell = desktop.window.central_stack.currentWidget()
    if shell is desktop.window.employee_workspace and not hasattr(shell, "content_stack"):
        shell.content_stack = shell.stack
    return _look(desktop, table)


@pytest.mark.parametrize("name", BACK)
def test_back_returns_to_the_same_row_of_the_page_it_was_opened_from(staffed, name) -> None:
    origin, entry = BACK[name]
    desktop, watch = staffed("admin")
    table = CASES[origin].open(desktop)
    _grid(table).selectRow(3)
    before = _look_at(desktop, table)
    menu = {action.text(): action for action in watch.menu_of(table, 3).actions()}
    kind, _id = watch.opened_by(menu[entry].trigger)
    _press_back(desktop, kind)
    assert _look_at(desktop, table) == before
    assert desktop.messages == []


@pytest.mark.parametrize("name", ("class students", "class teachers"))
def test_back_from_a_record_of_a_class_returns_to_the_class_and_its_list(staffed, name) -> None:
    desktop, watch = staffed("admin")
    classes = CASES["classes"].open(desktop)
    before = _look_at(desktop, classes)
    _double_click(classes, 1)
    desktop.window.records.open_class(desktop.ids.class_)
    page = desktop.class_.detail_page
    rows = getattr(page, "student_list" if name == "class students" else "teacher_list")
    key = _key(rows, 1)
    kind, record_id = watch.opened_by(lambda: _double_click(rows, 1))
    assert record_id == key
    _press_back(desktop, kind)
    assert watch.record_in_front() == ("class", desktop.ids.class_)
    assert rows.currentItem() is not None and _key(rows, rows.currentRow()) == key
    _press_back(desktop, "class")
    _press_back(desktop, "class")
    after = _look_at(desktop, classes)
    assert {**after, "selected": None} == {**before, "selected": None}
    assert desktop.messages == []


# ----- Roles -----

_MANAGEMENT = ("admin", "manager")
SEEN_BY = {  # A role that is not named does not reach the table at all.
    "month by student": dict.fromkeys(
        ("admin", "manager", "teacher"), CASES["month by student"].menu),
    "class students": {
        **dict.fromkeys(_MANAGEMENT, ("Mở học sinh", "Xem học phí")),
        "teacher": ("Mở học sinh",), "reception": ("Mở học sinh",),
    },
    "class teachers": dict.fromkeys(ROLES[:4], ("Mở giáo viên",)),
    "class schedule": dict.fromkeys(("admin", "manager", "teacher"), ("Xem buổi học",)),
    "class dashboard": dict.fromkeys(ROLES[:4], ("Mở lớp",)),
    "student dashboard": dict.fromkeys(ROLES[:4], ("Mở lớp",)),
    "teacher dashboard": dict.fromkeys(ROLES[:4], ("Mở giáo viên",)),
    "employees": {"admin": ("Xem hồ sơ", "Mở tài khoản"), "manager": ("Xem hồ sơ",)},
    "accounts": {"admin": ("View Details", "Mở hồ sơ nhân viên")},
    "roles": {"admin": ("View / Edit",)},
    "audit": {"admin": ("Xem chi tiết",)},
}
CHANGES = {"Edit", "Delete", "Reset Password", "Deactivate Account", "Delete Account Permanently"}


@pytest.mark.parametrize("role", ROLES)
def test_no_entry_leads_to_a_refused_page(staffed, role, monkeypatch) -> None:
    desktop, watch = staffed(role)
    refused = []
    send = desktop.transport.request

    def request(method, path, **kwargs):
        response = send(method, path, **kwargs)
        call = kwargs.get("json")
        if response.status_code in (401, 403) or (call and response.status_code >= 400):
            refused.append((call, response.status_code))
        return response

    monkeypatch.setattr(desktop.transport, "request", request)
    for name, roles in SEEN_BY.items():
        if role not in roles:
            continue
        case = CASES[name]
        menu = watch.menu_of(case.open(desktop), case.row)
        offered = [action.text() for action in menu.actions() if not action.isSeparator()]
        offered = tuple(text for text in offered if text not in CHANGES)
        assert offered == roles[role], name
        for number in range(len(offered)):
            menu = watch.menu_of(case.open(desktop), case.row)
            assert watch.opened_by(menu.actions()[number].trigger) is not None, (name, number)
    assert refused == [] and desktop.messages == []


# ----- Somebody else changes the data meanwhile -----


def test_records_that_are_gone_are_told_clearly(staffed) -> None:
    desktop, watch = staffed("admin")

    def told(act) -> str:
        act()
        QApplication.processEvents()
        [(_title, text)] = desktop.messages
        desktop.messages.clear()
        assert watch.dialogs == []
        return text

    employees = CASES["employees"].open(desktop)
    gone = _key(employees, 2)
    with desktop.factory.begin() as db:
        db.query(Employee).filter_by(id=gone).delete()
    assert "Hồ sơ nhân viên này không còn" in told(lambda: _double_click(employees, 2))
    assert gone not in {row["_id"] for row in desktop.window.employee_workspace.list_page.filtered}

    accounts = CASES["accounts"].open(desktop)
    menu = {action.text(): action for action in watch.menu_of(accounts, 1).actions()}
    with desktop.factory.begin() as db:
        user = db.query(User).filter_by(username=_cell(accounts, 1, 0)).one()
        db.query(Employee).filter_by(user_id=user.id).delete()
    front = desktop.window.central_stack.currentWidget()
    assert "Hồ sơ nhân viên này không còn" in told(menu["Mở hồ sơ nhân viên"].trigger)
    assert desktop.window.central_stack.currentWidget() is front
    with desktop.factory.begin() as db:
        db.query(User).filter_by(id=user.id).delete()
    assert "Tài khoản này không còn" in told(lambda: _double_click(accounts, 1))

    lessons = CASES["class schedule"].open(desktop)
    with desktop.factory.begin() as db:
        lesson = db.query(Session).filter_by(title="Upcoming lesson").one()  # Nobody is marked.
        db.delete(lesson)
        row = next(n for n in range(lessons.rowCount()) if _key(lessons, n) == lesson.id)
    assert "Buổi học này không còn" in told(lambda: _double_click(lessons, row))

    desktop.window.records.open_teacher(999_999)
    page = desktop.window.teacher_workspace.detail_page
    assert page.not_loaded_state.isVisible() and desktop.messages == []
    assert "không còn trong dữ liệu" in page.not_loaded_state.title_label.text()
    page.back_clicked.emit()
    assert watch.record_in_front() == ("class", desktop.ids.class_)


def test_an_archived_class_opens_from_the_recent_activities(staffed) -> None:
    desktop, watch = staffed("admin")
    rows = CASES["class dashboard"].open(desktop)
    with desktop.factory.begin() as db:
        class_id = db.get(ClassTimelineEvent, _key(rows, 0)).class_id
        db.get(Class, class_id).deleted_at = datetime(2026, 1, 2)
    assert watch.opened_by(lambda: _double_click(rows, 0)) == ("class", class_id)
    assert desktop.class_.detail_page._archived_read_only
    lessons = desktop.class_.detail_page.schedule_widget.table
    seen = []
    OF_SESSION = OF_DIALOG["SessionDetailDialog"]
    try:
        OF_DIALOG["SessionDetailDialog"] = lambda d: seen.append(d.attendance_widget.isEnabled())
        _double_click(lessons, 0)
    finally:
        OF_DIALOG["SessionDetailDialog"] = OF_SESSION
    assert seen == [False] and desktop.messages == []


@pytest.mark.parametrize("name", (
    "employees", "accounts", "month by student", "class students", "class teachers",
    "class schedule", "class dashboard", "student dashboard", "teacher dashboard",
    "schedule rules",
))
def test_the_automatic_refresh_keeps_the_row_and_an_open_detail(staffed, monkeypatch, name) -> None:
    monkeypatch.setattr(auto_refresh, "SECONDS_BETWEEN", 0.0)
    desktop, _watch = staffed("admin")
    table = CASES[name].open(desktop)
    reads = []
    reload = desktop.window.reload_current_page
    monkeypatch.setattr(desktop.window, "reload_current_page", lambda: (reads.append(1), reload()))
    row, grid = CASES[name].row, _grid(table)
    _double = grid.setCurrentRow if not hasattr(grid, "selectRow") else grid.selectRow
    _double(row)
    key = _key(table, row)

    detail = QDialog(desktop.window)
    detail.show()
    desktop.window._event_bus.publish(ServerDataChanged(frozenset(DataArea)))
    QTest.qWait(400)
    assert reads == [] and detail.isVisible()
    detail.close()
    for _ in range(150):
        if reads:
            break
        QTest.qWait(20)
    QTest.qWait(50)
    assert reads and [_key(table, index.row()) for index in grid.selectedIndexes()][0] == key
    assert {index.row() for index in grid.selectedIndexes()} == {row}
