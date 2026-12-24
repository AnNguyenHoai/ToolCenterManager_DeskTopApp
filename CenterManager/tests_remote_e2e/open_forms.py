"""Opens the forms of one student and one income the way a user does."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtWidgets import QApplication

from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from desktop_app import DesktopApp


def edit_student(app: DesktopApp, student_id: int, act: Callable) -> None:
    page = app.open_student(student_id)
    app.answer(StudentFormDialog, act)
    page.quick_actions.edit_btn.click()
    app.settle()


def edit_income(app: DesktopApp, income_id: int, act: Callable) -> None:
    page = app.open_finance("income")
    app.answer(IncomeFormDialog, act)
    page._show_edit_dialog(income_id)
    app.settle()


def save(dialog) -> None:
    dialog.save_btn.click()
    QApplication.processEvents()
