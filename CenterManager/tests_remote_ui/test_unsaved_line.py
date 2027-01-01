"""BUG-012: an open form says itself that its content is not saved.

The banner of the main window is behind the form, so each form that saves
through the server shows one line, keeps what was entered and can save it
again when the server is back.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Callable

import pytest
from PySide6.QtWidgets import (
    QAbstractSpinBox, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QInputDialog,
    QLabel, QLineEdit, QListWidget, QPlainTextEdit,
)

from centermanager.ui.admin_workspace.role_form_dialog import RoleFormDialog
from centermanager.ui.admin_workspace.user_form_dialog import UserFormDialog
from centermanager.ui.assessment.assessment_detail import AssessmentDetailDialog
from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.class_workspace.class_assignment_dialog import ClassAssignmentDialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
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
from centermanager.ui.finance_workspace.expense_form_dialog import ExpenseFormDialog
from centermanager.ui.finance_workspace.expense_reimburse_dialog import ExpenseReimburseDialog
from centermanager.ui.finance_workspace.finance_period_config_dialog import (
    FinancePeriodConfigDialog,
)
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.finance_workspace.wallet_transfer_form_dialog import (
    WalletTransferFormDialog,
)
from centermanager.ui.parents.parent_dialog import ParentDialog
from centermanager.ui.save_errors import OUTCOME_UNKNOWN_TEXT
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.session.session_dialog import SessionDialog
from centermanager.ui.student_workspace.enrollment_pricing_dialog import EnrollmentPricingDialog
from centermanager.ui.student_workspace.notes_widget import NoteDialog, NoteEditDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager.ui.teacher_workspace.teacher_assignment_dialog import TeacherAssignmentDialog
from centermanager.ui.teacher_workspace.teacher_form_dialog import TeacherFormDialog
from centermanager.ui.unsaved_line import UnsavedLine
from test_rpc_reads import CLOSED_MONTH, TODAY

UI = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "ui"
NOT_SAVED = (
    "Chưa lưu: mất kết nối tới máy chủ. Nội dung vẫn còn trong form, "
    "kiểm tra mạng rồi bấm Lưu lại."
)


@dataclass(frozen=True)
class Form:
    open: Callable
    fill: Callable
    save: Callable
    method: str
    # What the line begins with when the user did not press a save button.
    action: str = "Chưa lưu"
    asked: tuple[str, ...] = ()
    # What the form reads before it saves; without a connection it stops there.
    reads_first: str = ""


def _press_save(dialog) -> None:
    dialog.save_btn.click()


def _press_ok(dialog) -> None:
    box = dialog.findChild(QDialogButtonBox)
    box.button(QDialogButtonBox.StandardButton.Ok).click()


def _student_page(d):
    return d.open_student(d.ids.student)


def _session(d, session_id: int) -> SessionDetailDialog:
    w = d.window
    dialog = SessionDetailDialog(
        w._session_service, w._note_service, w._highlight_service, w._student_service,
        w._class_service, w._attendance_service, session_id, parent=w,
    )
    dialog.attendance_widget.set_write_guard(
        w._collaboration_manager.ensure_write, w._notification_service
    )
    dialog.refresh_completion_controls()
    return dialog


def _class_dialog(dialog_class, class_name: str):
    def build(d):
        w = d.window
        return dialog_class(
            w._class_service, getattr(d.ids, class_name), w._collaboration_manager,
            w._notification_service, parent=w,
        )
    return build


def _transfer_dialog(d) -> EnrollmentTransferDialog:
    source = next(
        item for item in d.window._enrollment_service.get_student_history(d.ids.student)
        if item.id == d.ids.enrollment
    )
    return EnrollmentTransferDialog(
        d.window._enrollment_transfer_service, d.window._class_service, source, parent=d.window
    )


def _fill_class(dialog) -> None:
    dialog.name_edit.setText("CLS-NEW")
    for spin, value in (
        (dialog.duration_months_spin, 3), (dialog.sessions_per_week_spin, 1),
        (dialog.planned_sessions_spin, 12), (dialog.course_fee_spin, 900_000),
    ):
        spin.setValue(value)


def _fill_assessment(dialog) -> None:
    dialog.rating_widget.set_value(4)
    for edit in (dialog.strengths_edit, dialog.improvements_edit, dialog.next_goal_edit):
        edit.setPlainText("Entered text")


def _fill_transfer(dialog) -> None:
    dialog.target_combo.setCurrentIndex(1)
    dialog.reason_input.setPlainText("Level")


def _fill_attendance(dialog) -> None:
    dialog.attendance_widget._mark_all_present()
    dialog.attendance_widget._note_edits[0].setText("On time")


def _fill_teaching_note(dialog) -> None:
    # The user may have left the tab of the note before Save & Close.
    dialog.tab_widget.setCurrentIndex(0)
    dialog.note_widget.homework_edit.setPlainText("Page 14")


def _fill_highlight(dialog) -> None:
    dialog.tab_widget.setCurrentIndex(1)
    dialog.highlight_widget.student_combo.setCurrentIndex(1)
    dialog.highlight_widget.title_edit.setText("Helped a friend")


def _show_overview(dialog) -> None:
    dialog.tab_widget.setCurrentIndex(1)


def _income_form(d, income_id=None) -> IncomeFormDialog:
    w = d.window
    return IncomeFormDialog(
        w._income_service, w._student_service, w._class_service, income_id, parent=w
    )


def _fill_other_income(dialog) -> None:
    dialog.source_combo.setCurrentIndex(1)
    dialog.other_source_edit.setText("Book fair")
    dialog.amount_spin.setValue(50_000)
    dialog.invoice_combo.setCurrentIndex(1)


def _choose_contract(dialog) -> None:
    results = dialog.tuition_picker.results
    results.setCurrentRow(next(
        row for row in range(results.count())
        if results.item(row).data(0x0100).student_code == "HS-MAIN"
    ))


def _fill_tuition(dialog) -> None:
    _choose_contract(dialog)
    dialog.amount_spin.setValue(200_000)
    dialog.invoice_combo.setCurrentIndex(1)


def _fill_credit(dialog, amount: int) -> None:
    _choose_contract(dialog)
    dialog.amount_spin.setValue(amount)
    if amount:
        dialog.invoice_combo.setCurrentIndex(1)
    dialog.credit_enabled.setChecked(True)
    dialog.credit_amount_spin.setValue(3_000)
    dialog.credit_reason_edit.setText("Sibling")


def _fill_expense(dialog) -> None:
    dialog.desc_edit.setPlainText("Whiteboard pens")
    dialog.amount_spin.setValue(50_000)


def _reimburse_form(d) -> ExpenseReimburseDialog:
    return ExpenseReimburseDialog(
        d.window._expense_service, d.ids.advance, Decimal("60000.20"), d.ids.lesson_day,
        parent=d.window,
    )


def _period_form(d) -> FinancePeriodConfigDialog:
    return FinancePeriodConfigDialog(
        d.window._finance_period_service, d.window._collaboration_manager,
        d.window._notification_service, parent=d.window,
    )


def _fill_period(dialog) -> None:
    dialog.effective_from.setDate(TODAY + timedelta(days=40))
    dialog.duration.setValue(3)


def _fill_settlement(page) -> None:
    page.actual_cash.setText("1123456.78")
    page.actual_bank.setText("0")
    page.comment_edit.setPlainText("Counted twice")
    page.actual_cash.editingFinished.emit()
    page.actual_bank.editingFinished.emit()


FORMS = {
    "add income": Form(
        _income_form, _fill_other_income, _press_save, "IncomeService.create_income",
    ),
    "add tuition": Form(
        _income_form, _fill_tuition, _press_save, "IncomeService.create_income",
    ),
    "add tuition with credit": Form(
        _income_form, lambda f: _fill_credit(f, 200_000), _press_save,
        "IncomeService.create_tuition_payment_with_credit",
    ),
    "add tuition credit only": Form(
        _income_form, lambda f: _fill_credit(f, 0), _press_save,
        "IncomeService.create_tuition_credit_only",
    ),
    "edit income": Form(
        lambda d: _income_form(d, d.ids.income), lambda f: f.amount_spin.setValue(654_321.25),
        _press_save, "IncomeService.update_income",
    ),
    "add expense": Form(
        lambda d: ExpenseFormDialog(d.window._expense_service, parent=d.window),
        _fill_expense, _press_save, "ExpenseService.create_expense",
    ),
    "edit expense": Form(
        lambda d: ExpenseFormDialog(d.window._expense_service, d.ids.expense, parent=d.window),
        _fill_expense, _press_save, "ExpenseService.update_expense",
    ),
    "reimburse": Form(
        _reimburse_form, lambda f: f.wallet_combo.setCurrentIndex(1),
        lambda f: f.confirm_btn.click(), "ExpenseService.reimburse_expense", "Chưa hoàn trả",
    ),
    "new finance period": Form(
        _period_form, _fill_period, lambda f: f.configure_btn.click(),
        "FinancePeriodService.configure", "Chưa áp dụng cấu hình mới",
    ),
    "end finance period": Form(
        _period_form, lambda f: f.table.setCurrentCell(0, 0),
        lambda f: f.deactivate_btn.click(), "FinancePeriodService.deactivate",
        "Chưa kết thúc cấu hình", ("Kết thúc Finance Period configuration",),
    ),
    "wallet transfer": Form(
        lambda d: WalletTransferFormDialog(d.window._wallet_transfer_service, parent=d.window),
        lambda f: f.amount_edit.setText("250000.50"), _press_save,
        "WalletTransferService.create_transfer",
        reads_first="WalletTransferService.get_expected_balance",
    ),
    "settlement draft": Form(
        lambda d: d.open_finance("settlement", d.ids.lesson_day), _fill_settlement,
        _press_save, "FinancialSettlementService.save_draft",
    ),
    "confirm settlement": Form(
        lambda d: d.open_finance("settlement", d.ids.lesson_day), _fill_settlement,
        lambda f: f.confirm_btn.click(), "FinancialSettlementService.confirm",
        "Chưa chốt sổ", ("Confirm Settlement",),
    ),
    "add student": Form(
        lambda d: StudentFormDialog(d.window._student_service, parent=d.window),
        lambda f: f.full_name_edit.setText("Zoe Newcomer"),
        _press_save, "StudentService.create_student",
    ),
    "edit student": Form(
        lambda d: StudentFormDialog(d.window._student_service, d.ids.student, parent=d.window),
        lambda f: f.full_name_edit.setText("Student Renamed"),
        _press_save, "StudentService.update_student",
    ),
    "add parent": Form(
        lambda d: ParentDialog(_student_page(d)._parent_service, d.ids.student),
        lambda f: f.name_edit.setText("Parent New"),
        _press_save, "ParentService.create_parent",
    ),
    "edit parent": Form(
        lambda d: ParentDialog(_student_page(d)._parent_service, d.ids.student, d.ids.parent),
        lambda f: f.phone_edit.setText("0911111111"),
        _press_save, "ParentService.update_parent",
    ),
    "add assessment": Form(
        lambda d: AssessmentDialog(_student_page(d)._assessment_service, d.ids.student),
        _fill_assessment, _press_save, "AssessmentService.create_assessment",
    ),
    "edit assessment": Form(
        lambda d: AssessmentDialog(
            _student_page(d)._assessment_service, d.ids.student, d.ids.assessment),
        _fill_assessment, _press_save, "AssessmentService.update_assessment",
    ),
    "delete assessment": Form(
        lambda d: AssessmentDetailDialog(
            _student_page(d)._assessment_service, d.ids.assessment),
        lambda f: None, lambda f: f.delete_btn.click(),
        "AssessmentService.delete_assessment", "Chưa xóa", ("Confirm Delete",),
    ),
    "add note": Form(
        lambda d: NoteDialog(_student_page(d).notes_widget._service, d.ids.student),
        lambda f: f.content_edit.setPlainText("A note"),
        _press_ok, "StudentNoteService.create_note",
    ),
    "edit note": Form(
        lambda d: NoteEditDialog(_student_page(d).notes_widget._service, d.ids.note),
        lambda f: f.content_edit.setPlainText("Another text"),
        _press_ok, "StudentNoteService.update_note",
    ),
    "add class": Form(
        lambda d: ClassFormDialog(d.window._class_service, parent=d.window),
        _fill_class, _press_save, "ClassService.create_class",
    ),
    "edit class": Form(
        lambda d: ClassFormDialog(d.window._class_service, d.ids.target_class, parent=d.window),
        lambda f: f.course_edit.setText("Scratch 2"),
        _press_save, "ClassService.update_class",
    ),
    "assign teacher": Form(
        _class_dialog(ClassAssignmentDialog, "target_class"),
        lambda f: f.available_list.setCurrentRow(0), lambda f: f.assign_btn.click(),
        "ClassService.assign_teacher", "Chưa phân công giáo viên",
    ),
    "remove teacher": Form(
        _class_dialog(ClassAssignmentDialog, "class_"),
        lambda f: f.assigned_list.setCurrentRow(0), lambda f: f.unassign_btn.click(),
        "ClassService.remove_teacher", "Chưa gỡ giáo viên",
    ),
    "transfer": Form(
        _transfer_dialog, _fill_transfer, lambda f: f.transfer_button.click(),
        "EnrollmentTransferService.transfer",
    ),
    "add session": Form(
        lambda d: SessionDialog(d.window._session_service, d.ids.class_, parent=d.window),
        lambda f: f.title_edit.setText("Lesson new"),
        _press_save, "SessionService.create_session",
    ),
    "edit session": Form(
        lambda d: SessionDialog(
            d.window._session_service, d.ids.class_, d.ids.second_session, parent=d.window),
        lambda f: f.title_edit.setText("Lesson renamed"),
        _press_save, "SessionService.update_session",
    ),
    "attendance": Form(
        lambda d: _session(d, d.ids.session), _fill_attendance,
        lambda f: f.attendance_widget.save_btn.click(),
        "AttendanceService.save_session_attendance",
    ),
    "teaching note": Form(
        lambda d: _session(d, d.ids.session), _fill_teaching_note,
        lambda f: f.close_btn.click(), "SessionNoteService.update_note",
    ),
    "delete teaching note": Form(
        lambda d: _session(d, d.ids.session), _show_overview,
        lambda f: f.note_widget.delete_btn.click(),
        "SessionNoteService.delete_note", "Chưa xóa", ("Confirm Delete",),
    ),
    "add highlight": Form(
        lambda d: _session(d, d.ids.session), _fill_highlight,
        lambda f: f.highlight_widget.add_btn.click(),
        "StudentHighlightService.create_highlight",
    ),
    "delete highlight": Form(
        lambda d: _session(d, d.ids.session), _show_overview,
        lambda f: f.highlight_widget._delete_highlight(f.highlight_widget._highlights[0].id),
        "StudentHighlightService.delete_highlight", "Chưa xóa", ("Confirm Delete",),
    ),
}


def _week_block(dialog) -> None:
    dialog.start.setTime(time(18, 0))
    dialog.end.setTime(time(20, 0))


def _press_dialog_save(dialog) -> None:
    box = dialog.findChild(QDialogButtonBox)
    box.button(QDialogButtonBox.StandardButton.Save).click()


def _entry(dialog_class, save, *args) -> Callable:
    """An entry dialog of the Employee workspace, as its screen opens it on a server."""
    def build(d):
        dialog = dialog_class(*(arg(d) for arg in args), d.window)
        dialog.save_before_closing(lambda: save(d, dialog.values()))
        return dialog
    return build


def _assign_dialog(d) -> TeacherAssignmentDialog:
    w = d.window
    return TeacherAssignmentDialog(
        w._teacher_assignment_service, d.ids.teacher, w._collaboration_manager,
        w._notification_service, parent=w,
    )


def _user_form(d, user_id=None) -> UserFormDialog:
    return UserFormDialog(d.window._permission_service, user_id, d.window)


def _fill_user(dialog) -> None:
    dialog.username_edit.setText("newcomer")
    dialog.full_name_edit.setText("New Comer")
    # A chosen password, so that no second dialog shows it.
    dialog.temp_password_edit.setText("Chosen-password-1")


def _role_form(d, role_id=None) -> RoleFormDialog:
    return RoleFormDialog(d.window._permission_service, role_id, d.window)


def _fill_role(dialog) -> None:
    if not dialog._is_edit:
        dialog.name_edit.setText("assistant")
    dialog.display_name_edit.setText("Assistant")
    dialog._permission_checks["class.view"].setChecked(True)


FORMS |= {
    "add teacher": Form(
        lambda d: TeacherFormDialog(d.window._teacher_service, parent=d.window),
        lambda f: f.full_name_edit.setText("Teacher New"),
        _press_save, "TeacherService.create_teacher",
    ),
    "edit teacher": Form(
        lambda d: TeacherFormDialog(d.window._teacher_service, d.ids.teacher, parent=d.window),
        lambda f: f.phone_edit.setText("0933333333"),
        _press_save, "TeacherService.update_teacher",
    ),
    "assign class": Form(
        _assign_dialog, lambda f: f.available_list.setCurrentRow(0),
        lambda f: f.assign_btn.click(), "TeacherAssignmentService.assign_teacher_to_class",
        "Chưa phân công lớp",
    ),
    "unassign class": Form(
        _assign_dialog, lambda f: f.assigned_list.setCurrentRow(0),
        lambda f: f.unassign_btn.click(), "TeacherAssignmentService.unassign_teacher_from_class",
        "Chưa gỡ lớp",
    ),
    "schedule rule": Form(
        _entry(ScheduleRuleDialog, lambda d, values: (
            d.window._employee_schedule_service.add_rule(d.ids.employee, *values))),
        _week_block, _press_dialog_save, "EmployeeScheduleService.add_rule",
    ),
    "schedule exception": Form(
        _entry(ScheduleExceptionDialog, lambda d, values: (
            d.window._employee_schedule_service.add_exception(d.ids.employee, *values))),
        lambda f: f.notes.setText("Holiday"),
        _press_dialog_save, "EmployeeScheduleService.add_exception",
    ),
    "work registration": Form(
        _entry(WorkRegistrationDialog, lambda d, values: (
            d.window._employee_work_registration_service.create(
                d.ids.free_employee, d.ids.next_week, *values[1:], week_start=d.ids.next_week))),
        _week_block, _press_dialog_save, "EmployeeWorkRegistrationService.create",
    ),
    "working time": Form(
        _entry(WorkingTimeBookingDialog, lambda d, values: (
            d.window._employee_working_time_service.create_booking(
                d.ids.free_employee, d.ids.worked_day, *values[1:]))),
        _week_block, _press_dialog_save, "EmployeeWorkingTimeService.create_booking",
    ),
    "weekly assignment": Form(
        _entry(WeeklyAssignmentDialog, lambda d, values: (
            d.window._employee_schedule_service.add_week_assignment(
                d.ids.employee, *values[:3], week_start=d.ids.next_week)),
            lambda d: d.ids.next_week),
        lambda f: (f.start.setTime(time(13, 0)), f.end.setTime(time(15, 0))),
        _press_dialog_save, "EmployeeScheduleService.add_week_assignment",
    ),
    "employee profile": Form(
        lambda d: d.open_employee(d.ids.employee), lambda f: f.phone.setText("0955555555"),
        _press_save, "EmployeeService.update_employee",
    ),
    "add user": Form(
        _user_form, _fill_user, _press_save, "PermissionService.create_user_with_temp_password",
    ),
    "edit user": Form(
        lambda d: _user_form(d, d.ids.target_user),
        lambda f: f.full_name_edit.setText("User Renamed"),
        _press_save, "PermissionService.update_user",
    ),
    "add role": Form(_role_form, _fill_role, _press_save, "PermissionService.create_role"),
    "edit role": Form(
        lambda d: _role_form(d, d.ids.custom_role), _fill_role,
        _press_save, "PermissionService.update_role",
    ),
    "center settings": Form(
        lambda d: d.open_page("admin", "settings"),
        lambda f: f.center_name_edit.setText("AnTech Kids"),
        _press_save, "CenterSettingsService.save",
    ),
}


def _content(dialog) -> list:
    """Everything that a user can enter or choose in the form."""
    values: list = [widget.text() for widget in dialog.findChildren(QLineEdit)]
    values += [widget.toPlainText() for widget in dialog.findChildren(QPlainTextEdit)]
    values += [widget.currentText() for widget in dialog.findChildren(QComboBox)]
    values += [widget.text() for widget in dialog.findChildren(QAbstractSpinBox)]
    values += [widget.isChecked() for widget in dialog.findChildren(QCheckBox)]
    values += [
        [item.text() for item in widget.selectedItems()]
        for widget in dialog.findChildren(QListWidget)
    ]
    # Showing another tab changes the order of the widgets.
    return sorted(values, key=repr)


def _lines(dialog) -> list[str]:
    return [line.text() for line in dialog.findChildren(UnsavedLine) if line.isVisible()]


def _open(broken, name: str):
    form = FORMS[name]
    dialog = form.open(broken)
    dialog.show()
    form.fill(dialog)
    QApplication.processEvents()
    broken.messages.clear()
    broken.bands.clear()
    broken.calls.clear()
    return form, dialog


def _dispose(dialog) -> None:
    if isinstance(dialog, SessionDetailDialog):
        dialog.note_widget._dirty = False
    if isinstance(dialog, QDialog):  # the settlement form is a page of the window
        dialog.reject()
        dialog.deleteLater()


@pytest.mark.parametrize("name", FORMS)
def test_form_says_it_is_not_saved_and_saves_later(broken, name) -> None:
    form, dialog = _open(broken, name)
    entered = _content(dialog)
    assert _lines(dialog) == []

    broken.lose_connection()
    form.save(dialog)
    QApplication.processEvents()
    assert dialog.isVisible()
    (line,) = _lines(dialog)
    label = next(item for item in dialog.findChildren(UnsavedLine) if item.isVisible())
    assert label.height() >= label.heightForWidth(label.width()), "the text is not cut off"
    assert label.visibleRegion().boundingRect().height() == label.height()
    if form.action == "Chưa lưu":
        assert line == NOT_SAVED
    else:
        assert line == (
            f"{form.action}: mất kết nối tới máy chủ. Hãy kiểm tra mạng rồi thử lại."
        )
    assert [title for title, _text in broken.messages] == list(form.asked)
    assert broken.bands == [] and broken.unknown == []
    assert broken.calls == [form.reads_first or form.method], "one press is one attempt"
    assert _content(dialog) == entered
    assert broken.window.connection_banner.isVisible()

    broken.restore_connection()
    form.save(dialog)
    QApplication.processEvents()
    assert broken.saved == [form.method]
    assert _lines(dialog) == []
    assert not any(item.isVisibleTo(dialog) for item in dialog.findChildren(UnsavedLine))
    _dispose(dialog)


@pytest.mark.parametrize("name", FORMS)
def test_lost_answer_never_says_not_saved(broken, name) -> None:
    form, dialog = _open(broken, name)
    broken.lose_answers_of_writes()
    form.save(dialog)
    QApplication.processEvents()
    assert _lines(dialog) == [OUTCOME_UNKNOWN_TEXT]
    shown = "\n".join(
        label.text() for label in dialog.findChildren(QLabel) if label.isVisible()
    ).lower()
    assert "chưa lưu" not in shown and "not saved" not in shown
    assert broken.unknown == [OUTCOME_UNKNOWN_TEXT]
    assert [title for title, _text in broken.messages] == list(form.asked)
    _dispose(dialog)


@pytest.mark.parametrize("break_it, text", (
    ("expire_session", "Chưa lưu: phiên đăng nhập đã hết hạn. Nội dung vẫn còn trong form, "
                       "đăng nhập lại rồi bấm Lưu lại."),
    ("fail_on_the_server", "Chưa lưu: máy chủ gặp lỗi (mã 500). Nội dung vẫn còn trong form, "
                           "chờ một lát rồi bấm Lưu lại."),
))
def test_other_problems_name_their_reason(broken, break_it, text) -> None:
    form, dialog = _open(broken, "add parent")
    getattr(broken, break_it)()
    form.save(dialog)
    QApplication.processEvents()
    assert _lines(dialog) == [text] and broken.messages == []
    _dispose(dialog)


def test_complete_session(broken) -> None:
    dialog = _session(broken, broken.ids.due_session)
    dialog.show()
    broken.messages.clear()
    broken.lose_connection()
    dialog.complete_session_btn.click()
    QApplication.processEvents()
    assert _lines(dialog) == [
        "Chưa hoàn tất buổi học: mất kết nối tới máy chủ. Hãy kiểm tra mạng rồi thử lại."
    ]
    assert broken.messages == []
    broken.restore_connection()
    dialog.complete_session_btn.click()
    QApplication.processEvents()
    assert broken.saved == ["SessionService.complete_scheduled_session"]
    assert _lines(dialog) == []
    _dispose(dialog)


def test_reopen_settlement(broken, monkeypatch) -> None:
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: ("Late invoice", True))
    page = broken.open_finance("settlement", CLOSED_MONTH)
    broken.lose_connection()
    page.reopen_btn.click()
    QApplication.processEvents()
    assert _lines(page) == [
        "Chưa mở lại kỳ: mất kết nối tới máy chủ. Hãy kiểm tra mạng rồi thử lại."
    ]
    assert broken.messages == [] and page.status_label.text() == "CONFIRMED"
    broken.restore_connection()
    page.reopen_btn.click()
    QApplication.processEvents()
    assert broken.saved == ["FinancialSettlementService.reopen"]
    assert _lines(page) == [] and page.status_label.text() == "DRAFT"


def test_settlement_figures_survive_the_retry_of_the_banner(broken) -> None:
    """"Thử lại" reads the page again, which must not empty what the user counted."""
    page = broken.open_finance("settlement", broken.ids.lesson_day)
    _fill_settlement(page)
    entered = _content(page)
    broken.lose_connection()
    page.save_btn.click()
    QApplication.processEvents()
    for _ in range(2):  # once while still offline, once online again
        broken.window.connection_banner.retry_button.click()
        QApplication.processEvents()
        assert _content(page) == entered and len(_lines(page)) == 1
        broken.restore_connection()
    assert not broken.window.connection_banner.isVisible()

    # The opening balance is not typed in, so it is the one of the server.
    assert page.opening_cash.text() == "1,000 ₫"

    # Another period shows its own figures, not the ones of this form.
    other = broken.open_finance("settlement", TODAY)
    assert other.comment_edit.toPlainText() == "" and _lines(other) == []


def _terms(dialog) -> tuple:
    return (
        dialog.start_session.value(), dialog.discount_enabled.isChecked(),
        dialog.discount_value.text(), dialog.discount_reason.text(),
    )


def _enter_terms(dialog) -> None:
    dialog.start_session.setValue(2)
    dialog.discount_enabled.setChecked(True)
    dialog.discount_value.setText("50000")
    dialog.discount_reason.setText("Sibling")


ENTERED = (2, True, "50000", "Sibling")


@pytest.mark.parametrize("problem", ("connection", "answer"))
def test_enroll_from_the_student_opens_the_terms_again(broken, monkeypatch, problem) -> None:
    page = _student_page(broken)
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    widget = page.enrollment_widget
    opened: list[list[str]] = []

    def run(dialog) -> int:
        dialog.setResult(0)
        dialog.show()
        QApplication.processEvents()
        opened.append(_lines(dialog))
        if len(opened) == 1:
            _enter_terms(dialog)
            broken.messages.clear()
            broken.lose_connection() if problem == "connection" else broken.lose_answers_of_writes()
            _press_ok(dialog)
        else:
            assert _terms(dialog) == ENTERED
            broken.restore_connection()
            if problem == "connection":
                _press_ok(dialog)
                assert _lines(dialog) == []
            else:
                dialog.reject()
        return dialog.result()

    monkeypatch.setattr(EnrollmentPricingDialog, "exec", run)
    combo = widget.class_combo
    combo.setCurrentIndex(combo.findData(broken.ids.target_class))
    widget.enroll_btn.click()
    QApplication.processEvents()

    expected = NOT_SAVED if problem == "connection" else OUTCOME_UNKNOWN_TEXT
    assert opened == [[], [expected]]
    assert broken.messages == []
    assert broken.saved == (["EnrollmentService.enroll"] if problem == "connection" else [])


def test_enroll_from_the_class_keeps_students_and_terms(broken, monkeypatch) -> None:
    dialog = _class_dialog(ClassEnrollmentDialog, "target_class")(broken)
    dialog.show()
    ids = [broken.ids.student, broken.ids.withdrawn]
    dialog._select_students(dialog.available_list, ids)
    terms: list[tuple] = []

    def run(pricing) -> int:
        pricing.setResult(0)
        if not terms:
            _enter_terms(pricing)
            broken.lose_connection()
        terms.append(_terms(pricing))
        _press_ok(pricing)
        return pricing.result()

    monkeypatch.setattr(EnrollmentPricingDialog, "exec", run)
    broken.messages.clear()
    dialog.enroll_btn.click()
    QApplication.processEvents()
    assert _lines(dialog) == [
        "Chưa ghi danh: mất kết nối tới máy chủ. Hãy kiểm tra mạng rồi thử lại."
    ]
    chosen = {item.data(0x0100) for item in dialog.available_list.selectedItems()}
    assert chosen == set(ids) and broken.messages == []

    broken.restore_connection()
    dialog.enroll_btn.click()
    QApplication.processEvents()
    assert terms == [ENTERED, ENTERED]
    assert broken.saved == ["ClassService.enroll_student"] * 2
    assert _lines(dialog) == [] and set(ids) <= set(dialog._enrolled_ids)
    dialog.accept()


def test_terms_are_not_offered_for_other_students(broken, monkeypatch) -> None:
    dialog = _class_dialog(ClassEnrollmentDialog, "target_class")(broken)
    terms: list[tuple] = []

    def run(pricing) -> int:
        if not terms:
            _enter_terms(pricing)
            broken.lose_connection()
            _press_ok(pricing)
        else:
            pricing.reject()
        terms.append(_terms(pricing))
        return pricing.result()

    monkeypatch.setattr(EnrollmentPricingDialog, "exec", run)
    dialog._select_students(dialog.available_list, [broken.ids.student])
    dialog.enroll_btn.click()
    QApplication.processEvents()
    broken.restore_connection()
    dialog.available_list.clearSelection()
    dialog._select_students(dialog.available_list, [broken.ids.withdrawn])
    dialog.enroll_btn.click()
    assert terms[0] == ENTERED and terms[1] == (1, False, "", "")
    dialog.accept()


@pytest.mark.parametrize("action", ("withdraw", "restore"))
def test_reason_is_offered_again(broken, monkeypatch, action) -> None:
    dialog = _class_dialog(ClassEnrollmentDialog, "class_")(broken)
    dialog.show()
    monkeypatch.setattr(dialog, "_ask_existing_enrollment_action", lambda _item: "restore")
    offered: list[str] = []

    def ask(*_args, text: str = "", **_kwargs):
        offered.append(text)
        if len(offered) == 1:
            broken.lose_connection()
        return text or "Moved away", True

    monkeypatch.setattr(QInputDialog, "getText", ask)
    student_list, button, student, method, line = (
        (dialog.enrolled_list, dialog.remove_btn, broken.ids.student,
         "ClassService.withdraw_student", "Chưa rút học sinh")
        if action == "withdraw" else
        (dialog.available_list, dialog.enroll_btn, broken.ids.withdrawn,
         "ClassService.restore_student", "Chưa ghi danh")
    )
    dialog._select_students(student_list, [student])
    button.click()
    QApplication.processEvents()
    assert _lines(dialog) == [
        f"{line}: mất kết nối tới máy chủ. Hãy kiểm tra mạng rồi thử lại."
    ]
    assert [item.data(0x0100) for item in student_list.selectedItems()] == [student]
    broken.restore_connection()
    button.click()
    QApplication.processEvents()
    assert offered == ["", "Moved away"]
    assert broken.saved == [method] and _lines(dialog) == []
    dialog.accept()


def test_every_dialog_of_the_open_form_rule_is_tested() -> None:
    """A new dialog with a line needs its own case here."""
    with_line = {
        path.stem for path in UI.rglob("*.py")
        if "UnsavedLine(" in path.read_text(encoding="utf-8")
    } - {"unsaved_line"}
    assert with_line == {
        "student_form_dialog", "parent_dialog", "assessment_dialog", "assessment_detail",
        "notes_widget", "class_form_dialog", "class_assignment_dialog",
        "contract_renewal_dialog",  # test_contract_renewal.py
        "class_enrollment_dialog", "enrollment_transfer_dialog", "enrollment_pricing_dialog",
        "session_dialog", "session_detail_dialog", "session_attendance_widget",
        "session_note_widget", "student_highlight_widget",
        "income_form_dialog", "expense_form_dialog", "expense_reimburse_dialog",
        "finance_period_config_dialog", "financial_settlement_page",
        "wallet_transfer_form_dialog",
        "teacher_form_dialog", "teacher_assignment_dialog", "saving_dialog",
        "employee_list_page", "user_form_dialog", "role_form_dialog", "settings_page",
    }
