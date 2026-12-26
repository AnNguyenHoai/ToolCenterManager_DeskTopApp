"""FEAT-006 (Issue #97): the label of a session, the monthly list and the way to its sheet."""

from __future__ import annotations

import pytest
from PySide6.QtWidgets import QApplication, QPushButton

from centermanager.models.attendance import Attendance
from centermanager.models.session import Session
from centermanager.ui.session.session_attendance_widget import SessionAttendanceWidget
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog


def _page(window):
    window.window._on_workspace_selected("class")
    window.class_.navigate_to("monthly_attendance")
    page = window.class_.monthly_attendance_page
    page.year.setValue(window.ids.lesson_day.year)
    page.month.setValue(window.ids.lesson_day.month)
    page.refresh()
    return page


def _label(window, session_id: int) -> str:
    table = window.class_.detail_page.schedule_widget.table
    for row in range(table.rowCount()):
        if table.item(row, 0).data(256) == session_id:
            return table.item(row, 5).text()
    raise AssertionError(session_id)


@pytest.fixture
def forgotten(server, desktop):
    """The seeded session is completed, and nobody has been marked."""
    def open_as(username: str):
        window = desktop(username)
        with window.factory.begin() as db:
            db.get(Session, window.ids.session).status = "Completed"
            db.query(Attendance).filter_by(session_id=window.ids.session).delete()
        return window

    return open_as


def test_the_teacher_finds_and_marks_a_forgotten_session(forgotten, monkeypatch) -> None:
    window = forgotten("teacher")
    session_id = window.ids.session
    window.open_class(window.ids.class_)
    assert _label(window, session_id).startswith("Completed · Thiếu điểm danh: ")
    page = _page(window)
    count = len(page._sessions)
    row = next(n for n, item in enumerate(page._sessions) if item["session_id"] == session_id)
    assert page.tabs.tabText(1) == f"Buổi thiếu điểm danh ({count})"
    assert "VND" not in "".join(str(value) for item in page._sessions for value in item.values())
    assert not page.open_session_btn.isEnabled()
    page.tabs.setCurrentIndex(1)
    page.session_table.table.selectRow(row)
    assert page.open_session_btn.isEnabled()

    opened = []

    def mark(dialog) -> int:
        opened.append(dialog._session_id)
        sheet = dialog.findChild(SessionAttendanceWidget)
        assert sheet.save_btn.isEnabled()
        sheet.mark_all_btn.click()
        sheet.save_btn.click()
        return 0

    monkeypatch.setattr(SessionDetailDialog, "exec", mark)
    page.open_session_btn.click()
    QApplication.processEvents()
    assert opened == [session_id]
    # The report stays in front, without the session that is complete now.
    assert window.class_.visible_page() is page
    assert session_id not in {item["session_id"] for item in page._sessions}
    assert page.tabs.tabText(1) == f"Buổi thiếu điểm danh ({count - 1})"
    window.open_class(window.ids.class_)
    assert _label(window, session_id) == "Completed"


def test_a_double_click_opens_the_session(forgotten, monkeypatch) -> None:
    window = forgotten("admin")
    page = _page(window)
    opened = []
    monkeypatch.setattr(SessionDetailDialog, "exec", lambda d: opened.append(d._session_id) or 0)
    page.session_table.row_double_clicked.emit(0)
    assert opened == [page._sessions[0]["session_id"]]
    assert isinstance(page.open_session_btn, QPushButton) and window.messages == []
