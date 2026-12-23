"""TECH-106f: one lost connection or session is one message to the user.

The main window shows it (banner, sign-in or "Chưa chắc đã lưu"); a screen that
opened its own box on top would tell the user the same thing twice.
"""

from __future__ import annotations

import httpx
import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QListWidgetItem

from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.parents.parent_dialog import ParentDialog
from centermanager.ui.remote_errors import CONNECTION_LOST_TEXT, SESSION_EXPIRED_TEXT
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.session.session_dialog import SessionDialog
from centermanager.ui.student_workspace.notes_widget import NoteDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog

RPC = "/api/v1/rpc"

SCREENS = {
    # Named in Issue #47.
    "class list": lambda d: d.class_.navigate_to("classes"),
    "student overview": lambda d: d.student.navigate_to("overview"),
    "monthly attendance": lambda d: d.class_.navigate_to("monthly_attendance"),
    # The others follow the same rule.
    "home": lambda d: d.window.home_page.refresh(),
    "student dashboard": lambda d: d.student.navigate_to("dashboard"),
    "student list": lambda d: d.student.navigate_to("students"),
    "student analytics": lambda d: d.student.navigate_to("analytics"),
    "one student": lambda d: d.open_student(d.ids.student),
    "class dashboard": lambda d: d.class_.navigate_to("dashboard"),
    "class overview": lambda d: d.class_.navigate_to("overview"),
    "one class": lambda d: d.open_class(d.ids.class_),
    "one session": lambda d: d.class_.detail_page.schedule_widget._open_session_detail(
        d.ids.session
    ),
}


@pytest.fixture
def broken(desktop, monkeypatch):
    """An open admin window and ways to break what is behind it."""
    opened = desktop("admin")
    opened.window._on_workspace_selected("student")
    opened.window._on_workspace_selected("class")
    QApplication.processEvents()
    send = opened.transport.request
    opened.calls, opened.bands, opened.sign_ins, opened.unknown = [], [], [], []
    opened.student.feedback_controller.feedback_requested.connect(opened.bands.append)
    monkeypatch.setattr(RemoteLoginDialog, "exec", lambda _d: opened.sign_ins.append(1) or 0)
    monkeypatch.setattr(
        type(opened.window), "show_outcome_unknown",
        lambda _window, text: opened.unknown.append(text),
    )

    def replace(answer) -> None:
        def request(method, path, **kwargs):
            if path == RPC:
                opened.calls.append(f"{kwargs['json']['service']}.{kwargs['json']['method']}")
            return answer(method, path, **kwargs)
        monkeypatch.setattr(opened.transport, "request", request)

    def lose_connection() -> None:
        def answer(*_args, **_kwargs):
            raise httpx.ConnectError("refused")
        replace(answer)

    def expire_session() -> None:
        replace(lambda *_args, **_kwargs: httpx.Response(401, json={"detail": "expired"}))

    def lose_answers_of_writes() -> None:
        def answer(method, path, **kwargs):
            response = send(method, path, **kwargs)
            body = kwargs.get("json") or {}
            if path == RPC and opened.backend._manifest.is_write(
                f"{body['service']}.{body['method']}"
            ):
                raise httpx.ReadError("lost")
            return response
        replace(answer)

    opened.lose_connection = lose_connection
    opened.expire_session = expire_session
    opened.lose_answers_of_writes = lose_answers_of_writes
    return opened


@pytest.mark.parametrize("screen", SCREENS)
def test_lost_connection_is_only_the_banner(broken, screen) -> None:
    if screen == "one session":
        broken.open_class(broken.ids.class_)
    broken.lose_connection()
    SCREENS[screen](broken)
    QApplication.processEvents()

    banner = broken.window.connection_banner
    assert banner.isVisible() and banner.label.text() == CONNECTION_LOST_TEXT
    assert broken.messages == [] and broken.bands == []
    assert broken.sign_ins == [] and broken.unknown == []
    assert len(broken.calls) == 1, "one user action is one attempt"


@pytest.mark.parametrize("screen", SCREENS)
def test_expired_session_is_only_the_sign_in(broken, screen) -> None:
    if screen == "one session":
        broken.open_class(broken.ids.class_)
    broken.expire_session()
    SCREENS[screen](broken)
    QApplication.processEvents()

    assert broken.sign_ins == [1]
    assert broken.messages == [] and broken.bands == [] and broken.unknown == []
    # The sign-in was cancelled here, so the banner offers it again.
    banner = broken.window.connection_banner
    assert banner.isVisible() and banner.label.text() == SESSION_EXPIRED_TEXT


def _fill_student(dialog) -> None:
    dialog.full_name_edit.setText("Zoe Newcomer")
    dialog._save()


def _fill_parent(dialog) -> None:
    dialog.name_edit.setText("Parent New")
    dialog._save()


def _fill_note(dialog) -> None:
    dialog.content_edit.setPlainText("A note")
    dialog._save()


def _fill_class(dialog) -> None:
    dialog.name_edit.setText("CLS-NEW")
    for spin, value in (
        (dialog.duration_months_spin, 3), (dialog.sessions_per_week_spin, 1),
        (dialog.planned_sessions_spin, 12), (dialog.course_fee_spin, 900_000),
    ):
        spin.setValue(value)
    dialog._save()


def _fill_session(dialog) -> None:
    dialog.title_edit.setText("Lesson new")
    dialog._save()


def _open_student(desktop):
    return desktop.open_student(desktop.ids.student)


def _open_class(desktop):
    return desktop.open_class(desktop.ids.class_)


# dialog -> (how to fill and save it, the screen, how that screen opens it, the call)
SAVES = {
    StudentFormDialog: (
        _fill_student, lambda d: d.student.list_page,
        lambda page: page.show_add_dialog(), "StudentService.create_student",
    ),
    ParentDialog: (
        _fill_parent, _open_student,
        lambda page: page._on_add_parent(), "ParentService.create_parent",
    ),
    NoteDialog: (
        _fill_note, _open_student,
        lambda page: page._on_add_note(), "StudentNoteService.create_note",
    ),
    AssessmentDialog: (
        lambda dialog: dialog._save(), _open_student,
        lambda page: page._on_add_assessment(), "AssessmentService.create_assessment",
    ),
    ClassFormDialog: (
        _fill_class, lambda d: d.class_.list_page,
        lambda page: page.show_add_dialog(), "ClassService.create_class",
    ),
    SessionDialog: (
        _fill_session, _open_class,
        lambda page: page._on_add_session(), "SessionService.create_session",
    ),
}


@pytest.mark.parametrize("problem", ("connection", "answer"))
@pytest.mark.parametrize("dialog_class", SAVES, ids=lambda item: item.__name__)
def test_failed_save_is_one_message_and_keeps_the_form(
    broken, monkeypatch, dialog_class, problem
) -> None:
    fill, open_page, press, method = SAVES[dialog_class]
    page = open_page(broken)
    results: list[int] = []

    def run(dialog) -> int:
        broken.lose_connection() if problem == "connection" else broken.lose_answers_of_writes()
        fill(dialog)
        results.append(dialog.result())
        return dialog.result()

    monkeypatch.setattr(dialog_class, "exec", run)
    press(page)
    QApplication.processEvents()

    assert results == [QDialog.DialogCode.Rejected.value], "the form was not accepted"
    assert broken.calls == [method], "sent once, never again"
    assert broken.messages == [] and broken.bands == []
    banner = broken.window.connection_banner
    if problem == "connection":
        assert banner.isVisible() and broken.unknown == []
    else:
        assert broken.unknown == [OUTCOME_UNKNOWN_TEXT] and not banner.isVisible()


def _save_teaching_note(dialog) -> None:
    dialog.note_widget.homework_edit.setPlainText("Page 14")
    dialog.accept()


def _save_attendance(dialog) -> None:
    dialog.attendance_widget._mark_all_present()
    dialog.attendance_widget.save_btn.click()


def _delete_highlight(dialog) -> None:
    highlight = dialog.highlight_widget._highlights[0]
    dialog.highlight_widget._delete_highlight(highlight.id)


@pytest.mark.parametrize("problem", ("connection", "answer"))
@pytest.mark.parametrize("save, method, asked", (
    (_save_teaching_note, "SessionNoteService.update_note", []),
    (_save_attendance, "AttendanceService.save_session_attendance", []),
    (_delete_highlight, "StudentHighlightService.delete_highlight", ["Confirm Delete"]),
))
def test_failed_save_in_a_session_is_one_message(
    broken, monkeypatch, save, method, asked, problem
) -> None:
    page = broken.open_class(broken.ids.class_)
    dialogs: list[SessionDetailDialog] = []

    def run(dialog) -> int:
        dialogs.append(dialog)
        broken.lose_connection() if problem == "connection" else broken.lose_answers_of_writes()
        save(dialog)
        return 0

    monkeypatch.setattr(SessionDetailDialog, "exec", run)
    page.schedule_widget._open_session_detail(broken.ids.session)
    QApplication.processEvents()

    assert broken.calls == [method]
    assert [title for title, _text in broken.messages] == asked, "only the question"
    if save is _save_teaching_note:
        assert dialogs[0].note_widget.has_pending_changes(), "the draft is kept"
        dialogs[0].note_widget._dirty = False
    if problem == "connection":
        assert broken.window.connection_banner.isVisible() and broken.unknown == []
    else:
        assert broken.unknown == [OUTCOME_UNKNOWN_TEXT]


def test_edit_form_that_could_not_load_is_not_offered(broken) -> None:
    """An empty form of an existing class would overwrite it when saved."""
    page = broken.open_class(broken.ids.class_)
    broken.lose_connection()
    still_open: list[QDialog] = []

    def look() -> None:
        dialog = QApplication.activeModalWidget()
        if dialog is not None:
            still_open.append(dialog)
            dialog.reject()

    # Later than the timers of the application itself.
    watch = QTimer()
    watch.setInterval(300)
    watch.timeout.connect(look)
    watch.start()
    page._on_edit()
    watch.stop()
    assert still_open == []
    assert broken.calls == ["ClassService.get_class"]
    assert broken.window.connection_banner.isVisible() and broken.messages == []


@pytest.mark.parametrize("action", ("enroll", "withdraw"))
def test_several_students_stop_at_the_first_lost_answer(broken, monkeypatch, action) -> None:
    broken.open_class(broken.ids.class_)
    window = broken.window
    dialog = ClassEnrollmentDialog(
        window._class_service, broken.ids.class_, window._collaboration_manager,
        window._notification_service, parent=window,
    )
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("Reason", True))
    monkeypatch.setattr(dialog, "_ask_existing_enrollment_action", lambda _item: "restore")
    chosen = dialog.available_list if action == "enroll" else dialog.enrolled_list
    ids = (
        [broken.ids.withdrawn] * 2 if action == "enroll"
        else [item.data(0x0100) for item in map(chosen.item, range(chosen.count()))][:2]
    )
    items = []
    for student_id in ids:
        item = QListWidgetItem("student")
        item.setData(0x0100, student_id)
        items.append(item)
    assert len(items) == 2
    monkeypatch.setattr(chosen, "selectedItems", lambda: items)
    broken.messages.clear()
    broken.lose_answers_of_writes()
    if action == "enroll":
        dialog._enroll_selected()
    else:
        dialog._remove_selected()
    QApplication.processEvents()

    writes = [name for name in broken.calls if broken.backend._manifest.is_write(name)]
    assert len(writes) == 1
    assert broken.unknown == [OUTCOME_UNKNOWN_TEXT]
    assert [title for title, _text in broken.messages] == (
        [] if action == "enroll" else ["Withdraw from class"]
    ), "only the question before the withdrawal"
