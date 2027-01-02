"""FEAT-021 (Issue #141): one window for the title, the dates and the attendance of a session."""

from __future__ import annotations

from datetime import timedelta

import httpx
import pytest
from PySide6.QtCore import QDate
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton, QTabWidget

from centermanager.core.clock import get_clock
from centermanager.models.attendance import Attendance
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.session_note import SessionNote
from centermanager.models.student_highlight import StudentHighlight
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from test_somebody_else_edited import CONFLICT, _SomebodyElse
from test_unsaved_line import _lines

UPDATE = "SessionService.update_session"
SAVE_SHEET = "AttendanceService.save_session_attendance"
COMPLETE = "SessionService.complete_scheduled_session"


def _row(window, key, model=Session) -> dict:
    with window.factory() as db:
        row = db.get(model, key)
        return {column.key: getattr(row, column.key) for column in model.__table__.columns}


def _marks(window, session_id: int) -> int:
    with window.factory() as db:
        return db.query(Attendance).filter_by(session_id=session_id).count()


def _without(server, role: str, *capabilities: str) -> None:
    with server[1].factory.begin() as db:
        row = db.query(Role).filter_by(name=role).one()
        row.permissions = [item for item in row.permissions if item.name not in capabilities]


def _refuse(window, monkeypatch, method: str) -> None:
    """The server refuses this one call; every other call works."""
    send = window.transport.request

    def request(verb, path, **kwargs):
        body = kwargs.get("json") or {}
        if f"{body.get('service')}.{body.get('method')}" == method:
            return httpx.Response(500, json={"error": {"type": "INTERNAL_ERROR"}})
        return send(verb, path, **kwargs)

    monkeypatch.setattr(window.transport, "request", request)


# --- Opening -------------------------------------------------------------------------


def test_opening_a_session_takes_two_calls(broken, monkeypatch) -> None:
    """Issue #141 allows three; it was twelve."""
    page = broken.open_class(broken.ids.class_)
    broken.restore_connection()
    seen = []
    monkeypatch.setattr(SessionDetailDialog, "exec", lambda d: seen.append(list(broken.calls)) or 0)
    page.schedule_widget._open_session_detail(broken.ids.session)
    assert seen == [["SessionService.get_session", "AttendanceService.get_session_sheet"]]
    assert broken.calls == seen[0], "closing it without a change reads nothing again"

    broken.calls.clear()
    broken.window.records.view_session(broken.ids.session, broken.window)
    assert len(seen[1]) == 2


def test_opening_from_the_monthly_report_does_not_read_the_class(broken, monkeypatch) -> None:
    broken.class_.navigate_to("monthly_attendance")
    broken.restore_connection()
    sheets = []
    monkeypatch.setattr(
        SessionDetailDialog, "exec", lambda d: sheets.append(d.attendance_widget.may_edit()) or 0)
    broken.class_._open_reported_session(broken.ids.class_, broken.ids.session)
    assert len(broken.calls) == 2 and sheets == [True]


def test_everything_is_on_one_screen_in_vietnamese(desktop) -> None:
    window = desktop("teacher")
    dialog = window.session_window(window.ids.session)
    dialog.show()
    QApplication.processEvents()
    assert dialog.width() <= 1366 and dialog.height() <= 768 - 60  # title bar and task bar
    assert dialog.findChildren(QTabWidget) == []
    shown = [item.text() for item in dialog.findChildren(QPushButton) if item.isVisible()]
    assert sorted(shown) == sorted(["Khác", "Tất cả có mặt", "Lưu", "Đóng"])
    labels = [item.text() for item in dialog.findChildren(QLabel) if item.isVisible()]
    assert {"Tiêu đề *", "Ngày *", "Giờ bắt đầu", "Giờ kết thúc", "Ngày dạy thực tế"} <= set(labels)
    assert dialog.attendance_widget.table.height() > dialog.height() / 2
    assert dialog.attendance_widget.count_label.text() == (
        "Có mặt: 1 · Đi muộn: 1 · Vắng: 0 · Vắng có phép: 0 · Chưa nhập: 2")
    dialog.attendance_widget.mark_all_btn.click()
    assert dialog.attendance_widget.count_label.text().startswith("Có mặt: 4 · ")
    dialog.done(0)

    due = window.session_window(window.ids.due_session)
    assert due.actual_date_field.isHidden() and not due.complete_btn.isHidden()


def test_a_session_with_only_a_topic_shows_the_topic(desktop) -> None:
    window = desktop("teacher")
    key = window.ids.second_session
    with window.factory.begin() as db:
        row = db.get(Session, key)
        row.title, row.lesson_topic = "", "Loops"
    page = window.open_class(window.ids.class_)
    table = page.schedule_widget.table
    titles = {table.item(row, 0).data(256): table.item(row, 3).text() for row in range(table.rowCount())}
    assert titles[key] == "Loops"
    dialog = window.session_window(key)
    assert dialog.title_edit.text() == "Loops"
    dialog.end_time_edit.setTime(dialog.end_time_edit.time().addSecs(600))
    dialog.start_time_edit.setTime(dialog.end_time_edit.time().addSecs(-3600))
    dialog.save_btn.click()
    assert window.messages == [] and not dialog.has_unsaved_input()
    assert (_row(window, key)["title"], _row(window, key)["lesson_topic"]) == ("", "Loops")


# --- Saving --------------------------------------------------------------------------


def test_what_the_window_no_longer_shows_stays_in_the_database(desktop) -> None:
    window = desktop("teacher")
    key = window.ids.session
    with window.factory.begin() as db:
        row = db.get(Session, key)
        row.lesson_topic, row.note = "Old topic", "Old note"

    def hidden() -> tuple:
        with window.factory() as db:
            note = db.query(SessionNote).filter_by(session_id=key).one()
            highlights = db.query(StudentHighlight).filter_by(session_id=key).all()
            return (
                _row(window, key)["lesson_topic"], _row(window, key)["note"],
                _row(window, note.id, SessionNote),
                [_row(window, item.id, StudentHighlight) for item in highlights],
            )

    before = hidden()
    assert before[:2] == ("Old topic", "Old note") and before[3]
    dialog = window.session_window(key)
    dialog.title_edit.setText("New title")
    dialog.attendance_widget.mark_all_btn.click()
    dialog.save_btn.click()
    assert _row(window, key)["title"] == "New title" and _marks(window, key) == 4
    assert dialog.result_label.text() == "Đã lưu thông tin buổi học và điểm danh."
    assert hidden() == before and window.messages == []


def test_only_what_changed_is_sent(broken) -> None:
    broken.restore_connection()
    dialog = broken.session_window(broken.ids.session)
    broken.calls.clear()
    dialog.save_btn.click()
    assert broken.calls == [] and dialog.result_label.text() == "Không có thay đổi để lưu."
    dialog.title_edit.setText("Loops")
    dialog.save_btn.click()
    assert broken.saved == [UPDATE]
    dialog.attendance_widget.mark_all_btn.click()
    dialog.save_btn.click()
    assert broken.saved == [UPDATE, SAVE_SHEET]


def test_a_typing_error_saves_nothing(broken) -> None:
    broken.restore_connection()
    dialog = broken.session_window(broken.ids.due_session)
    dialog.title_edit.setText("Loops")
    dialog.attendance_widget._status_combos[0].setCurrentIndex(1)
    broken.calls.clear()
    for button in (dialog.save_btn, dialog.complete_btn):
        broken.messages.clear()
        button.click()
        [(_title, text)] = broken.messages
        assert text.startswith("Hãy điểm danh đủ mọi học sinh") and broken.calls == []
    dialog.attendance_widget.mark_all_btn.click()
    for spoil, expected in (
        (lambda: dialog.start_time_edit.set_value(None), None),
        (lambda: dialog.title_edit.clear(), "Hãy nhập tiêu đề buổi học."),
    ):
        broken.messages.clear()
        spoil()
        if expected:
            dialog.save_btn.click()
            assert broken.messages == [("Chưa lưu", expected)] and broken.calls == []


def test_save_and_complete_saves_everything(desktop) -> None:
    window = desktop("teacher")
    key = window.ids.due_session
    dialog = window.session_window(key)
    dialog.title_edit.setText("Loops")
    dialog.attendance_widget.mark_all_btn.click()
    dialog.complete_btn.click()
    assert [title for title, _text in window.messages] == ["Hoàn thành buổi học"]
    assert "chưa điểm danh" not in window.messages[0][1]
    row = _row(window, key)
    assert (row["title"], row["status"]) == ("Loops", "Completed") and _marks(window, key) == 2
    assert dialog.result_label.text() == (
        "Đã lưu thông tin buổi học và điểm danh. Đã hoàn thành buổi học.")
    assert dialog.complete_btn.isHidden() and not dialog.actual_date_field.isHidden()
    assert not dialog.has_unsaved_input()


def test_completing_without_attendance_says_who_is_missing(desktop) -> None:
    window = desktop("teacher")
    dialog = window.session_window(window.ids.due_session)
    dialog.complete_btn.click()
    assert "Còn 2 học sinh chưa điểm danh" in window.messages[0][1]
    assert _row(window, window.ids.due_session)["status"] == "Completed"


def test_an_unconfirmed_completion_saves_nothing(desktop, monkeypatch) -> None:
    window = desktop("teacher")
    key = window.ids.due_session
    dialog = window.session_window(key)
    dialog.attendance_widget.mark_all_btn.click()
    monkeypatch.setattr(
        QMessageBox, "question", staticmethod(lambda *_args: QMessageBox.StandardButton.No))
    dialog.complete_btn.click()
    assert _row(window, key)["status"] == "Scheduled" and _marks(window, key) == 0
    assert dialog.has_unsaved_input()


def test_failed_attendance_does_not_complete_the_session(desktop, monkeypatch) -> None:
    window = desktop("teacher")
    key = window.ids.due_session
    dialog = window.session_window(key)
    dialog.show()
    dialog.title_edit.setText("Loops")
    dialog.attendance_widget.mark_all_btn.click()
    with monkeypatch.context() as patch:
        _refuse(window, patch, SAVE_SHEET)
        dialog.complete_btn.click()
    row = _row(window, key)
    assert (row["title"], row["status"]) == ("Loops", "Scheduled") and _marks(window, key) == 0
    assert dialog.result_label.text() == (
        "Đã lưu thông tin buổi học. Chưa lưu điểm danh. Buổi chưa hoàn thành.")
    assert _lines(dialog)[0].startswith("Chưa lưu điểm danh: máy chủ gặp lỗi")
    # Pressing it again sends the rest.
    dialog.complete_btn.click()
    assert _row(window, key)["status"] == "Completed" and _marks(window, key) == 2
    assert _lines(dialog) == []
    dialog.done(0)


def test_saved_attendance_is_named_when_the_completion_fails(desktop, monkeypatch) -> None:
    window = desktop("teacher")
    key = window.ids.due_session
    dialog = window.session_window(key)
    dialog.show()
    dialog.attendance_widget.mark_all_btn.click()
    with monkeypatch.context() as patch:
        _refuse(window, patch, COMPLETE)
        dialog.complete_btn.click()
    assert _row(window, key)["status"] == "Scheduled" and _marks(window, key) == 2
    assert dialog.result_label.isVisible()
    assert dialog.result_label.text() == "Đã lưu điểm danh. Buổi chưa hoàn thành."
    assert _lines(dialog)[0].startswith("Chưa hoàn thành buổi: máy chủ gặp lỗi")
    assert not dialog.has_unsaved_input()
    dialog.done(0)


def test_a_lost_answer_is_not_called_unsaved(broken) -> None:
    key = broken.ids.due_session
    dialog = broken.session_window(key)
    dialog.show()
    dialog.attendance_widget.mark_all_btn.click()
    broken.lose_answers_of_writes()
    dialog.complete_btn.click()
    assert _marks(broken, key) == 2 and _row(broken, key)["status"] == "Scheduled"
    assert dialog.result_label.text() == "Chưa chắc đã lưu điểm danh. Buổi chưa hoàn thành."
    dialog.done(0)


# --- Who may do what -----------------------------------------------------------------


def test_who_only_marks_attendance_cannot_change_the_session(server, desktop) -> None:
    window_before = desktop("teacher")  # restores the seeded roles first
    _without(server, "teacher", "lesson.update", "lesson.cancel")
    window = desktop("teacher")
    dialog = window.session_window(window_before.ids.due_session)
    assert not any(item.isEnabled() for item in dialog._info_widgets())
    assert not dialog.complete_btn.isEnabled() and not dialog.more_btn.isEnabled()
    dialog.attendance_widget.mark_all_btn.click()
    dialog.save_btn.click()
    assert _marks(window, window.ids.due_session) == 2 and window.messages == []


def test_who_only_looks_cannot_change_anything(server, desktop) -> None:
    desktop("teacher")
    _without(server, "teacher", "lesson.update", "lesson.cancel", "attendance.create")
    window = desktop("teacher")
    for dialog in (
        window.session_window(window.ids.due_session),
        window.session_window(window.ids.due_session, editable=False),
    ):
        sheet = dialog.attendance_widget
        assert not any(item.isEnabled() for item in (
            *dialog._info_widgets(), *sheet._status_combos, *sheet._time_edits, *sheet._note_edits,
            sheet.mark_all_btn, dialog.save_btn, dialog.complete_btn, dialog.more_btn))
    assert dialog.save_btn.isHidden() and dialog.complete_btn.isHidden()
    assert "(chỉ xem)" in dialog.windowTitle()


@pytest.mark.parametrize("status", ["Cancelled", "Postponed"])
def test_a_session_not_held_has_no_attendance_to_enter(desktop, status) -> None:
    window = desktop("admin")
    dialog = window.session_window(window.ids.due_session)
    dialog.status_actions[status].trigger()
    assert _row(window, window.ids.due_session)["status"] == status
    assert not dialog.attendance_widget.may_edit() and dialog.complete_btn.isHidden()
    if status == "Postponed":
        dialog.status_actions["Scheduled"].trigger()
        assert dialog.attendance_widget.may_edit() and not dialog.complete_btn.isHidden()
    else:
        assert dialog.more_btn.isHidden()


def test_the_status_waits_for_what_is_being_entered(desktop) -> None:
    window = desktop("admin")
    dialog = window.session_window(window.ids.due_session)
    dialog.title_edit.setText("Loops")
    dialog.status_actions["Cancelled"].trigger()
    assert "Hãy lưu nội dung đang nhập trước" in window.messages[0][1]
    assert _row(window, window.ids.due_session)["status"] == "Scheduled"


# --- Two people ----------------------------------------------------------------------


def _others(window, method: str, *args, **kwargs) -> None:
    _SomebodyElse(window, "admin").saves(method, (args, kwargs))


def test_completing_an_edited_session_does_not_overwrite_the_other_edit(broken) -> None:
    key = broken.ids.due_session
    broken.restore_connection()
    dialog = broken.session_window(key)
    dialog.show()
    dialog.title_edit.setText("Mine")
    dialog.attendance_widget.mark_all_btn.click()
    _others(broken, UPDATE, key, title="Theirs")
    dialog.complete_btn.click()
    row = _row(broken, key)
    assert (row["title"], row["status"]) == ("Theirs", "Scheduled") and broken.saved == []
    assert _lines(dialog) == [f"Chưa hoàn thành buổi: {CONFLICT}"]
    dialog.done(0)


def test_completing_with_only_attendance_keeps_the_other_title(broken) -> None:
    key = broken.ids.due_session
    dialog = broken.session_window(key)
    dialog.attendance_widget.mark_all_btn.click()
    _others(broken, UPDATE, key, title="Theirs")
    dialog.complete_btn.click()
    row = _row(broken, key)
    assert (row["title"], row["status"]) == ("Theirs", "Completed") and _marks(broken, key) == 2
    assert dialog.title_edit.text() == "Theirs"


def test_a_session_cancelled_by_somebody_else_is_not_completed(broken) -> None:
    key = broken.ids.due_session
    dialog = broken.session_window(key)
    dialog.attendance_widget.mark_all_btn.click()
    _others(broken, UPDATE, key, status="Cancelled")
    dialog.complete_btn.click()
    assert "“Đã hủy”" in broken.messages[0][1]
    assert _row(broken, key)["status"] == "Cancelled" and _marks(broken, key) == 0


# --- New, moved, closed --------------------------------------------------------------


def test_a_new_session_uses_the_same_window_without_a_sheet(desktop, monkeypatch) -> None:
    window = desktop("teacher")
    page = window.open_class(window.ids.class_)
    count = page.schedule_widget.table.rowCount()

    def fill(dialog) -> int:
        assert dialog.attendance_widget.isHidden() and dialog.complete_btn.isHidden()
        assert dialog.more_btn.isHidden()
        dialog.title_edit.setText("Brand new")
        dialog.save_btn.click()
        return dialog.result()

    monkeypatch.setattr(SessionDetailDialog, "exec", fill)
    page.add_session_btn.click()
    assert page.schedule_widget.table.rowCount() == count + 1
    with window.factory() as db:
        row = db.query(Session).filter_by(title="Brand new").one()
        assert (row.status, row.lesson_topic, row.note, row.actual_date) == (
            "Scheduled", None, None, None)


def test_a_session_moved_to_a_later_day_cannot_be_completed(desktop) -> None:
    window = desktop("teacher")
    dialog = window.session_window(window.ids.due_session)
    later = get_clock().today() + timedelta(days=3)
    dialog.date_edit.setDate(QDate(later.year, later.month, later.day))
    assert not dialog.complete_btn.isEnabled()
    assert "Chưa tới ngày học" in dialog.status_label.text()


def test_moving_a_session_reads_its_sheet_again(broken) -> None:
    """Who belongs to a session can depend on its day."""
    broken.restore_connection()
    dialog = broken.session_window(broken.ids.due_session)
    dialog.date_edit.setDate(dialog.date_edit.date().addDays(1))
    broken.calls.clear()
    dialog.save_btn.click()
    assert broken.calls[0] == UPDATE and "AttendanceService.get_session_sheet" in broken.calls
    assert dialog.result_label.text() == "Đã lưu thông tin buổi học."


@pytest.mark.parametrize("enter", [
    lambda dialog: dialog.title_edit.setText("Loops"),
    lambda dialog: dialog.date_edit.setDate(dialog.date_edit.date().addDays(1)),
    lambda dialog: dialog.attendance_widget.mark_all_btn.click(),
], ids=["title", "date", "attendance"])
@pytest.mark.parametrize("close", [
    lambda dialog: dialog.close_btn.click(), lambda dialog: dialog.close(),
], ids=["button", "window"])
def test_closing_asks_about_unsaved_input(desktop, monkeypatch, enter, close) -> None:
    window = desktop("teacher")
    dialog = window.session_window(window.ids.due_session)
    dialog.show()
    close(dialog)
    assert not dialog.isVisible() and window.messages == [], "nothing entered, nothing asked"

    asked = []

    def answer(button) -> None:
        def question(_parent, title, _text, _buttons, default):
            asked.append((title, default))
            return button
        monkeypatch.setattr(QMessageBox, "question", staticmethod(question))

    dialog.show()
    enter(dialog)
    answer(QMessageBox.StandardButton.No)
    close(dialog)
    assert dialog.isVisible() and dialog.has_unsaved_input()
    answer(QMessageBox.StandardButton.Yes)
    close(dialog)
    assert not dialog.isVisible()
    assert asked == [("Chưa lưu buổi học", QMessageBox.StandardButton.No)] * 2
