"""FEAT-021 (Issue #141), local app: what the session window saves, and what it says it saved."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QMessageBox
from sqlalchemy.orm import sessionmaker

from centermanager.core.clock import Clock, get_clock, set_clock
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.database.engine import create_engine_for_path
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session, session_title
from centermanager.models.student import Student
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassService
from centermanager.services.permission_service import PermissionService
from centermanager.services.session_service import SessionService
from centermanager.services.timeline_service import TimelineService
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog

TODAY = date(2026, 12, 26)
NOTHING_HIDDEN_CHANGED = {"lesson_topic": "Old topic", "note": "Old note"}


@pytest.fixture
def center(tmp_path, qtbot, monkeypatch):
    shown: list[tuple[str, str]] = []
    for kind in ("warning", "critical", "information"):
        monkeypatch.setattr(QMessageBox, kind, staticmethod(
            lambda _parent, title, text, *_rest: shown.append((title, text))))
    asked: list[tuple[str, str]] = []

    def question(_parent, title, text, _buttons, default):
        assert default == QMessageBox.StandardButton.No
        asked.append((title, text))
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    previous = get_clock()
    set_clock(Clock(lambda: datetime.combine(TODAY, time(9)), lambda: TODAY))
    engine = create_engine_for_path(tmp_path / "center.db")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        class_ = Class(name="Python", status="ACTIVE", planned_sessions=4)
        students = [
            Student(student_code=f"HS{n}", full_name=f"Student {n}", status="ACTIVE")
            for n in range(7)
        ]
        db.add_all([class_, *students])
        db.flush()
        db.add_all(Enrollment(
            student_id=item.id, class_id=class_.id, start_date=TODAY - timedelta(days=30),
            status="ACTIVE", enrolled_from_session=1, enrolled_until_session=4, planned_sessions=4,
        ) for item in students)
        lesson = Session(
            class_id=class_.id, session_number=1, title="Lesson", scheduled_date=TODAY,
            status="Scheduled", **NOTHING_HIDDEN_CHANGED)
        db.add(lesson)
        db.flush()
        key = lesson.id
    sessions, attendance = SessionService(factory), AttendanceService(
        factory, TimelineService(factory), PermissionService(factory))
    state = SimpleNamespace(writing=True)

    def open_window(*, editable: bool = True) -> SessionDetailDialog:
        dialog = SessionDetailDialog(
            sessions, ClassService(factory), attendance, key,
            write_guard=(lambda: state.writing) if editable else None)
        qtbot.addWidget(dialog)
        return dialog

    def stored() -> dict:
        with factory() as db:
            row = db.get(Session, key)
            return {
                "title": row.title, "status": row.status, "lesson_topic": row.lesson_topic,
                "note": row.note, "marks": db.query(Attendance).count(),
            }

    def sign_in(*permissions: str):
        return CurrentUserContext(SimpleNamespace(
            id=1, username="user", full_name="User", is_active=True,
            role=SimpleNamespace(name="custom"), permissions=set(permissions)))

    with sign_in("lesson.view", "lesson.update", "attendance.view", "attendance.create"):
        yield SimpleNamespace(
            open=open_window, stored=stored, state=state, shown=shown, asked=asked,
            sign_in=sign_in, sessions=sessions, attendance=attendance)
    set_clock(previous)
    engine.dispose()


def _before(**changes) -> dict:
    return {"title": "Lesson", "status": "Scheduled", "marks": 0, **NOTHING_HIDDEN_CHANGED, **changes}


def _fail(monkeypatch, service, method: str) -> None:
    def refuse(*_args, **_kwargs):
        raise RuntimeError("disk full")
    monkeypatch.setattr(service, method, refuse)


def test_save_keeps_the_session_open_and_scheduled(center) -> None:
    dialog = center.open()
    dialog.title_edit.setText("Loops")
    dialog.attendance_widget.mark_all_btn.click()
    dialog.save_btn.click()
    assert center.stored() == _before(title="Loops", marks=7)
    assert center.asked == [] and center.shown == [], "saving asks nothing"
    assert not dialog.has_unsaved_input()


def test_save_and_complete(center) -> None:
    dialog = center.open()
    updates = []
    dialog.session_updated.connect(lambda: updates.append(1))
    dialog.attendance_widget.mark_all_btn.click()
    dialog.complete_btn.click()
    assert center.stored() == _before(status="Completed", marks=7)
    assert [title for title, _text in center.asked] == ["Hoàn thành buổi học"]
    assert dialog.complete_btn.isHidden() and updates == [1]


def test_the_error_names_what_was_saved(center, monkeypatch) -> None:
    dialog = center.open()
    dialog.title_edit.setText("Loops")
    dialog.attendance_widget.mark_all_btn.click()
    with monkeypatch.context() as patch:
        _fail(patch, center.attendance, "save_session_attendance")
        dialog.complete_btn.click()
    assert center.stored() == _before(title="Loops")
    assert center.shown.pop() == (
        "Chưa lưu điểm danh",
        "Đã lưu thông tin buổi học. Chưa lưu điểm danh. Buổi chưa hoàn thành.\n\ndisk full")
    with monkeypatch.context() as patch:
        _fail(patch, center.sessions, "complete_scheduled_session")
        dialog.complete_btn.click()
    assert center.stored() == _before(title="Loops", marks=7)
    assert center.shown.pop() == (
        "Chưa hoàn thành buổi", "Đã lưu điểm danh. Buổi chưa hoàn thành.\n\ndisk full")
    with monkeypatch.context() as patch:
        _fail(patch, center.sessions, "update_session")
        dialog.title_edit.setText("Again")
        dialog.save_btn.click()
    assert center.shown.pop() == ("Chưa lưu", "disk full")
    assert center.shown == []


def test_an_incomplete_sheet_is_refused_before_anything_is_saved(center) -> None:
    dialog = center.open()
    dialog.title_edit.setText("Loops")
    dialog.attendance_widget._status_combos[0].setCurrentIndex(1)
    dialog.complete_btn.click()
    [(_title, text)] = center.shown
    assert "Student 1, Student 2, Student 3, Student 4, Student 5 và 1 em khác" in text
    assert center.asked == [] and center.stored() == _before()


def test_nothing_is_marked_before_the_user_does(center) -> None:
    sheet = center.open().attendance_widget
    assert [combo.currentText() for combo in sheet._status_combos] == ["Chưa nhập"] * 7
    assert len(sheet.unmarked_students()) == 7 and not sheet.has_unsaved_input()


def test_without_the_right_to_write_everything_is_locked(center) -> None:
    center.state.writing = False
    for dialog in (center.open(), center.open(editable=False)):
        sheet = dialog.attendance_widget
        assert not any(item.isEnabled() for item in (
            *dialog._info_widgets(), *sheet._status_combos, *sheet._note_edits, sheet.mark_all_btn,
            dialog.save_btn, dialog.complete_btn, dialog.more_btn))


def test_a_lost_right_to_write_saves_nothing(center) -> None:
    dialog = center.open()
    dialog.title_edit.setText("Loops")
    center.state.writing = False
    dialog.complete_btn.click()
    assert center.stored() == _before() and "Start Editing" in center.shown[0][1]
    assert center.asked == [] and dialog.title_edit.text() == "Loops"


def test_permissions_count_in_the_local_app_too(center) -> None:
    with center.sign_in("lesson.view", "attendance.view", "attendance.create"):
        dialog = center.open()
        assert not any(item.isEnabled() for item in dialog._info_widgets())
        assert not dialog.complete_btn.isEnabled() and not dialog.more_btn.isEnabled()
        assert dialog.save_btn.isEnabled() and dialog.attendance_widget.may_edit()
    with center.sign_in("lesson.view", "attendance.view"):
        dialog = center.open()
        assert not dialog.save_btn.isEnabled() and not dialog.attendance_widget.may_edit()


@pytest.mark.parametrize(("title", "topic", "shown"), [
    ("Title", "Topic", "Title"), ("", "Topic", "Topic"), ("  ", " Topic ", "Topic"), ("", None, ""),
])
def test_the_topic_stands_in_for_a_missing_title(title, topic, shown) -> None:
    assert session_title(Session(title=title, lesson_topic=topic)) == shown
