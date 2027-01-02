"""The application of a second user, in a process of its own, who edits on request.

Usage: somebody_else.py SERVER_URL USERNAME PASSWORD STUDENT_ID INCOME_ID

Prints ``READY`` and waits for one of the requests below or for ``close``. A request
can have an argument: ``open files > FOLDER``.
"""

from __future__ import annotations

import shutil
import sys
from decimal import Decimal
from pathlib import Path

from PySide6.QtCore import QTime

from centermanager.core.clock import get_clock
from centermanager.ui.employee_workspace.employee_work_registration_widget import (
    WorkRegistrationDialog,
)
from desktop_app import DesktopApp
from file_steps import (
    add_student_document, open_newest_employee_document, open_newest_student_document,
    open_newest_voucher,
)
from open_forms import edit_income, edit_student, save

server_url, username, password, student_id, income_id = sys.argv[1:6]


def rename(dialog) -> None:
    dialog.full_name_edit.setText("Renamed by somebody else")
    save(dialog)
    assert not dialog.isVisible()


def correct_the_amount(dialog) -> None:
    dialog.amount_spin.setValue(111_000)
    save(dialog)
    assert not dialog.isVisible()


def register_for_next_week(app: DesktopApp) -> None:
    def available(dialog) -> None:
        dialog.start.setTime(QTime(14, 0))
        dialog.end.setTime(QTime(18, 0))
        dialog._accept_if_valid()

    app.window._on_workspace_selected("employee")
    shell = app.window.employee_workspace
    shell.navigate_to("registration")
    app.settle()
    page = shell.stack.currentWidget()
    app.answer(WorkRegistrationDialog, available)
    page.add.click()
    page.submit.click()
    assert page.status.text() == "SUBMITTED"


def write_notes(app: DesktopApp, count: int) -> None:
    for number in range(count):
        app.window._student_note_service.create_note(
            student_id=int(student_id), note_type="General", content=f"Note {number}"
        )


def add_expense(app: DesktopApp) -> None:
    app.window._expense_service.create_expense(
        category="Equipment", description="Bought by somebody else", amount=Decimal(222_000),
        payment_method="CASH", payment_date=get_clock().today(),
    )


def add_document(app: DesktopApp, path: str) -> None:
    app.chosen = [Path(path)]
    add_student_document(app, int(student_id))


def delete_document(app: DesktopApp, name: str) -> None:
    widget = app.open_student(int(student_id), "documents_tab").documents_widget
    row = next(n for n, item in enumerate(widget._documents) if item.file_name == name)
    widget.container_layout.itemAt(row).widget().delete_btn.click()


def open_files(app: DesktopApp, argument: str) -> None:
    """Everything the other user has added, copied for the test as it was opened."""
    folder, expense_id, employee_id = argument.split("|")
    open_newest_student_document(app, int(student_id))
    open_newest_voucher(app, "income", int(income_id))
    open_newest_voucher(app, "expense", int(expense_id))
    open_newest_employee_document(app, int(employee_id))
    for path in app.opened:
        shutil.copyfile(path, Path(folder) / path.name)


REQUESTS = {
    "add document": add_document,
    "delete document": delete_document,
    "open files": open_files,
    "student": lambda app: edit_student(app, int(student_id), rename),
    "income": lambda app: edit_income(app, int(income_id), correct_the_amount),
    "class": lambda app: app.window._class_service.create_class(name="Opened by somebody else"),
    "expense": add_expense,
    "registration": register_for_next_week,
    "teacher": lambda app: app.window._teacher_service.create_teacher(full_name="New Teacher"),
    "20 notes": lambda app: write_notes(app, 20),
}

# Without the screens: only what the server then holds matters.
BY_ITSELF = {"class", "expense", "teacher", "20 notes"}


def use(app: DesktopApp) -> None:
    while True:
        print("READY", flush=True)
        request = sys.stdin.readline().strip()
        if request == "close":
            return
        name, _, argument = request.partition(" > ")
        arguments = [argument] if argument else []
        if name in BY_ITSELF:
            with app.calls_of_the_test():
                REQUESTS[name](app, *arguments)
        else:
            REQUESTS[name](app, *arguments)


DesktopApp(server_url).run(username, password, use)
