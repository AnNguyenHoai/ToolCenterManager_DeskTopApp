"""TECH-109d (D-018): the open page reads again when somebody else has changed its data."""

from __future__ import annotations

import re
from decimal import Decimal

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QLabel, QMenu, QMessageBox, QTableWidget,
)
from sqlalchemy import event
from sqlalchemy.engine import Engine

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.core.data_areas import DataArea
from centermanager.events.server_events import ServerDataChanged
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.employee import Employee
from centermanager.models.expense import Expense
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.models.teacher import Teacher
from centermanager.ui.employee_workspace.employee_workspace_shell import LazyEmployeeProfileDialog
from centermanager.ui.new_data_line import NEW_DATA_TEXT
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.shared.data_table import DataTable
from centermanager.ui.student_workspace.student_list_page import StudentListPage
from test_changes import AREA_OF_TABLE
from test_rpc_reads import TODAY

A = DataArea
EVERYTHING = frozenset(DataArea)
# Read along with other rows, but not shown on the page.
READ_BUT_NOT_SHOWN = {
    # The server signs the user in for every request.
    "*": {A.ADMINISTRATION, A.EMPLOYEES},
    # Classes bring their teachers along, and incomes the contracts of the student.
    **dict.fromkeys((
        "student.dashboard", "student.overview", "class.dashboard",
        "finance.dashboard", "finance.outstanding",
    ), {A.TEACHERS}),
    "finance.income": {A.ENROLLMENTS},
}
# Read only when the user has chosen the filter for it.
READ_WITH_A_FILTER = {StudentListPage: {A.ENROLLMENTS}}


@pytest.fixture
def no_pause(monkeypatch) -> None:
    monkeypatch.setattr(auto_refresh, "SECONDS_BETWEEN", 0.0)


def _others_change(desktop, *areas: DataArea) -> None:
    """What the poller publishes after a write of another session."""
    desktop.window._event_bus.publish(ServerDataChanged(frozenset(areas)))


def _reloads(desktop, monkeypatch) -> list[str]:
    seen: list[str] = []
    reload = desktop.window.reload_current_page

    def count() -> None:
        seen.append(type(desktop.window.visible_page()).__name__)
        reload()

    monkeypatch.setattr(desktop.window, "reload_current_page", count)
    return seen


def _wait(condition, milliseconds: int = 3000) -> None:
    for _ in range(milliseconds // 20):
        if condition():
            return
        QTest.qWait(20)
    assert condition()


def _texts(widget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


# ----- Which page shows what -----

def _every_page(desktop):
    """Open each page of the window, one after the other, and give its name."""
    window = desktop.window
    window._go_home()
    yield "home"
    for workspace, pages in {
        "student": ("dashboard", "students", "analytics", "overview"),
        "class": ("dashboard", "overview", "classes", "monthly_attendance"),
        "teacher": ("dashboard", "teachers"),
        "finance": (
            "dashboard", "income", "expense", "wallet_transfer", "outstanding", "settlement",
            "diagnostics",
        ),
        "admin": ("users", "roles", "audit", "settings"),
        "employee": ("employees", "registrations"),
    }.items():
        for page in pages:
            desktop.open_page(workspace, page)
            yield f"{workspace}.{page}"
    tabs = desktop.open_student(desktop.ids.student).tab_widget
    for index in range(tabs.count()):
        tabs.setCurrentIndex(index)
        yield f"student.detail.{tabs.tabText(index)}"
    desktop.open_class(desktop.ids.class_)
    yield "class.detail"
    with desktop.factory() as db:
        teacher, employee = db.query(Teacher.id).first()[0], db.query(Employee.id).first()[0]
    desktop.open_teacher(teacher)
    yield "teacher.detail"
    for tab in ("Overview", "Schedule", "Attendance"):
        desktop.open_employee(employee, tab)
        yield f"employee.profile.{tab}"


def test_every_page_declares_what_it_reads(desktop) -> None:
    window = desktop("admin")
    tables: set[str] = set()

    def note(_connection, _cursor, statement, *_rest) -> None:
        tables.update(re.findall(r"(?:FROM|JOIN)\s+(\w+)", statement))

    event.listen(Engine, "before_cursor_execute", note)
    wrong, shown_by_page, pages = [], {}, {}
    try:
        for name in _every_page(window):
            QTest.qWait(50)
            tables.clear()
            window.window.reload_current_page()
            QTest.qWait(50)
            page = window.window.visible_page()
            read = {AREA_OF_TABLE[table] for table in tables & AREA_OF_TABLE.keys()}
            pages[type(page)] = page
            shown_by_page.setdefault(type(page), set()).update(read)
            wrong += [
                f"{name} reads {area.value}" for area in sorted(read - page.SHOWN_AREAS)
                if area not in READ_BUT_NOT_SHOWN["*"] | READ_BUT_NOT_SHOWN.get(name, set())
            ]
    finally:
        event.remove(Engine, "before_cursor_execute", note)
    for kind, read in shown_by_page.items():
        wrong += [
            f"{kind.__name__} never reads {area.value}"
            for area in sorted(pages[kind].SHOWN_AREAS - read - READ_WITH_A_FILTER.get(kind, set()))
        ]
    assert not wrong, "\n".join(wrong)


def test_every_page_of_every_workspace_declares_its_areas(desktop) -> None:
    for username in ("admin", "teacher"):
        window = desktop(username).window
        for shell in (
            window.student_workspace, window.class_workspace, window.teacher_workspace,
            window.finance_workspace, window.admin_workspace, window.employee_workspace,
        ):
            stack = getattr(shell, "content_stack", None) or getattr(shell, "stack", None)
            pages = [stack.widget(n) for n in range(stack.count())] if stack else [shell]
            for page in pages:
                # The employee pages are labels until they are opened.
                if not isinstance(page, QLabel) and page.isEnabled():
                    assert isinstance(getattr(page, "SHOWN_AREAS", None), frozenset), page


def test_only_a_change_of_what_the_page_shows_calls_the_server(
    desktop, monkeypatch, no_pause,
) -> None:
    window = desktop("admin")
    window.open_page("student", "students")
    QTest.qWait(300)
    reloads = _reloads(window, monkeypatch)
    calls = len(window.transport.paths)
    _others_change(window, *(EVERYTHING - {A.STUDENTS, A.ENROLLMENTS}))
    QTest.qWait(700)
    assert reloads == [] and len(window.transport.paths) == calls
    _others_change(window, A.STUDENTS)
    _wait(lambda: reloads)
    assert len(window.transport.paths) > calls


# ----- The place of the user -----

def _seed_rows(window) -> None:
    """More than two pages of everything, found with the search text ``Zebra``."""
    numbers = range(100, 165)
    with window.factory.begin() as db:
        db.add_all(Student(student_code=f"B{n}", full_name=f"Zebra {n}") for n in numbers)
        db.add_all(Class(name=f"Zebra {n}", course="Zebra", status="ACTIVE") for n in numbers)
        db.add_all(Teacher(teacher_code=f"TB{n}", full_name=f"Zebra {n}") for n in numbers)
        db.add_all(Income(
            payment_date=TODAY, amount=Decimal(n), income_type="Other", payment_method="Cash",
            finance_period_start=TODAY.replace(day=1), received_by="Zebra",
            note=f"Zebra {n}", status=Income.STATUS_ACTIVE,
        ) for n in numbers)
        db.add_all(Expense(
            payment_date=TODAY, incurred_date=TODAY, amount=Decimal(n), category="Equipment",
            description=f"Zebra {n}", payment_method="Cash", paid_by="Zebra", status="Paid",
        ) for n in numbers)


LISTS = {
    "students": ("student", "students", Student, "full_name", A.STUDENTS),
    "classes": ("class", "classes", Class, "course", A.CLASSES),
    "teachers": ("teacher", "teachers", Teacher, "full_name", A.TEACHERS),
    "income": ("finance", "income", Income, "note", A.FINANCE),
    "expenses": ("finance", "expense", Expense, "description", A.FINANCE),
}


def _cells(table: QTableWidget) -> list[list[str]]:
    return [
        [table.item(row, column).text() for column in range(table.columnCount())
         if table.item(row, column)]
        for row in range(table.rowCount())
    ]


@pytest.mark.parametrize("name", LISTS)
def test_the_list_stays_where_the_user_is(desktop, monkeypatch, no_pause, name) -> None:
    workspace, page_id, model, column, area = LISTS[name]
    window = desktop("admin")
    _seed_rows(window)
    window.window.resize(1100, 640)
    page = window.open_page(workspace, page_id)
    data_table: DataTable = page.data_table
    table = data_table.table
    page.search_bar.setText("Zebra")
    QTest.qWait(500)  # the search starts after a pause, and then with page 1
    _wait(lambda: data_table.total_rows == 65)
    data_table._next_page()
    _wait(lambda: data_table.current_page == 2)
    QTest.qWait(50)
    table.selectRow(7)
    table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
    page.search_bar.setFocus()
    scrolled = table.verticalScrollBar().value()
    key = table.item(7, 0).data(Qt.ItemDataRole.UserRole)
    assert scrolled > 0 and key is not None
    before = _cells(table)

    with window.factory.begin() as db:
        setattr(db.get(model, key), column, "Zebra changed")
    reloads = _reloads(window, monkeypatch)
    _others_change(window, area)
    _wait(lambda: reloads)
    QTest.qWait(50)

    assert page.search_bar.text() == "Zebra"
    assert data_table.current_page == 2 and data_table.total_rows == 65
    chosen = {index.row() for index in table.selectedIndexes()}
    assert {table.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in chosen} == {key}
    assert table.verticalScrollBar().value() == scrolled
    assert _cells(table) != before and "Zebra changed" in str(_cells(table))


def test_a_selected_row_that_is_gone_is_not_replaced_by_another(
    desktop, monkeypatch, no_pause,
) -> None:
    window = desktop("admin")
    _seed_rows(window)
    page = window.open_page("finance", "expense")
    table = page.data_table.table
    table.selectRow(0)
    key = table.item(0, 0).data(Qt.ItemDataRole.UserRole)
    with window.factory.begin() as db:
        db.delete(db.get(Expense, key))
    reloads = _reloads(window, monkeypatch)
    _others_change(window, A.FINANCE)
    _wait(lambda: reloads)
    assert table.selectedIndexes() == []


def test_the_open_tab_stays(desktop, monkeypatch, no_pause) -> None:
    window = desktop("admin")
    page = window.open_student(window.ids.student)
    tabs = page.tab_widget
    tabs.setCurrentWidget(page.finance_scroll_tab)
    reloads = _reloads(window, monkeypatch)
    _others_change(window, A.FINANCE)
    _wait(lambda: reloads)
    assert tabs.currentWidget() is page.finance_scroll_tab


def test_the_diagnostics_detail_stays(desktop, monkeypatch, no_pause) -> None:
    window = desktop("admin")
    with window.factory.begin() as db:
        db.add_all(Income(
            payment_date=TODAY, amount=Decimal(n), income_type="Tuition", payment_method="Cash",
            received_by="Desk", status=Income.STATUS_ACTIVE,
        ) for n in (1000, 2000))
    page = window.open_page("finance", "diagnostics")
    assert len(page._findings) >= 2
    page._show_detail(1)
    detail = page.detail_label.text().split("As of")[0]
    reloads = _reloads(window, monkeypatch)
    _others_change(window, A.FINANCE)
    _wait(lambda: reloads)
    assert page.detail_label.text().split("As of")[0] == detail


# ----- When it has to wait -----

def test_a_dialog_a_menu_and_a_minimised_window_hold_it_back(
    desktop, monkeypatch, no_pause,
) -> None:
    window = desktop("admin")
    window.open_page("student", "students")
    reloads = _reloads(window, monkeypatch)

    dialog = QDialog(window.window)
    menu = QMenu(window.window)
    menu.addAction("Edit")
    for start, stop in (
        (dialog.open, dialog.close),
        (lambda: menu.popup(window.window.mapToGlobal(window.window.rect().center())), menu.close),
        (window.window.showMinimized, window.window.showNormal),
    ):
        reloads.clear()
        start()
        QApplication.processEvents()
        for _ in range(3):
            _others_change(window, A.STUDENTS)
            QTest.qWait(200)
        assert reloads == []
        stop()
        _wait(lambda: reloads)
        QTest.qWait(400)
        assert reloads == ["StudentListPage"]


def test_many_changes_make_one_refresh_in_five_seconds(desktop, monkeypatch) -> None:
    window = desktop("admin")
    window.open_page("student", "students")
    reloads = _reloads(window, monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr(auto_refresh.time, "monotonic", lambda: clock[0])
    assert auto_refresh.SECONDS_BETWEEN == 5.0
    _others_change(window, A.STUDENTS)
    QTest.qWait(50)
    assert len(reloads) == 1
    refresher = window.window._auto_refresh
    for clock[0] in (1001.0, 1002.0, 1004.9):
        _others_change(window, A.STUDENTS)
        QTest.qWait(50)
        refresher._refresh_if_possible()
        assert len(reloads) == 1
    clock[0] = 1005.0
    refresher._refresh_if_possible()
    assert len(reloads) == 2


def test_a_page_left_meanwhile_is_not_read_in_the_background(
    desktop, monkeypatch, no_pause,
) -> None:
    window = desktop("admin")
    window.open_page("student", "students")
    reloads = _reloads(window, monkeypatch)
    dialog = QDialog(window.window)
    dialog.open()
    _others_change(window, A.STUDENTS)
    window.open_page("teacher", "teachers")
    dialog.close()
    QTest.qWait(600)
    assert reloads == [] and not window.window._auto_refresh._timer.isActive()


def test_a_lost_connection_is_told_once_and_without_a_box(broken, no_pause) -> None:
    broken.open_page("student", "students")
    broken.lose_connection()
    broken.calls.clear()
    _others_change(broken, A.STUDENTS)
    _wait(lambda: broken.window.connection_banner.isVisible())
    QTest.qWait(600)
    assert broken.messages == [] and broken.sign_ins == [] and broken.bands == []
    assert len(broken.calls) == 1, "it does not go on trying"


# ----- What the user is entering -----

def _settlement(window):
    page = window.open_finance("settlement")
    return page, lambda: page.comment_edit.setPlainText("Counted"), lambda: (
        page.comment_edit.toPlainText()
    )


def _settings(window):
    page = window.open_page("admin", "settings")
    return page, lambda: page.center_name_edit.setText("Counted"), page.center_name_edit.text


def _profile(window):
    with window.factory() as db:
        employee = db.query(Employee.id).first()[0]
    page = window.open_employee(employee)
    return page, lambda: page.phone.setText("Counted"), page.phone.text


INPUT_PAGES = {
    "settlement": (_settlement, A.FINANCE), "settings": (_settings, A.ADMINISTRATION),
    "profile": (_profile, A.EMPLOYEES),
}


@pytest.mark.parametrize("name", INPUT_PAGES)
def test_entered_content_is_offered_the_new_data(desktop, monkeypatch, no_pause, name) -> None:
    open_page, area = INPUT_PAGES[name]
    window = desktop("admin")
    page, enter, content = open_page(window)
    line = window.window.new_data_line
    stored = content()
    reloads = _reloads(window, monkeypatch)
    _others_change(window, area)
    _wait(lambda: reloads)  # nothing entered yet
    assert not line.isVisible() and not page.has_unsaved_input()

    enter()
    reloads.clear()
    _others_change(window, area)
    _wait(line.isVisible)
    QTest.qWait(600)
    assert line.text() == NEW_DATA_TEXT and reloads == [] and content() == "Counted"

    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *_a, **_k: QMessageBox.StandardButton.No
    ))
    line.reload_button.click()
    assert content() == "Counted" and line.isVisible()
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *_a, **_k: QMessageBox.StandardButton.Yes
    ))
    line.reload_button.click()
    assert content() == stored and not line.isVisible() and not page.has_unsaved_input()
    QTest.qWait(400)
    assert reloads == []


@pytest.mark.parametrize("name", INPUT_PAGES)
def test_entered_content_survives_a_failed_reload(broken, no_pause, name) -> None:
    open_page, area = INPUT_PAGES[name]
    _page, enter, content = open_page(broken)
    line = broken.window.new_data_line
    enter()
    _others_change(broken, area)
    _wait(line.isVisible)
    broken.lose_connection()
    broken.messages.clear()
    line.reload_button.click()
    assert content() == "Counted" and line.isVisible()
    assert [title for title, _text in broken.messages] == ["Tải lại"]  # the question only


def test_the_page_reads_by_itself_once_the_input_is_taken_back(
    desktop, monkeypatch, no_pause,
) -> None:
    window = desktop("admin")
    page = window.open_finance("settlement")
    before = page.comment_edit.toPlainText()
    page.comment_edit.setPlainText("Counted")
    reloads = _reloads(window, monkeypatch)
    _others_change(window, A.FINANCE)
    _wait(window.window.new_data_line.isVisible)
    page.comment_edit.setPlainText(before)
    _wait(lambda: reloads)
    assert not window.window.new_data_line.isVisible()


def test_the_line_belongs_to_the_page_with_the_input(desktop, monkeypatch, no_pause) -> None:
    window = desktop("admin")
    page, enter, content = _settings(window)
    enter()
    _others_change(window, A.ADMINISTRATION)
    line = window.window.new_data_line
    _wait(line.isVisible)
    window.open_page("student", "students")
    _wait(lambda: not line.isVisible())
    window.open_page("admin", "settings")
    _wait(line.isVisible)
    assert content() == "Counted" and page.has_unsaved_input()


def _session_dialog(window) -> SessionDetailDialog:
    main = window.window
    dialog = SessionDetailDialog(
        main._session_service, main._note_service, main._highlight_service,
        main._student_service, main._class_service, main._attendance_service,
        window.ids.session, parent=main,
    )
    dialog.attendance_widget.set_write_guard(lambda: True)
    dialog.refresh_completion_controls()
    dialog.open()
    return dialog


def test_a_lesson_being_entered_loses_nothing(desktop, monkeypatch, no_pause) -> None:
    window = desktop("teacher")
    window.open_class(window.ids.class_)
    reloads = _reloads(window, monkeypatch)
    dialog = _session_dialog(window)
    assert not dialog.has_unsaved_input() and not dialog.new_data_line.isVisible()
    notes = dialog.attendance_widget._note_edits
    stored = notes[0].text()
    notes[0].setText("Late bus")
    assert dialog.has_unsaved_input()
    with window.factory.begin() as db:
        student = dialog.attendance_widget._students[0].id
        db.query(Attendance).filter_by(
            session_id=window.ids.session, student_id=student,
        ).update({"teacher_note": "From somebody else"})

    _others_change(window, A.STUDENTS)
    QTest.qWait(100)
    assert not dialog.new_data_line.isVisible(), "the dialog shows no student data"
    _others_change(window, A.SESSIONS)
    _wait(dialog.new_data_line.isVisible)
    QTest.qWait(400)
    assert notes[0].text() == "Late bus" != stored and reloads == []

    dialog.new_data_line.reload_button.click()
    assert dialog.attendance_widget._note_edits[0].text() == "From somebody else"
    assert not dialog.new_data_line.isVisible() and not dialog.has_unsaved_input()
    dialog.close()
    _wait(lambda: reloads == ["ClassDetailPage"])


def test_a_teaching_note_being_written_is_offered_the_new_one(desktop, no_pause) -> None:
    window = desktop("teacher")
    dialog = _session_dialog(window)
    edit = dialog.note_widget.homework_edit
    edit.setPlainText("Page 99")
    _others_change(window, A.SESSIONS)
    _wait(dialog.new_data_line.isVisible)
    assert edit.toPlainText() == "Page 99"
    dialog.new_data_line.reload_button.click()
    assert edit.toPlainText() != "Page 99" and not dialog.has_unsaved_input()
    dialog.close()


def test_a_lesson_stays_when_the_new_data_cannot_be_read(broken, no_pause) -> None:
    dialog = _session_dialog(broken)
    dialog.attendance_widget._note_edits[0].setText("Late bus")
    dialog.note_widget.homework_edit.setPlainText("Page 99")
    _others_change(broken, A.SESSIONS)
    _wait(dialog.new_data_line.isVisible)
    broken.lose_connection()
    dialog.new_data_line.reload_button.click()
    assert dialog.attendance_widget._note_edits[0].text() == "Late bus"
    assert dialog.note_widget.homework_edit.toPlainText() == "Page 99"
    assert "Chưa tải lại được: mất kết nối" in dialog.new_data_line.text()
    broken.restore_connection()
    QTest.qWait(50)  # after an outage the calls of the same action are not sent
    dialog.new_data_line.reload_button.click()
    assert not dialog.has_unsaved_input(), dialog.new_data_line.text()
    dialog.close()


def test_the_own_profile_in_its_window_offers_the_new_data(desktop, no_pause) -> None:
    window = desktop("admin")
    main = window.window
    shell = main.employee_workspace
    with window.factory() as db:
        employee_id = db.query(Employee.id).first()[0]
    window.open_page("employee", "employees")
    listing = shell.list_page
    dialog = LazyEmployeeProfileDialog(
        listing.s, listing.ds, listing.ss, listing.wts,
        listing.s.get_employee(employee_id), main, editable=True,
    )
    dialog.open()
    dialog.phone.setText("Counted")
    _others_change(window, A.EMPLOYEES)
    _wait(dialog.new_data_line.isVisible)
    assert dialog.phone.text() == "Counted"
    dialog.new_data_line.reload_button.click()
    assert dialog.phone.text() != "Counted" and not dialog.new_data_line.isVisible()
    dialog.close()
