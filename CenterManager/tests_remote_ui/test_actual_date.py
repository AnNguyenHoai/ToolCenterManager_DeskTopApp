"""BUG-039 (Issue #123) in client-server mode: dates that the forms used to make up."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from PySide6.QtCore import QDate

from centermanager.core.clock import get_clock, set_clock, zoned_clock
from centermanager.models.audit_log import AuditLog
from centermanager.models.employee import Employee
from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_timeline_event import TeacherTimelineEvent
from centermanager.models.timeline_event import TimelineEvent
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager.ui.teacher_workspace.teacher_form_dialog import TeacherFormDialog


def _row(window, model, key) -> dict:
    with window.factory() as db:
        row = db.get(model, key)
        return {column.key: getattr(row, column.key) for column in model.__table__.columns}


def _history(window) -> tuple:
    with window.factory() as db:
        return tuple(
            db.query(model).count() for model in (AuditLog, TimelineEvent, TeacherTimelineEvent))


def _save(form) -> bool:
    form.save_btn.click()
    return form.result() == form.DialogCode.Accepted


def test_a_session_created_for_a_later_day_cannot_be_completed_yet(desktop) -> None:
    window = desktop("admin")
    later = get_clock().today() + timedelta(days=14)
    form = window.session_window()
    form.title_edit.setText("Later lesson")
    form.date_edit.setDate(QDate(later.year, later.month, later.day))
    assert _save(form)
    with window.factory() as db:
        row = db.query(Session).filter_by(title="Later lesson").one()
        assert (row.scheduled_date, row.actual_date) == (later, None)
    form = window.session_window(row.id)
    assert not form.complete_btn.isHidden() and not form.complete_btn.isEnabled()
    assert "Chưa tới ngày học" in form.status_label.text()
    assert _row(window, Session, row.id)["status"] == "Scheduled"


def test_editing_the_title_makes_no_date_up(desktop) -> None:
    window = desktop("admin")
    key = window.ids.due_session
    before = _row(window, Session, key)
    assert before["actual_date"] is before["start_time"] is None
    form = window.session_window(key)
    form.title_edit.setText("Loops")
    form.save_btn.click()
    after = _row(window, Session, key)
    assert {name for name in before if before[name] != after[name]} == {
        "title", "updated_at"}


def test_a_coming_session_from_the_old_form_does_not_block_a_restore(desktop) -> None:
    window = desktop("admin")
    today = get_clock().today()
    service = window.window._enrollment_service
    with window.factory() as db:
        enrollment = db.get(Enrollment, window.ids.enrollment)
        class_id = enrollment.class_id
    service.withdraw(enrollment.id, today - timedelta(days=10))
    with window.factory.begin() as db:
        for row in db.query(Session).filter(
            Session.class_id == class_id, Session.status != "Completed"
        ):
            row.scheduled_date = today + timedelta(days=14)
            row.actual_date = today - timedelta(days=5)
    assert service.restore(enrollment.id, reason="Back").status == "ACTIVE"


def test_the_actual_date_is_corrected_after_the_session_is_completed(desktop) -> None:
    window = desktop("teacher")
    key = window.ids.due_session
    form = window.session_window(key)
    scheduled = _row(window, Session, key)["scheduled_date"]
    assert form.actual_date_field.isHidden()
    form.complete_btn.click()
    assert not form.actual_date_field.isHidden()
    assert form.actual_date_edit.value() == scheduled
    taught = scheduled - timedelta(days=1)
    form.actual_date_edit.setDate(QDate(taught.year, taught.month, taught.day))
    form.save_btn.click()
    row = _row(window, Session, key)
    assert (row["status"], row["actual_date"]) == ("Completed", taught)


def _employee_form(window, key):
    profile = window.open_employee(key)
    return profile, lambda: profile.save_btn.click()


def _session(window, key):
    form = window.session_window(key)
    return form, lambda: form.save_btn.click()


def _dialog(make):
    def open_form(window, key):
        form = make(window.window, key)

        def save() -> None:
            assert _save(form)

        return form, save
    return open_form


# Per form: the row, how it opens, and its boxes with the columns they show.
FORMS = {
    "session": (
        Session, "due_session", _session, {},
    ),
    "taught session": (
        Session, "second_session", _session, {},
    ),
    "employee": (
        Employee, "employee", _employee_form, {"dob": "date_of_birth", "hire": "hire_date"},
    ),
    "teacher": (
        Teacher, "teacher",
        _dialog(lambda w, key: TeacherFormDialog(w._teacher_service, key, w)),
        {"dob_edit": "date_of_birth", "join_date_edit": "join_date"},
    ),
    "student": (
        Student, "student",
        _dialog(lambda w, key: StudentFormDialog(w._student_service, key, w)),
        {"dob_edit": "date_of_birth"},
    ),
}


@pytest.mark.parametrize("name", FORMS)
def test_opening_and_saving_changes_nothing(desktop, name) -> None:
    model, id_name, open_form, boxes = FORMS[name]
    window = desktop("admin")
    key = getattr(window.ids, id_name)
    with window.factory.begin() as db:
        for column in boxes.values():
            setattr(db.get(model, key), column, None)
    before, history = _row(window, model, key), _history(window)
    form, save = open_form(window, key)
    assert {getattr(form, box).text().strip() for box in boxes} <= {""}
    save()
    assert _row(window, model, key) == before
    assert _history(window) == history
    assert window.messages == []


def test_the_form_uses_the_day_of_the_center(desktop) -> None:
    """0:30 at the center is still the day before for a computer on UTC."""
    window = desktop("admin")
    zone = ZoneInfo("Asia/Ho_Chi_Minh")
    today = get_clock().today()
    instant = datetime(today.year, today.month, today.day, 0, 30, tzinfo=zone)
    previous = get_clock()
    set_clock(zoned_clock(zone, lambda: instant.astimezone(timezone.utc)))
    try:
        form = window.session_window()
        assert form.date_edit.date().toPython() == today
        form.title_edit.setText("Midnight lesson")
        assert _save(form)
        with window.factory() as db:
            key = db.query(Session.id).filter_by(title="Midnight lesson").scalar()
        window.session_window(key).complete_btn.click()
        with window.factory() as db:
            row = db.get(Session, key)
            assert (row.scheduled_date, row.actual_date) == (today, today)
    finally:
        set_clock(previous)
