"""TECH-106d: the open screen shows the new data after a write without an event.

Each SILENT_WRITES entry of the server tests is done through its own screen.
"""

from __future__ import annotations

from datetime import time

import pytest
from PySide6.QtWidgets import QDialog, QInputDialog, QLabel, QMessageBox

from centermanager.core.capabilities import Capability
from centermanager.models.employee_work_registration import EmployeeWorkRegistration
from centermanager.models.employee_working_time import EmployeeWorkingTimeEntry
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.session_note import SessionNote
from centermanager.models.student_highlight import StudentHighlight
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.employee_workspace.employee_schedule_widget import (
    ScheduleExceptionDialog, ScheduleRuleDialog, WeeklyAssignmentDialog,
)
from centermanager.ui.employee_workspace.employee_work_registration_widget import (
    WorkRegistrationDialog,
)
from centermanager.ui.employee_workspace.employee_working_time_widget import (
    WorkingTimeBookingDialog,
)
from centermanager.ui.enrollment_transfer_dialog import EnrollmentTransferDialog
from centermanager.ui.finance_workspace.finance_period_config_dialog import (
    FinancePeriodConfigDialog,
)
from centermanager.ui.shared.record_list import RecordList
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.student_workspace.notes_widget import NoteDialog, NoteEditDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from staff_cases import SERVICE_ENFORCED_WRITES
from test_rpc_reads import TODAY
from test_rpc_writes import SILENT_WRITES

# No screen offers these, so there is nothing to reload.
WITHOUT_SCREEN = {
    "StudentService.restore_student", "StudentHighlightService.update_highlight",
    "EmployeeAdminManagementService.delete_registration",
    # Finds or creates the own profile; every own page starts with it.
    "EmployeeService.get_current_employee",
}
TESTED = {
    "StudentService.create_student", "StudentNoteService.create_note",
    "StudentNoteService.update_note", "StudentNoteService.delete_note",
    "StudentDocumentService.delete_document",
    "SessionNoteService.create_note", "SessionNoteService.update_note",
    "SessionNoteService.delete_note", "StudentHighlightService.delete_highlight",
    "EnrollmentTransferService.transfer", "ClassService.mark_legacy_enrollment_legitimate",
    "FinancialSettlementService.save_draft", "FinancialSettlementService.confirm",
    "FinancialSettlementService.reopen", "FinancePeriodService.configure",
    "FinancePeriodService.deactivate", "CenterSettingsService.save",
    "StudentImportService.import_rows",  # in test_exports_and_import.py
} | (SERVICE_ENFORCED_WRITES - WITHOUT_SCREEN)


def test_every_silent_write_is_covered() -> None:
    assert TESTED | WITHOUT_SCREEN == SILENT_WRITES


def _answer(monkeypatch, dialog_class, fill) -> None:
    """Stand in for the user: fill the dialog, press its save button, report the result."""
    def run(dialog) -> int:
        fill(dialog)
        return dialog.result()
    monkeypatch.setattr(dialog_class, "exec", run)


def _texts(widget) -> str:
    return "\n".join(label.text() for label in widget.findChildren(QLabel))


def _current_texts(layout) -> str:
    """Only cards that are in the layout now; replaced ones may await deletion."""
    widgets = []
    for index in range(layout.count()):
        widget = layout.itemAt(index).widget()
        if isinstance(widget, RecordList):
            widgets += [widget.itemWidget(widget.item(row)) for row in range(widget.count())]
        else:
            widgets.append(widget)
    return "\n".join(_texts(widget) for widget in widgets if widget is not None)


@pytest.mark.parametrize("page_id", ("dashboard", "students"))
def test_new_student(desktop, monkeypatch, page_id) -> None:
    window = desktop("teacher")
    window.window._on_workspace_selected("student")
    window.student.navigate_to(page_id)
    dashboard, listing = window.student.dashboard_page, window.student.list_page
    loads: list[str] = []
    refresh = dashboard.refresh
    monkeypatch.setattr(dashboard, "refresh", lambda: (loads.append("dashboard"), refresh()))

    def fill(dialog) -> None:
        dialog.full_name_edit.setText("Zoe Newcomer")
        dialog._save()

    _answer(monkeypatch, StudentFormDialog, fill)
    button = dashboard.add_btn if page_id == "dashboard" else listing.add_btn
    button.click()
    names = [student.full_name for student in listing._filtered]
    assert "Zoe Newcomer" in names or len(names) < listing.data_table.total_rows
    if page_id == "dashboard":
        assert loads and window.student.content_stack.currentWidget() is dashboard


def test_student_documents(desktop) -> None:
    window = desktop("admin")
    page = window.open_student(window.ids.student)
    layout = page.documents_widget.container_layout
    assert "form.pdf" in _current_texts(layout)
    layout.itemAt(0).widget().delete_btn.click()
    assert "form.pdf" not in _current_texts(layout)


def test_student_notes(desktop, monkeypatch) -> None:
    window = desktop("teacher")
    page = window.open_student(window.ids.student)
    layout = page.notes_widget.container_layout

    def add(dialog) -> None:
        dialog.content_edit.setPlainText("Written on the server")
        dialog._save()

    _answer(monkeypatch, NoteDialog, add)
    page.quick_actions.add_note_btn.click()
    assert "Written on the server" in _current_texts(layout)

    def edit(dialog) -> None:
        dialog.content_edit.setPlainText("Edited on the server")
        dialog._save()

    _answer(monkeypatch, NoteEditDialog, edit)
    note = next(item for item in page.notes_widget._notes if item.content == "Written on the server")
    page.notes_widget._edit_note(note.id)
    assert "Edited on the server" in _current_texts(layout)
    page.notes_widget._delete_note(note.id)
    assert "Edited on the server" not in _current_texts(layout)
    assert [title for title, _text in window.messages] == ["Confirm Delete"]


def _open_session(desktop, session_id: int, monkeypatch, use) -> None:
    """Open the session from the class screen and work in it as a user would."""
    page = desktop.open_class(desktop.ids.class_)

    def run(dialog) -> int:
        use(dialog)
        dialog.accept()
        return dialog.result()

    monkeypatch.setattr(SessionDetailDialog, "exec", run)
    page.schedule_widget._open_session_detail(session_id)


def test_teaching_note(desktop, monkeypatch) -> None:
    window = desktop("teacher")

    def stored():
        with window.factory() as db:
            note = db.query(SessionNote).filter_by(session_id=window.ids.second_session).one_or_none()
            return note and note.homework

    def create(dialog) -> None:
        dialog.note_widget.create_btn.click()
        dialog.note_widget.homework_edit.setPlainText("Page 12")
        assert dialog.note_widget._save()
        assert "Page 12" in dialog.note_widget.homework_edit.toPlainText()

    def update(dialog) -> None:
        assert dialog.note_widget.homework_edit.toPlainText() == "Page 12"
        dialog.note_widget.homework_edit.setPlainText("Page 13")

    def delete(dialog) -> None:
        assert dialog.note_widget.homework_edit.toPlainText() == "Page 13"
        dialog.note_widget.delete_btn.click()
        assert dialog.note_widget.stacked.currentIndex() == 0

    for use, expected in ((create, "Page 12"), (update, "Page 13"), (delete, None)):
        _open_session(window, window.ids.second_session, monkeypatch, use)
        assert stored() == expected


def test_highlight_removed(desktop, monkeypatch) -> None:
    window = desktop("teacher")

    def remove(dialog) -> None:
        widget = dialog.highlight_widget
        assert widget.list_widget.count() == 1
        widget._delete_highlight(window.ids.highlight)
        assert widget.list_widget.item(0).text() == "No highlights yet"

    _open_session(window, window.ids.session, monkeypatch, remove)
    with window.factory() as db:
        assert db.query(StudentHighlight).count() == 0


def _transfer(monkeypatch, window) -> None:
    def fill(dialog) -> None:
        combo = dialog.target_combo
        combo.setCurrentIndex(combo.findData(window.ids.target_class))
        dialog.reason_input.setPlainText("Level")
        dialog._submit()
        assert dialog.result() == QDialog.DialogCode.Accepted
    _answer(monkeypatch, EnrollmentTransferDialog, fill)


def _let_reception_transfer(server) -> None:
    """A role without finance.view but with enrollment.manage (D-024), so the amounts stay hidden."""
    with server[1].factory.begin() as db:
        manage = db.query(Permission).filter_by(name=Capability.ENROLLMENT_MANAGE.value).one()
        reception = db.query(Role).filter_by(name="reception").one()
        reception.permissions.append(manage)


def test_transfer_from_the_student(desktop, server, monkeypatch) -> None:
    _let_reception_transfer(server)
    window = desktop("reception")
    page = window.open_student(window.ids.student)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    _transfer(monkeypatch, window)
    source = next(
        item for item in window.window._enrollment_service.get_student_history(window.ids.student)
        if item.id == window.ids.enrollment
    )
    page.enrollment_widget._transfer(source)
    active = page.enrollment_widget.current_layout
    assert "CLS002" in _current_texts(active) and "CLS001" not in _current_texts(active)


def test_transfer_from_the_class(desktop, server, monkeypatch) -> None:
    _let_reception_transfer(server)
    window = desktop("reception")
    page = window.open_class(window.ids.class_)
    assert "HS-MAIN" in _current_texts(page.student_layout)
    _transfer(monkeypatch, window)
    page._on_transfer_student(window.ids.student)
    assert "HS-MAIN" not in _current_texts(page.student_layout)


def test_legacy_duplicate_kept_separate(desktop, monkeypatch) -> None:
    window = desktop("admin")
    page = window.open_class(window.ids.class_)
    loads: list[int] = []
    load = page.load_class
    monkeypatch.setattr(page, "load_class", lambda class_id: (loads.append(class_id), load(class_id)))
    monkeypatch.setattr(QMessageBox, "exec", lambda _box: 0)
    monkeypatch.setattr(QMessageBox, "clickedButton", lambda box: next(
        button for button in box.buttons() if button.text() == "Keep separate"
    ))
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("Two contracts", True))
    find = window.window._class_service.find_legacy_enrollment_duplicates
    before = len(find(window.ids.class_))

    _answer(monkeypatch, ClassEnrollmentDialog, lambda dialog: dialog.reconcile_btn.click())
    page._on_enroll_student()
    assert before == 1 and len(find(window.ids.class_)) == 0
    assert loads


def test_settlement(desktop, monkeypatch) -> None:
    window = desktop("admin")
    page = window.open_finance("settlement", window.ids.lesson_day)
    assert (page.status_label.text(), page._loaded_id) == ("DRAFT", None)

    # Counted when the period before was closed.
    assert page.opening_cash.text() == "1,000 ₫" and not page.opening_cash.isEnabled()

    page.actual_cash.setText("2000")
    page.save_btn.click()
    assert page._loaded_id is not None, "the draft that the server stored"
    assert page.actual_cash.text() == "2,000 ₫"

    page.actual_cash.setText("0")
    page.actual_bank.setText("0")
    page.comment_edit.setPlainText("Counted")
    page.confirm_btn.click()
    assert page.status_label.text() == "CONFIRMED" and not page.save_btn.isEnabled()
    income = window.open_finance("income")
    assert not income.add_btn.isEnabled(), "the other pages follow the closed period"

    page = window.open_finance("settlement")
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("Late invoice", True))
    page.reopen_btn.click()
    assert page.status_label.text() == "DRAFT" and page.save_btn.isEnabled()
    assert window.open_finance("income").add_btn.isEnabled()
    assert [title for title, _text in window.messages] == ["Confirm Settlement"]


def test_finance_period_settings(desktop, monkeypatch) -> None:
    window = desktop("admin")
    window.open_finance("income")
    combo = window.finance.period_combo
    first = TODAY.replace(day=1)
    assert combo.currentData().period_start == first
    one_month = combo.currentData().period_end

    def configure(dialog) -> None:
        dialog.effective_from.setDate(first)
        dialog.duration.setValue(2)
        rows = dialog.table.rowCount()
        dialog.configure_btn.click()
        assert dialog.table.rowCount() == rows + 1

    _answer(monkeypatch, FinancePeriodConfigDialog, configure)
    window.finance.period_config_btn.click()
    assert combo.currentData().period_start == first
    assert combo.currentData().period_end > one_month
    assert window.finance.income_page._period_end == combo.currentData().period_end

    def deactivate(dialog) -> None:
        row = next(n for n, item in enumerate(dialog._periods) if item.effective_from == first)
        dialog.table.setCurrentCell(row, 0)
        dialog.deactivate_btn.click()
        assert dialog.table.item(row, 2).text() == TODAY.strftime("%d/%m/%Y")

    reads: list[str] = []
    listed = window.finance._populate_period_selector
    monkeypatch.setattr(window.finance, "_populate_period_selector",
                        lambda **kwargs: (reads.append("periods"), listed(**kwargs)))
    _answer(monkeypatch, FinancePeriodConfigDialog, deactivate)
    window.finance.period_config_btn.click()
    assert reads == ["periods"]


# --- Employees and administration ----------------------------------------------------


def _cells(table) -> list[list[str]]:
    return [
        [table.item(row, column).text() for column in range(table.columnCount())]
        for row in range(table.rowCount())
    ]


def _hours(start: int, end: int, day=None):
    def fill(dialog) -> None:
        if day is not None:
            dialog.day.setDate(day)
        dialog.start.setTime(time(start))
        dialog.end.setTime(time(end))
        dialog.accept()
    return fill


def test_weekly_schedule(desktop, monkeypatch) -> None:
    window = desktop("manager")
    page = window.open_employee(window.ids.employee, "Schedule")
    widget = page._schedule_widget
    assert len(_cells(widget.weekly)) == 1

    widget.weekly.selectRow(0)
    widget.delete_assignment.click()
    assert _cells(widget.weekly) == []
    _answer(monkeypatch, WeeklyAssignmentDialog, _hours(13, 15))
    widget.add_assignment.click()
    assert [row[1] for row in _cells(widget.weekly)] == ["13:00 – 15:00"]
    widget.weekly.selectRow(0)
    widget.delete_assignment.click()
    widget.seed_registration.click()
    assert len(_cells(widget.weekly)) == 2, "the accepted days of next week"
    before = len(_cells(widget.weekly))
    widget.seed_template.click()
    assert len(_cells(widget.weekly)) >= before

    widget.publish_week.click()
    assert "PUBLISHED" in widget.lifecycle_summary.text().upper()
    assert not widget.add_assignment.isEnabled()
    widget.freeze_week.click()
    assert "FROZEN" in widget.lifecycle_summary.text().upper()
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("Sick", True))
    monkeypatch.setattr(QInputDialog, "getMultiLineText", lambda *_a, **_k: ("Sick", True))
    widget.override_week.click()
    assert "DRAFT" in widget.lifecycle_summary.text().upper() and widget.add_assignment.isEnabled()


def test_schedule_rules_and_exceptions(desktop, monkeypatch) -> None:
    window = desktop("manager")
    widget = window.open_employee(window.ids.employee, "Schedule")._schedule_widget
    _answer(monkeypatch, ScheduleRuleDialog, _hours(18, 20))
    widget.add_rule.click()
    assert sorted(row[1] for row in _cells(widget.rules)) == ["09:00 – 11:00", "18:00 – 20:00"]
    widget.rules.selectRow(0)
    _answer(monkeypatch, ScheduleRuleDialog, _hours(6, 7))
    widget.edit_rule.click()
    assert "06:00 – 07:00" in [row[1] for row in _cells(widget.rules)]
    widget.rules.selectRow(0)
    widget.del_rule.click()
    assert len(_cells(widget.rules)) == 1

    def day_off(dialog) -> None:
        dialog.notes.setText("Wedding")
        dialog.accept()

    _answer(monkeypatch, ScheduleExceptionDialog, day_off)
    widget.add_ex.click()
    assert "Wedding" in [row[3] for row in _cells(widget.exceptions)]
    for left in (1, 0):
        widget.exceptions.selectRow(0)
        widget.del_ex.click()
        assert len(_cells(widget.exceptions)) == left


def test_attendance_of_an_employee(desktop, monkeypatch) -> None:
    window = desktop("manager")
    widget = window.open_employee(window.ids.employee, "Attendance")._working_time_widget
    widget.month.setDate(TODAY)
    before = len(_cells(widget.table))
    widget.checkin.click()
    assert len(_cells(widget.table)) == before + 1
    opened = [row for row in _cells(widget.table) if "OPEN" in row]
    assert len(opened) == 1
    with window.factory.begin() as db:  # a shift has to last at least a minute
        db.query(EmployeeWorkingTimeEntry).filter_by(
            employee_id=window.ids.employee, status="OPEN"
        ).update({"start_time": time(0)})
    widget.checkout.click()
    assert [row for row in _cells(widget.table) if "OPEN" in row] == []
    with window.factory.begin() as db:  # or it overlaps the booking when run after 22:00
        db.query(EmployeeWorkingTimeEntry).filter_by(
            employee_id=window.ids.employee, start_time=time(0)
        ).update({"end_time": time(1)})

    _answer(monkeypatch, WorkingTimeBookingDialog, _hours(22, 23, TODAY))
    widget.add.click()
    assert len(_cells(widget.table)) == before + 2
    row = next(n for n, cells in enumerate(_cells(widget.table)) if "22:00" in cells)
    widget.table.selectRow(row)
    _answer(monkeypatch, WorkingTimeBookingDialog, lambda dialog: (
        dialog.typ.setCurrentText("MEETING"), dialog.accept()))
    widget.edit.click()
    assert any("MEETING" in cells for cells in _cells(widget.table))
    widget.table.selectRow(next(
        n for n, cells in enumerate(_cells(widget.table)) if "MEETING" in cells))
    widget.delete.click()
    assert len(_cells(widget.table)) == before + 1


def test_own_registration(desktop, monkeypatch) -> None:
    window = desktop("teacher")
    widget = window.open_page("employee", "registration")
    assert _cells(widget.table) == [] and not widget.submit.isEnabled()
    _answer(monkeypatch, WorkRegistrationDialog, _hours(8, 11))
    widget.add.click()
    assert [row[1:3] for row in _cells(widget.table)] == [["08:00", "11:00"]]
    widget.table.selectRow(0)
    _answer(monkeypatch, WorkRegistrationDialog, _hours(9, 12))
    widget.edit.click()
    assert [row[1:3] for row in _cells(widget.table)] == [["09:00", "12:00"]]
    widget.table.selectRow(0)
    widget.delete.click()
    assert _cells(widget.table) == []
    _answer(monkeypatch, WorkRegistrationDialog, _hours(8, 11))
    widget.add.click()
    widget.submit.click()
    assert widget.status.text() == "SUBMITTED" and not widget.add.isEnabled()


def test_review_of_registrations(desktop, monkeypatch) -> None:
    window = desktop("admin")
    ids = window.ids
    page = window.open_page("employee", "registrations")

    def select(employee_id: int) -> None:
        page.table.selectRow(next(
            n for n, item in enumerate(page._filtered_rows) if item.employee_id == employee_id))

    def status(employee_id: int) -> str:
        return next(item.status for item in page._rows if item.employee_id == employee_id)

    select(ids.submitted_employee)
    page.accept_btn.click()
    assert status(ids.submitted_employee) == "ACCEPTED"
    select(ids.submitted_employee)
    page.reopen_btn.click()
    assert status(ids.submitted_employee) != "ACCEPTED"

    # The week closes once every registration is accepted.
    with window.factory.begin() as db:
        db.query(EmployeeWorkRegistration).update({"status": "ACCEPTED"})
    page.refresh_btn.click()
    page.close_btn.click()
    assert "Closed" in page.period_label.text()
    for name in ("getText", "getMultiLineText"):
        monkeypatch.setattr(QInputDialog, name, lambda *_a, **_k: ("Late change", True))
    page.reopen_period_btn.click()
    assert "Open" in page.period_label.text()


def test_employee_profile_and_removal(desktop, monkeypatch) -> None:
    window = desktop("admin")
    page = window.open_employee(window.ids.free_employee)
    page.position.setText("Lead")
    page.save_btn.click()
    assert "Lead" in page.subheader.text()
    page.back_btn.click()
    listing = window.window.employee_workspace.list_page
    row = next(n for n, item in enumerate(listing.filtered)
               if item["_id"] == window.ids.free_employee)
    assert listing.filtered[row]["position"] == "Lead"
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("Added twice", True))
    listing.table.table.selectRow(row)
    listing.delete_btn.click()
    assert window.ids.free_employee not in [item["_id"] for item in listing.filtered]


def test_center_settings(desktop) -> None:
    window = desktop("admin")
    page = window.open_page("admin", "settings")
    page.center_name_edit.setText("AnTech Kids")
    page.save_btn.click()
    window.open_page("admin", "users")
    assert window.open_page("admin", "settings").center_name_edit.text() == "AnTech Kids"
