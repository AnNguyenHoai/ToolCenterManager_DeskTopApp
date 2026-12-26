"""Issue #96: what the screens say before a student is archived, a lesson cancelled
or an enrollment restored."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton

from centermanager.core.capabilities import Capability
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.student import Student
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.design_system.feedback import ConfirmationDialog
from centermanager.ui.session.session_dialog import SessionDialog
from test_rpc_reads import TODAY


@pytest.fixture
def factory(server):
    return server[1].factory


@pytest.fixture
def desktop(desktop, server):
    """As the fixture of conftest, plus "archivist": reception that may archive students."""
    def open_as(username: str):
        if username == "archivist":
            with server[1].factory.begin() as db:
                archive = db.query(Permission).filter_by(name=Capability.STUDENT_ARCHIVE.value).one()
                reception = db.query(Role).filter_by(name="reception").one()
                reception.permissions.append(archive)
            username = "reception"
        return desktop(username)

    return open_as


def _answer(monkeypatch, page, accepted: bool) -> list[str]:
    """Answer the confirmations of the student list; the questions it asked."""
    asked: list[str] = []

    def confirm(_title, message, _confirm_text, *, dangerous):
        asked.append(message)
        return accepted

    monkeypatch.setattr(page, "_confirm", confirm)
    return asked


@pytest.mark.parametrize("sees_amounts", [True, False])
def test_archiving_names_the_classes_that_end(desktop, factory, monkeypatch, sees_amounts) -> None:
    window = desktop("manager" if sees_amounts else "archivist")
    page = window.student.list_page
    student = window.ids.student
    asked = _answer(monkeypatch, page, accepted=False)
    page._archive_student(student)
    (question,) = asked
    assert "Student Main" in question and "• CLS001" in question
    assert "không tự mở lại ghi danh" in question
    assert ("còn nợ" in question or "còn dư" in question or "không nợ" in question) is sees_amounts
    with factory() as db:
        assert db.get(Student, student).status == "ACTIVE"

    _answer(monkeypatch, page, accepted=True)
    page._archive_student(student)
    with factory() as db:
        assert db.get(Student, student).status == "ARCHIVED"
        assert db.query(Enrollment).filter_by(student_id=student, status="ACTIVE").count() == 0
    assert window.messages == []


def test_the_archive_question_is_shown_whole(desktop) -> None:
    window = desktop("manager")
    preview = {"student_name": "Student Main", "amounts_visible": True, "enrollments": [
        {"class_name": f"Python class number {n}", "balance": Decimal("1200000") * (n - 1)}
        for n in range(4)
    ]}
    dialog = ConfirmationDialog(
        "Archive student", type(window.student.list_page)._archive_question(preview),
        parent=window.window,
    )
    dialog.show()
    QApplication.processEvents()
    (label,) = dialog.findChildren(QLabel, "DesignSystemDialogDescription")
    assert "class number 0: còn dư 1,200,000" in label.text()
    assert "class number 1: không nợ, không dư" in label.text()
    assert "class number 3: còn nợ 2,400,000" in label.text()
    assert label.height() >= label.heightForWidth(label.width())
    dialog.close()


def test_a_paused_student_is_not_archived_and_the_screen_says_why(
    desktop, factory, monkeypatch
) -> None:
    window = desktop("manager")
    page = window.student.list_page
    with factory.begin() as db:
        student = db.get(Enrollment, window.ids.frozen_enrollment).student_id
        assert db.query(EnrollmentFreeze).filter_by(
            enrollment_id=window.ids.frozen_enrollment, end_session=None).count() == 1
    asked = _answer(monkeypatch, page, accepted=True)
    warned: list[str] = []
    monkeypatch.setattr(page._feedback, "warning", lambda text, **_kwargs: warned.append(text))
    page._archive_student(student)
    assert asked == []
    assert len(warned) == 1 and "CLS002" in warned[0] and "bảo lưu" in warned[0]
    with factory() as db:
        assert db.get(Student, student).status == "ACTIVE"


@pytest.mark.parametrize("accepted", [True, False])
def test_activating_says_that_enrollments_stay_ended(desktop, factory, monkeypatch, accepted) -> None:
    window = desktop("manager")
    page = window.student.list_page
    asked = _answer(monkeypatch, page, accepted)
    page._activate_student(window.ids.archived_student)
    assert len(asked) == 1 and "không tự mở lại" in asked[0]
    with factory() as db:
        status = db.get(Student, window.ids.archived_student).status
    assert status == ("ACTIVE" if accepted else "ARCHIVED")


def _session_dialog(window) -> SessionDialog:
    return SessionDialog(
        window.window._session_service, window.ids.class_, window.ids.due_session, window.window
    )


@pytest.mark.parametrize("accepted", [True, False])
def test_cancelling_a_lesson_asks_first_and_is_final(desktop, factory, monkeypatch, accepted) -> None:
    window = desktop("teacher")
    asked: list[str] = []

    def question(_parent, _title, text, _buttons, default):
        asked.append(text)
        assert default == QMessageBox.StandardButton.No
        return QMessageBox.StandardButton.Yes if accepted else QMessageBox.StandardButton.No

    monkeypatch.setattr(QMessageBox, "question", question)
    dialog = _session_dialog(window)
    with factory() as db:
        until = db.get(Enrollment, window.ids.enrollment).enrolled_until_session
    dialog.status_combo.setCurrentText("Cancelled")
    dialog._save()
    assert len(asked) == 1 and "không mở lại được" in asked[0]
    with factory() as db:
        assert db.get(Session, window.ids.due_session).status == (
            "Cancelled" if accepted else "Scheduled")
        assert db.get(Enrollment, window.ids.enrollment).enrolled_until_session == until + accepted
    if accepted:
        reopened = _session_dialog(window)
        assert not reopened.status_combo.isEnabled()
        reopened.title_edit.setText("Holiday")
        reopened._save()
        assert len(asked) == 1
        with factory() as db:
            assert db.get(Session, window.ids.due_session).title == "Holiday"


def _restore_box(window, monkeypatch) -> tuple[str, bool]:
    """The text of the restore question, and whether its button can be pressed."""
    seen: list[tuple[str, bool]] = []

    def show(box) -> int:
        button = next(item for item in box.findChildren(QPushButton)
                      if item.text() == "Restore existing")
        seen.append((box.informativeText() + box.text(), button.isEnabled()))
        return 0

    monkeypatch.setattr(QMessageBox, "exec", show)
    dialog = ClassEnrollmentDialog(
        window.window._class_service, window.ids.class_, window.window._collaboration_manager,
        window.window._notification_service, parent=window.window,
    )
    candidate = window.window._class_service.get_latest_restorable_enrollment(
        window.ids.class_, window.ids.withdrawn)
    assert dialog._ask_existing_enrollment_action(candidate) == "cancel"
    return seen[0]


def test_the_restore_question_states_the_waived_sessions(desktop, factory, monkeypatch) -> None:
    window = desktop("manager")
    with factory.begin() as db:
        row = db.get(Enrollment, window.ids.withdrawn_enrollment)
        row.withdrawn_from_session = 2
    text, possible = _restore_box(window, monkeypatch)
    assert "2 buổi đã dạy" in text and "(buổi 2, 3)" in text and possible

    with factory.begin() as db:
        row = db.get(Enrollment, window.ids.withdrawn_enrollment)
        row.withdrawn_from_session, row.end_date = None, TODAY + timedelta(days=1)
    text, possible = _restore_box(window, monkeypatch)
    assert "không có buổi nào đã dạy" in text and possible

    with factory.begin() as db:
        db.get(Enrollment, window.ids.withdrawn_enrollment).end_date = None
    text, possible = _restore_box(window, monkeypatch)
    assert "Không thể khôi phục: Không xác định được" in text and not possible


@pytest.mark.parametrize("role", ["reception", "teacher"])
def test_a_former_student_is_left_to_the_manager(desktop, factory, monkeypatch, role) -> None:
    """Issue #98: no restore and no new enrollment in its place without enrollment.manage."""
    window = desktop(role)
    told: list[str] = []
    monkeypatch.setattr(QMessageBox, "information", lambda _parent, _title, text: told.append(text))
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: pytest.fail("The restore was offered."))
    dialog = ClassEnrollmentDialog(
        window.window._class_service, window.ids.class_, window.window._collaboration_manager,
        window.window._notification_service, parent=window.window,
    )
    dialog._select_students(dialog.available_list, [window.ids.withdrawn])
    assert dialog.enroll_btn.isEnabled()
    dialog.enroll_btn.click()
    with factory() as db:
        rows = db.query(Enrollment).filter_by(
            student_id=window.ids.withdrawn, class_id=window.ids.class_).all()
        assert [row.status for row in rows] == ["WITHDRAWN"]
        name = db.get(Student, window.ids.withdrawn).full_name
    (message,) = told
    assert name in message and "nhờ quản lý" in message
    assert window.messages == []
