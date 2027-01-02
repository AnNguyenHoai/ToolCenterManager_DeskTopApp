"""The application of one user, in a process of its own.

Usage: second_computer.py SERVER_URL USERNAME PASSWORD ROUNDS CLASS_ID

Prints ``READY`` before each step and waits for a line, so that the test
decides when the step starts on every computer. Ends with ``RESULT``.
"""

from __future__ import annotations

import json
import sys

from PySide6.QtWidgets import QDialogButtonBox

from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.design_system.feedback import ConfirmationDialog
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.ui.student_workspace.notes_widget import NoteDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from desktop_app import DesktopApp, button

server_url, username, password, rounds, class_id = sys.argv[1:6]


def wait_for_the_others() -> None:
    print("READY", flush=True)
    sys.stdin.readline()


def add_student(app: DesktopApp, name: str) -> None:
    def fill(dialog) -> None:
        dialog.full_name_edit.setText(name)
        dialog.save_btn.click()

    app.answer(StudentFormDialog, fill)
    app.open_students().list_page.add_btn.click()


def work_with(app: DesktopApp, name: str) -> None:
    """Note, enrollment and withdrawal of the student with this name."""
    with app.calls_of_the_test():
        students, _total = app.window._student_service.search_students_page(search_text=name)
    page = app.open_student(students[0].id)

    def note(dialog) -> None:
        dialog.content_edit.setPlainText(f"Written by {username}")
        dialog._save()

    app.answer(NoteDialog, note)
    page.quick_actions.add_note_btn.click()

    def enroll(dialog) -> None:
        rows = [dialog.available_list.item(row) for row in range(dialog.available_list.count())]
        next(row for row in rows if row.text().startswith(name)).setSelected(True)
        dialog.enroll_btn.click()
        button(dialog, "Done").click()

    app.answer(ClassEnrollmentDialog, enroll)
    app.answer(EnrollmentPricingDialog, lambda dialog: dialog.buttons.button(
        QDialogButtonBox.StandardButton.Ok
    ).click())
    button(app.open_class(int(class_id)), "+ Enroll Another Student").click()
    app.settle()

    page = app.open_student(students[0].id)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    app.settle()
    app.answer(ConfirmationDialog, lambda dialog: dialog.primary_button.click())
    button(page.enrollment_widget, "Withdraw").click()
    app.settle()


result: dict = {}


def use(app: DesktopApp) -> None:
    for number in range(int(rounds)):
        name = f"By {username} {number}"
        wait_for_the_others()
        add_student(app, name)
        wait_for_the_others()
        work_with(app, name)
    wait_for_the_others()
    app.open_students()
    result["total"] = app.students.list_page.data_table.total_rows
    result["boxes"] = app.boxes


DesktopApp(server_url).run(username, password, use)
print("RESULT " + json.dumps(result), flush=True)
