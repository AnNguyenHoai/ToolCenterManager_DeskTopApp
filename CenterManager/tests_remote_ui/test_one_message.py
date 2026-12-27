"""TECH-106f: one lost connection or session is one message to the user.

The main window shows it (banner, sign-in or "Chưa chắc đã lưu"); a screen that
opened its own box on top would tell the user the same thing twice.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QLabel, QListWidgetItem

from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.finance_workspace.expense_form_dialog import ExpenseFormDialog
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.finance_workspace.wallet_transfer_form_dialog import (
    WalletTransferFormDialog,
)
from centermanager.ui.parents.parent_dialog import ParentDialog
from centermanager.ui.remote_errors import (
    CONNECTION_LOST_TEXT, NOT_LOADED_TITLE, SESSION_EXPIRED_TEXT,
)
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.session.session_dialog import SessionDialog
from centermanager.ui.student_workspace.notes_widget import NoteDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog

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
    **{
        f"finance {page}": lambda d, page=page: d.open_finance(page)
        for page in (
            "dashboard", "income", "expense", "wallet_transfer", "outstanding", "settlement",
            "diagnostics",
        )
    },
    "finance: period selector": lambda d: d.finance.period_combo.setCurrentIndex(1),
    "finance: one income": lambda d: d.finance.income_page._show_detail_dialog(d.ids.income),
    "finance: one expense": lambda d: d.finance.expense_page._show_detail_dialog(d.ids.expense),
    "finance: one tuition": lambda d: d.finance.outstanding_page.data_table.row_double_clicked.emit(0),
    # Opened by a row of another page (FEAT-018).
    "finance: payments of a student": lambda d: d.window.records.view_payments(
        d.ids.student, "Student Main", d.finance.income_page
    ),
    "one session to look at": lambda d: d.window.records.view_session(d.ids.session, d.window),
    "one numbered session": lambda d: d.window.records.view_numbered_session(
        d.ids.class_, 1, d.window
    ),
    "finance: tuition movement": lambda d: d.finance.outstanding_page._open_movement_report(),
    "finance: period settings": lambda d: d.finance._open_period_config(),
    **{
        f"{workspace} {page}": lambda d, workspace=workspace, page=page: d.open_page(
            workspace, page
        )
        for workspace, page in (
            ("teacher", "dashboard"), ("teacher", "teachers"), ("employee", "employees"),
            ("employee", "registrations"), ("admin", "users"), ("admin", "roles"),
            ("admin", "audit"), ("admin", "settings"),
        )
    },
    "staff: one teacher": lambda d: d.window.teacher_workspace._on_teacher_selected(d.ids.teacher),
    "staff: edit teacher": lambda d: d.window.teacher_workspace.list_page._edit_teacher(
        d.ids.teacher
    ),
    "staff: classes of a teacher": lambda d: (
        d.window.teacher_workspace.detail_page._on_manage_classes()
    ),
    "staff: one employee": lambda d: d.window.employee_workspace.list_page.edit_selected(0),
    "staff: schedule": lambda d: d.window.employee_workspace.profile_page.tabs.setCurrentIndex(1),
    "staff: attendance": lambda d: d.window.employee_workspace.profile_page.tabs.setCurrentIndex(2),
    "staff: next week": lambda d: (
        d.window.employee_workspace.profile_page._schedule_widget.next_week.click()
    ),
    "admin: one user": lambda d: d.window.admin_workspace.users_page._show_user_detail(
        d.ids.target_user
    ),
    "admin: edit user": lambda d: d.window.admin_workspace.users_page._show_edit_dialog(
        d.ids.target_user
    ),
    "admin: new user": lambda d: d.window.admin_workspace.users_page.add_btn.click(),
    "admin: delete user": lambda d: d.window.admin_workspace.users_page._delete_user(
        d.ids.target_user
    ),
    "admin: edit role": lambda d: d.window.admin_workspace.roles_page._show_edit(d.ids.custom_role),
    "admin: new role": lambda d: d.window.admin_workspace.roles_page.add_btn.click(),
}


def _prepare(broken, screen: str) -> None:
    if screen == "one session":
        broken.open_class(broken.ids.class_)
    elif screen in ("finance: one tuition", "finance: tuition movement"):
        broken.open_finance("outstanding", broken.ids.lesson_day)
    elif screen.startswith("finance: "):
        broken.open_finance("income")
    elif screen == "staff: classes of a teacher":
        broken.open_teacher(broken.ids.teacher)
    elif screen in ("staff: one teacher", "staff: edit teacher"):
        broken.open_page("teacher", "teachers")
    elif screen == "staff: one employee":
        broken.open_page("employee", "employees")
    elif screen == "staff: next week":
        broken.open_employee(broken.ids.employee, "Schedule")
    elif screen.startswith("staff: "):
        broken.open_employee(broken.ids.employee)
    elif screen.startswith("admin: "):
        broken.open_page("admin", "roles" if "role" in screen else "users")


@pytest.mark.parametrize("screen", SCREENS)
def test_lost_connection_is_only_the_banner(broken, screen) -> None:
    _prepare(broken, screen)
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
    _prepare(broken, screen)
    broken.expire_session()
    SCREENS[screen](broken)
    QApplication.processEvents()

    assert broken.sign_ins == [1]
    assert broken.messages == [] and broken.bands == [] and broken.unknown == []
    # The sign-in was cancelled here, so the banner offers it again.
    banner = broken.window.connection_banner
    assert banner.isVisible() and banner.label.text() == SESSION_EXPIRED_TEXT


@pytest.mark.parametrize("broken", ("staff_a",), indirect=True)
@pytest.mark.parametrize("page_id", ("profile", "attendance", "registration", "schedule"))
@pytest.mark.parametrize("opened_before", (False, True))
def test_own_page_that_cannot_be_read_says_so(broken, page_id, opened_before) -> None:
    broken.open_page("employee", page_id if opened_before else "profile")
    broken.lose_connection()
    page = broken.open_page("employee", page_id)
    QApplication.processEvents()
    assert broken.window.connection_banner.isVisible()
    assert broken.messages == [] and len(broken.calls) == 1
    labels = [page, *page.findChildren(QLabel)] if isinstance(page, QLabel) else page.findChildren(QLabel)
    assert NOT_LOADED_TITLE in "\n".join(label.text() for label in labels if label.isVisible())

    broken.restore_connection()
    broken.window.connection_banner.retry_button.click()
    QApplication.processEvents()
    page = broken.window.employee_workspace.stack.currentWidget()
    assert NOT_LOADED_TITLE not in "\n".join(
        label.text() for label in page.findChildren(QLabel) if label.isVisible()
    )
    assert not isinstance(page, QLabel) and not broken.window.connection_banner.isVisible()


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


def _fill_income(dialog) -> None:
    dialog.source_combo.setCurrentIndex(1)
    dialog.other_source_edit.setText("Book fair")
    dialog.amount_spin.setValue(50_000)
    dialog.invoice_combo.setCurrentIndex(1)
    dialog._save()


def _fill_expense(dialog) -> None:
    dialog.desc_edit.setPlainText("Whiteboard pens")
    dialog.amount_spin.setValue(50_000)
    dialog._save()


def _fill_wallet_transfer(dialog) -> None:
    # The month before is not closed, so no balance is known and nothing is asked.
    dialog.amount_edit.setText("50000")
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
    IncomeFormDialog: (
        _fill_income, lambda d: d.open_finance("income"),
        lambda page: page._show_add_dialog(), "IncomeService.create_income",
    ),
    ExpenseFormDialog: (
        _fill_expense, lambda d: d.open_finance("expense"),
        lambda page: page._show_add_dialog(), "ExpenseService.create_expense",
    ),
    WalletTransferFormDialog: (
        _fill_wallet_transfer, lambda d: d.open_finance("wallet_transfer"),
        lambda page: page._show_add_dialog(), "WalletTransferService.create_transfer",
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
    calls = [call for call in broken.calls if call != method]
    if dialog_class is WalletTransferFormDialog:
        # It asks for the balance first, and without a connection it stops there.
        assert calls == ["WalletTransferService.get_expected_balance"]
        assert broken.calls.count(method) == (problem == "answer"), "sent once, never again"
    else:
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
