"""What becomes of a click when more happens before the server has answered (Issue #142)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta, timezone

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QMessageBox, QWidget,
)
from sqlalchemy import update

from centermanager.models.student import Student
from centermanager.ui.background_action import SHOW_WAITING_AFTER_MS
from centermanager.ui.find_widgets import widgets_in
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.student_workspace.notes_widget import NoteDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager_server.auth.models import AuthSession
from desktop_app import DesktopApp, until
from test_outages import CREATE, _count, _expire_access_token
from test_rpc_reads import PASSWORD

AWAY = 0.15
FAR_AWAY = 0.4
SEARCH = "StudentOverviewService.list_student_page"


@pytest.fixture
def far_app(link) -> DesktopApp:
    app = DesktopApp(link(round_trip=FAR_AWAY).url)
    app.waits_after_clicks = False
    return app


def _stand_ins() -> list[QWidget]:
    return [
        item for item in QApplication.topLevelWidgets()
        if item.objectName() == "DialogStandIn" and item.isVisible()
    ]


def _done_notes(app: DesktopApp) -> list[str]:
    return [
        item.text for item in widgets_in(app.window, QWidget)
        if item.objectName() == "ActionDoneNote" and item.isVisible()
    ]


def _mouse(widget: QWidget) -> None:
    """A click that goes to whatever lies there, as from Windows."""
    window = widget.window()
    place = widget.mapTo(window, widget.rect().center())
    QTest.mouseClick(window.childAt(place) or window, Qt.MouseButton.LeftButton, pos=(
        (window.childAt(place) or window).mapFrom(window, place)))


def test_two_quick_clicks_save_once(far_app, database) -> None:
    def save(dialog) -> None:
        dialog.full_name_edit.setText("Once Only")
        for _ in range(2):
            _mouse(dialog.save_btn)
        QTest.keyClick(QApplication.focusWidget() or dialog, Qt.Key.Key_Return)
        QTest.qWait(SHOW_WAITING_AFTER_MS + 60)
        assert dialog.save_btn.text() == "Đang lưu…" and not dialog.save_btn.isEnabled()
        assert dialog.full_name_edit.text() == "Once Only"
        _mouse(dialog.save_btn)
        # Neither typed into nor closed while nobody knows what becomes of it.
        QTest.keyClicks(QApplication.focusWidget() or dialog, "x")
        QTest.keyClick(QApplication.focusWidget() or dialog, Qt.Key.Key_Escape)
        dialog.close()
        assert dialog.isVisible() and dialog.full_name_edit.text() == "Once Only"
        far_app.settle()
        assert not dialog.isVisible()

    def work(app) -> None:
        page = app.open_students().list_page
        app.answer(StudentFormDialog, save)
        app.start_action()
        page.add_btn.click()
        app.settle()
        assert app.transport.sent.count(CREATE) == 1
        assert _done_notes(app) == [], "this form has a message of its own"

    far_app.run("manager", PASSWORD, work)
    assert far_app.boxes == [] and _count(database, "Once Only") == 1


def test_a_form_without_a_message_says_for_a_moment_that_it_is_saved(link, database) -> None:
    app = DesktopApp(link(round_trip=AWAY).url)

    def write(dialog) -> None:
        dialog.content_edit.setPlainText("Entered")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    def work(app) -> None:
        page = app.open_student(database.ids.student)
        app.answer(NoteDialog, write)
        page.notes_widget.add_btn.click()
        app.settle()
        assert _done_notes(app) == ["Đã lưu"]
        until(lambda: _done_notes(app) == [], 5)

    app.run("manager", PASSWORD, work)
    assert app.boxes == []


def test_quick_typing_ends_with_the_last_letters(far_app, database) -> None:
    def work(app) -> None:
        page = app.open_students().list_page
        everybody = page.data_table.total_rows
        field = page.search_bar.search_input
        app.start_action()
        for letters in ("B", "Bu", "Bulk 0", "Bulk 03"):
            field.setText(letters)
            QTest.qWait(page._search_debounce.interval() + 30)  # each one is sent
        rows = page.data_table.table
        assert rows.rowCount() > 1, "the old rows stay"
        app.settle()
        assert app.transport.sent.count(SEARCH) == 4
        assert page.data_table.total_rows == rows.rowCount() == 1 < everybody
        assert any("Bulk 03" in rows.item(0, n).text()
                   for n in range(rows.columnCount()) if rows.item(0, n))
        assert field.text() == "Bulk 03"

    far_app.run("manager", PASSWORD, work)
    assert far_app.boxes == []


def test_a_dialog_closed_before_its_data_came_stays_closed(far_app, database) -> None:
    def work(app) -> None:
        page = app.open_students().list_page
        page._edit_student(database.ids.student)
        assert _stand_ins() == []
        QTest.qWait(SHOW_WAITING_AFTER_MS + 60)
        (stand_in,) = _stand_ins()
        assert stand_in.windowTitle() == "Sửa hồ sơ học sinh"
        stand_in.close()
        QTest.qWait(round(FAR_AWAY * 1000) + 200)
        assert _stand_ins() == [] and QApplication.activeModalWidget() is None
        # The next one opens as usual.
        app.answer(StudentFormDialog, QDialog.reject)
        page._edit_student(database.ids.student)
        app.settle()

    far_app.run("manager", PASSWORD, work)
    assert far_app.boxes == []


def test_the_list_keeps_its_place_after_a_save(link, database) -> None:
    with database.factory.begin() as db:
        db.add_all(
            Student(student_code=f"HS-P{n:03d}", full_name=f"Pupil {n:03d}", status="Active")
            for n in range(60)
        )
    app = DesktopApp(link(round_trip=AWAY).url)

    def rename(dialog) -> None:
        dialog.full_name_edit.setText("Renamed")
        dialog.save_btn.click()
        assert not dialog.isVisible(), app.boxes

    def work(app) -> None:
        page = app.open_students().list_page
        table = page.data_table.table
        row = min(30, table.rowCount() - 5)
        student = page.data_table.row_data(row)["_id"]
        table.selectRow(row)
        table.verticalScrollBar().setValue(table.verticalScrollBar().maximum() // 2)
        place = table.verticalScrollBar().value()
        assert place > 0
        app.start_action()
        app.answer(StudentFormDialog, rename)
        page._edit_student(student)
        app.settle()
        QTest.qWait(50)
        assert SEARCH in app.transport.sent, "read again"
        assert table.verticalScrollBar().value() == place
        (selected,) = table.selectionModel().selectedRows()
        assert page.data_table.row_data(selected.row())["_id"] == student

    app.run("manager", PASSWORD, work)
    assert app.boxes == []


def test_connection_lost_during_a_save(far_app, server, database) -> None:
    shown: list[str] = []

    def read(box) -> None:
        shown.append(box.text())
        next(item for item in box.buttons() if item.text() == "Đóng").click()

    def save(dialog) -> None:
        dialog.full_name_edit.setText("Kept Here")
        far_app.answer(QMessageBox, read)
        dialog.save_btn.click()
        server.stop()
        far_app.settle()
        assert dialog.isVisible() and dialog.save_btn.isEnabled()
        assert dialog.full_name_edit.text() == "Kept Here"
        # It was on its way, so nobody knows whether it has arrived.
        assert dialog.unsaved_line.text() == OUTCOME_UNKNOWN_TEXT
        server.start()
        dialog.reject()

    def work(app) -> None:
        page = app.open_students().list_page
        app.answer(StudentFormDialog, save)
        page.add_btn.click()
        app.settle()
        assert app.transport.sent.count(CREATE) == 1
        assert _done_notes(app) == []

    far_app.run("manager", PASSWORD, work)
    assert shown == [OUTCOME_UNKNOWN_TEXT] and far_app.boxes == [], "one message"


def test_session_expired_during_a_save(far_app, database) -> None:
    def save(dialog) -> None:
        dialog.full_name_edit.setText("After Sign In")
        _expire_access_token(far_app)
        with database.factory.begin() as db:
            db.execute(update(AuthSession).values(
                expires_at=datetime.now(timezone.utc) - timedelta(days=1)))
        far_app.sign_in_with("manager", PASSWORD)
        dialog.save_btn.click()
        far_app.settle()
        # The form says so and keeps everything; signed in again, it can be saved.
        assert dialog.isVisible() and dialog.full_name_edit.text() == "After Sign In"
        assert dialog.unsaved_line.text().startswith("Chưa lưu: phiên đăng nhập đã hết hạn.")
        until(lambda: "/api/v1/auth/me" in far_app.transport.sent)
        QTest.qWait(100)
        dialog.save_btn.click()
        far_app.settle()
        assert not dialog.isVisible()

    def work(app) -> None:
        page = app.open_students().list_page
        app.start_action()
        app.answer(StudentFormDialog, save)
        page.add_btn.click()
        app.settle()
        assert app.transport.sent.count("/api/v1/auth/login") == 1, "one dialog"

    far_app.run("manager", PASSWORD, work)
    assert far_app.boxes == [] and _count(database, "After Sign In") == 1


@pytest.mark.parametrize("leave, button_text", (
    ("sign out", "Vẫn đăng xuất"), ("close", "Vẫn đóng"),
))
def test_leaving_during_a_write(far_app, database, leave, button_text) -> None:
    asked: list[str] = []

    def go_anyway(box) -> None:
        asked.append(box.text())
        next(item for item in box.buttons() if item.text() == button_text).click()

    def work(app) -> None:
        page = app.open_student(database.ids.student)
        page.notes_widget._delete_note(database.ids.note)
        QTest.qWait(30)
        app.answer(QMessageBox, go_anyway)
        if leave == "sign out":
            app.window.global_sidebar.foot.sign_out_button.click()
        else:
            app.window.close()
        until(lambda: not app.window.isVisible(), 10)
        QTest.qWait(round(FAR_AWAY * 1000) + 300)  # the answer comes when nobody waits

    if leave == "sign out":
        # Nothing of the last user's action is left to hold up this one.
        far_app.then_sign_in_as("teacher", PASSWORD, lambda app: app.open_students())
    far_app.run("manager", PASSWORD, work)
    (question,) = asked
    assert "- Đang xóa…" in question
    assert "Traceback" not in far_app.log
    assert [item.name for item in threading.enumerate() if item.name == "action"] == []
    # Before the click the note was to be deleted; afterwards nobody reports anything.
    assert [title for title, _text in far_app.boxes] == ["Xóa ghi chú"]
