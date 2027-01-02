"""TECH-109d (D-018): what one user saves appears on the screen of the other by itself."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

import centermanager.ui.auto_refresh as auto_refresh
from centermanager.models.income import Income
from centermanager.models.student import Student
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from test_rpc_reads import PASSWORD

# Issue #78: the change is on the other screen within 10 seconds.
SOON = 10


def _wait(condition, seconds: float = SOON) -> float:
    """Let the application run until the condition holds; how long that took."""
    started = time.monotonic()
    while not condition():
        assert time.monotonic() - started < seconds, "the screen has not changed"
        QTest.qWait(20)
    return time.monotonic() - started


def _shown(table) -> str:
    return "\n".join(
        table.item(row, column).text()
        for row in range(table.rowCount()) for column in range(table.columnCount())
        if table.item(row, column) is not None
    )


def _open(app, workspace: str, page_id: str):
    app.window._on_workspace_selected(workspace)
    shell = getattr(app.window, f"{workspace}_workspace")
    shell.navigate_to(page_id)
    app.settle()
    return app.window.visible_page()


@pytest.mark.parametrize(("author", "request_", "workspace", "page_id", "text"), [
    ("manager", "student", "student", "students", "Renamed by somebody else"),
    ("manager", "class", "class", "classes", "Opened by somebody else"),
    ("manager", "income", "finance", "income", "111,000"),
    ("manager", "expense", "finance", "expense", "222,000"),
    ("teacher", "registration", "employee", "registrations", "4.00"),
])
def test_what_another_user_saves_appears_by_itself(
    app, start_other, database, author, request_, workspace, page_id, text,
) -> None:
    other = start_other(author)
    other.wait()

    def look(app) -> None:
        if request_ == "income":
            with database.factory() as db:
                day = db.get(Income, database.ids.income).payment_date
            app.open_finance("income", day)
        page = _open(app, workspace, page_id)
        if request_ == "student":
            page.search_bar.setText("HS-MAIN")  # among more than one page of students
            _wait(lambda: page.data_table.total_rows == 1)
        table = page.table if workspace == "employee" else page.data_table.table
        assert text not in _shown(table)
        other.edits(request_)
        # From here on the user of this window only looks.
        _wait(lambda: text in _shown(table))
        assert not app.window.new_data_line.isVisible()

    app.run("admin", PASSWORD, look)
    other.closes()
    assert app.boxes == []


def test_the_second_page_with_a_filter_and_a_selected_row_stays(
    app, somebody_else, database,
) -> None:
    with database.factory.begin() as db:
        db.add_all(
            Student(student_code=f"Z{n}", full_name=f"Zebra {n}") for n in range(100, 145)
        )
        db.get(Student, database.ids.student).full_name = "Zebra 000"
    somebody_else.wait()

    def look(app) -> None:
        page = app.open_students().list_page
        data_table, table = page.data_table, page.data_table.table
        page.search_bar.setText("Zebra")
        _wait(lambda: data_table.total_rows == 46)
        data_table._next_page()
        app.settle()
        assert data_table.current_page == 2
        table.selectRow(5)
        chosen = table.item(5, 0).data(Qt.ItemDataRole.UserRole)
        somebody_else.edits("student")  # no longer a zebra
        _wait(lambda: data_table.total_rows == 45)
        app.settle()
        assert data_table.current_page == 2 and page.search_bar.text() == "Zebra"
        assert [
            table.item(index.row(), 0).data(Qt.ItemDataRole.UserRole)
            for index in table.selectionModel().selectedRows()
        ] == [chosen]

    app.run("teacher", PASSWORD, look)
    somebody_else.closes()


def test_attendance_being_entered_keeps_every_letter(app, somebody_else, database) -> None:
    somebody_else.wait()
    page_reads = "ClassService.get_class_with_details"

    def enter(dialog) -> None:
        note = dialog.attendance_widget._note_edits[0]
        note.setFocus()
        for number, letter in enumerate("Late, the bus broke down"):
            if number == 5:
                somebody_else.starts("student")  # the class page behind shows students
            QTest.keyClicks(note, letter)
            QTest.qWait(300)
        assert note.text().endswith("Late, the bus broke down")
        assert page_reads not in app.transport.sent
        dialog.reject()

    def work(app) -> None:
        page = app.open_class(database.ids.class_)
        app.answer(SessionDetailDialog, enter)
        app.start_action()
        page.schedule_widget._open_session_detail(database.ids.session)
        app.settle()  # the dialog opens when its data is there; until it is closed
        somebody_else.wait()
        _wait(lambda: page_reads in app.transport.sent)  # when the dialog is closed

    app.run("teacher", PASSWORD, work)
    somebody_else.closes()


def test_twenty_writes_in_a_row_make_one_refresh_in_five_seconds(
    app, somebody_else, database,
) -> None:
    somebody_else.wait()
    read = "StudentOverviewService.list_student_page"
    times: list[float] = []

    def look(app) -> None:
        app.open_students()
        reload = app.window.reload_current_page

        def count() -> None:
            times.append(time.monotonic())
            reload()

        app.window.reload_current_page = count
        app.start_action()
        for _ in range(3):
            somebody_else.starts("20 notes")
            QTest.qWait(2500)
            somebody_else.wait()
        _wait(lambda: times)
        QTest.qWait(6000)
        assert len(times) == app.transport.sent.count(read)

    app.run("teacher", PASSWORD, look)
    somebody_else.closes()
    assert 1 <= len(times) <= 4
    assert all(b - a >= auto_refresh.SECONDS_BETWEEN for a, b in zip(times, times[1:]))


def test_a_change_of_something_else_makes_no_call(app, somebody_else) -> None:
    somebody_else.wait()

    def look(app) -> None:
        app.open_students()
        QTest.qWait(500)
        app.start_action()
        somebody_else.edits("teacher")
        asked = app.transport.asked_for_changes
        _wait(lambda: app.transport.asked_for_changes >= asked + 2, 2 * SOON)
        QTest.qWait(500)
        assert app.transport.sent == []

    app.run("teacher", PASSWORD, look)
    somebody_else.closes()
