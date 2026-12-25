"""One working day, from sign-in to sign-out, for each role that teaches."""

from __future__ import annotations

import httpx
import pytest
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QPushButton
from sqlalchemy import select

from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.enrollment import Enrollment
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.models.timeline_event import TimelineEvent
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.parents.parent_dialog import ParentDialog
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.session.session_dialog import SessionDialog
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager_server.auth.models import AuthSession
from desktop_app import button
from test_rpc_reads import PASSWORD

NEW_STUDENT, NEW_PARENT, NEW_CLASS = "Zoe Newcomer", "Parent Of Zoe", "E2E-101"
SECOND_STUDENT = "Bulk 03"


def _texts(widget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def _new_student(dialog) -> None:
    dialog.full_name_edit.setText(NEW_STUDENT)
    dialog.save_btn.click()


def _new_parent(dialog) -> None:
    dialog.name_edit.setText(NEW_PARENT)
    dialog.phone_edit.setText("0900000001")
    dialog.primary_check.setChecked(True)
    dialog.save_btn.click()


def _new_class(dialog) -> None:
    dialog.name_edit.setText(NEW_CLASS)
    dialog.course_edit.setText("Python")
    dialog.duration_months_spin.setValue(3)
    dialog.sessions_per_week_spin.setValue(1)
    dialog.planned_sessions_spin.setValue(12)
    dialog.course_fee_spin.setValue(900_000)
    dialog.save_btn.click()


def _enroll_two(dialog) -> None:
    items = [dialog.available_list.item(row) for row in range(dialog.available_list.count())]
    chosen = [
        item for item in items if item.text().startswith((NEW_STUDENT, SECOND_STUDENT))
    ]
    assert len(chosen) == 2
    for item in chosen:
        item.setSelected(True)
    dialog.enroll_btn.click()
    assert dialog.enrolled_list.count() == 2
    button(dialog, "Done").click()


def _confirm_price(dialog) -> None:
    dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()


def _new_lesson(dialog) -> None:
    dialog.title_edit.setText("First lesson")
    dialog.save_btn.click()


def _teach(dialog) -> None:
    attendance = dialog.attendance_widget
    assert attendance.table.rowCount() == 2
    attendance.mark_all_btn.click()
    attendance.save_btn.click()
    dialog.note_widget.create_btn.click()
    dialog.note_widget.lesson_content_edit.setPlainText("Variables")
    dialog.note_widget.homework_edit.setPlainText("Page 12")
    dialog.close_btn.click()
    assert not dialog.isVisible()


def _read_the_lesson(dialog) -> None:
    assert dialog.note_widget.lesson_content_edit.toPlainText() == "Variables"
    assert dialog.note_widget.homework_edit.toPlainText() == "Page 12"
    assert "Completed" in dialog.status_label.text()
    combos = dialog.attendance_widget._status_combos
    assert [combo.currentText() for combo in combos.values()] == ["Present", "Present"]
    dialog.close_btn.click()


@pytest.mark.parametrize("username", ("manager", "teacher"))
def test_a_working_day(app, server, database, username) -> None:
    created: dict[str, int] = {}

    def one(statement) -> int:
        with database.factory() as db:
            return db.scalars(statement).one()

    def work(app) -> None:
        listing = app.open_students().list_page
        app.answer(StudentFormDialog, _new_student)
        listing.add_btn.click()
        student = created["student"] = one(
            select(Student.id).where(Student.full_name == NEW_STUDENT)
        )
        page = app.open_student(student)
        app.answer(ParentDialog, _new_parent)
        page.quick_actions.add_parent_btn.click()

        listing = app.open_classes().list_page
        app.answer(ClassFormDialog, _new_class)
        listing.add_btn.click()
        class_ = created["class"] = one(select(Class.id).where(Class.name == NEW_CLASS))
        assert class_ in [item.id for item in listing._classes]

        page = app.open_class(class_)
        app.answer(ClassEnrollmentDialog, _enroll_two)
        app.answer(EnrollmentPricingDialog, _confirm_price)
        button(page, "Enroll Student").click()
        app.settle()
        assert NEW_STUDENT in _texts(page.student_container)

        app.answer(SessionDialog, _new_lesson)
        page.add_session_btn.click()
        app.answer(SessionDetailDialog, _teach)
        view = page.schedule_widget.table.cellWidget(0, 6).findChildren(QPushButton)[0]
        view.click()

        # Leave the screens and read everything again from the server.
        app.window._go_home()
        page = app.open_student(student)
        assert NEW_STUDENT in _texts(page) and NEW_PARENT in _texts(page.parents_container)
        page.tab_widget.setCurrentWidget(page.enrollment_tab)
        assert NEW_CLASS in _texts(page.enrollment_widget)
        page.tab_widget.setCurrentWidget(page.attendance_widget)
        assert page.attendance_widget.table.rowCount() == 1
        assert page.attendance_widget.rate_label.text() == "Attendance rate: 100.0%"
        page = app.open_class(class_)
        app.answer(SessionDetailDialog, _read_the_lesson)
        page.schedule_widget.table.cellWidget(0, 6).findChildren(QPushButton)[0].click()
        created["token"] = app.window._backend.auth.access_token

    app.run(username, PASSWORD, work)

    assert [title for title, _text in app.boxes] == [
        "Success", "Xác nhận hoàn tất buổi học",
    ], app.boxes
    with database.factory() as db:
        lesson = db.scalars(select(Session).where(Session.class_id == created["class"])).one()
        assert lesson.status == "Completed"
        assert len(db.scalars(
            select(Attendance).where(Attendance.session_id == lesson.id)
        ).all()) == 2
        assert len(db.scalars(
            select(Enrollment).where(Enrollment.class_id == created["class"])
        ).all()) == 2
        actors = set(db.scalars(select(TimelineEvent.created_by).where(
            TimelineEvent.student_id == created["student"]
        )))
        assert actors == {username}
        # Signed out: nothing is left here, and the server ended the session.
        assert app.refresh_token is None
        assert all(item.revoked_at is not None for item in db.scalars(select(AuthSession)))
    answer = httpx.get(
        f"{server.url}/api/v1/auth/me", trust_env=False,
        headers={"Authorization": f"Bearer {created['token']}"},
    )
    assert answer.status_code == 401
