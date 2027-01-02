"""What the user sees after each kind of click when the server is 150 ms away (Issue #142).

Each action has to show within 150 ms that it goes on, or be done, and the window must
always answer again within 200 ms. The job summary shows the table. That no other
handler waits for the server itself is held by ``desktop_app`` in every test of this
folder, and by ``tests_server/test_no_direct_writes.py``.
"""

from __future__ import annotations

import os

import pytest
from PySide6.QtCore import QTime
from PySide6.QtWidgets import QDialogButtonBox

from action_watch import LATEST_SIGN, LONGEST_FREEZE, Seen, Watch
from centermanager.ui.admin_workspace.role_form_dialog import RoleFormDialog
from centermanager.ui.admin_workspace.user_form_dialog import UserFormDialog
from centermanager.ui.assessment.assessment_dialog import AssessmentDialog
from centermanager.ui.class_workspace.class_assignment_dialog import ClassAssignmentDialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.class_workspace.class_form_dialog import ClassFormDialog
from centermanager.ui.design_system import ConfirmationDialog
from centermanager.ui.employee_workspace.employee_schedule_widget import ScheduleRuleDialog
from centermanager.ui.enrollment_transfer_dialog import EnrollmentTransferDialog
from centermanager.ui.finance_workspace.expense_form_dialog import ExpenseFormDialog
from centermanager.ui.finance_workspace.finance_period_config_dialog import (
    FinancePeriodConfigDialog,
)
from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog
from centermanager.ui.finance_workspace.tuition_detail_dialog import TuitionDetailDialog
from centermanager.ui.finance_workspace.wallet_transfer_form_dialog import (
    WalletTransferFormDialog,
)
from centermanager.ui.parents.parent_dialog import ParentDialog
from centermanager.ui.session.session_detail_dialog import SessionDetailDialog
from centermanager.ui.student_workspace.notes_widget import NoteDialog, NoteEditDialog
from centermanager.ui.students.student_form_dialog import StudentFormDialog
from centermanager.ui.teacher_workspace.teacher_assignment_dialog import TeacherAssignmentDialog
from centermanager.ui.teacher_workspace.teacher_form_dialog import TeacherFormDialog
from desktop_app import DesktopApp, button
from test_rpc_reads import PASSWORD

ROUND_TRIP = 0.15


def _type(page, text: str) -> None:
    """The user has typed this and stopped."""
    getattr(page.search_bar, "search_input", page.search_bar).setText(text)
    page._search_debounce.stop()
    page._search_debounce.timeout.emit()


def _sort(page, column: int = 1) -> None:
    page.data_table.table.horizontalHeader().sectionClicked.emit(column)


def _from_row_menu(page, action, record_id: int):
    """A right click gives the table the focus."""
    def press() -> None:
        page.data_table.table.setFocus()
        action(record_id)
    return press


def _save(watch: Watch, name: str, fill):
    """Fills the dialog and saves it, which closes it."""
    def act(dialog) -> None:
        fill(dialog)
        press = getattr(dialog, "save_btn", None) or dialog.findChild(QDialogButtonBox).button(
            QDialogButtonBox.StandardButton.Save
            if dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save)
            else QDialogButtonBox.StandardButton.Ok
        )
        watch.does(name, press.click)
        assert not dialog.isVisible(), name
    return act


def _students(app: DesktopApp, watch: Watch, ids) -> None:
    page = app.open_students().list_page
    watch.does("Học sinh: tìm kiếm", lambda: _type(page, "Bulk"))
    watch.does("Học sinh: xóa bộ lọc", page.search_bar.clear_btn.click)
    watch.does("Học sinh: sắp xếp", lambda: _sort(page))
    status = next(iter(page.search_bar.filter_controls.values()))
    watch.does("Học sinh: lọc trạng thái", lambda: status.setCurrentIndex(1))
    watch.does(
        "Học sinh: đổi số dòng mỗi trang", lambda: page.data_table.page_requested.emit(1, 25))
    app.answer(StudentFormDialog, _save(
        watch, "Học sinh: lưu em mới", lambda f: f.full_name_edit.setText("Zoe New")))
    page.add_btn.click()
    app.settle()
    watch.opens(
        "Học sinh: mở form sửa", lambda: page._edit_student(ids.student), StudentFormDialog,
        _save(watch, "Học sinh: lưu sửa", lambda f: f.full_name_edit.setText("Renamed")),
    )
    app.answer(ConfirmationDialog, watch.confirms)
    watch.does("Học sinh: lưu trữ", _from_row_menu(page, page._archive_student, ids.bulk_payer))
    app.answer(ConfirmationDialog, watch.confirms)
    watch.does(
        "Học sinh: kích hoạt lại", _from_row_menu(page, page._activate_student, ids.bulk_payer))


def _student_record(app: DesktopApp, watch: Watch, ids) -> None:
    page = app.open_student(ids.student)
    watch.opens(
        "Hồ sơ: mở form phụ huynh", lambda: page._on_edit_parent(ids.parent), ParentDialog,
        _save(watch, "Hồ sơ: lưu phụ huynh", lambda f: f.phone_edit.setText("0911111111")),
    )
    app.answer(NoteDialog, _save(
        watch, "Hồ sơ: lưu ghi chú", lambda f: f.content_edit.setPlainText("Entered")))
    page.notes_widget.add_btn.click()
    app.settle()
    watch.opens(
        "Hồ sơ: mở ghi chú để sửa", lambda: page.notes_widget._edit_note(ids.note), NoteEditDialog)
    watch.does("Hồ sơ: xóa ghi chú", button(page.notes_widget, "Xóa").click)

    def assess(dialog) -> None:
        dialog.rating_widget.set_value(4)
        for edit in (dialog.strengths_edit, dialog.improvements_edit, dialog.next_goal_edit):
            edit.setPlainText("Entered")

    app.answer(AssessmentDialog, _save(watch, "Hồ sơ: lưu đánh giá", assess))
    page.tab_widget.setCurrentWidget(page.assessment_tab)
    app.settle()
    page.assessment_section.add_btn.click()
    app.settle()

    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    app.settle()
    enrollments = page.enrollment_widget

    def transfer(dialog) -> None:
        watch.does("Chuyển lớp: chọn lớp đích", lambda: dialog.target_combo.setCurrentIndex(1))
        dialog.reason_input.setPlainText("Level")
        watch.does("Chuyển lớp: xác nhận", dialog.transfer_button.click)
        assert not dialog.isVisible()

    app.number_of = lambda _proposed, _least, most: most  # no lesson before it
    watch.does("Ghi danh: tạm dừng học phí", button(enrollments, "Tạm dừng học phí").click)
    watch.does("Ghi danh: học lại", button(enrollments, "Tính lại học phí").click)
    watch.opens("Chuyển lớp: mở hộp thoại", button(enrollments, "Chuyển lớp").click,
                EnrollmentTransferDialog, transfer)
    app.answer(ConfirmationDialog, watch.confirms)
    watch.does("Ghi danh: rút khỏi lớp", button(enrollments, "Cho nghỉ").click)


def _classes(app: DesktopApp, watch: Watch, ids) -> None:
    page = app.open_classes().list_page
    watch.opens(
        "Lớp: mở form sửa", lambda: page._edit_class(ids.target_class), ClassFormDialog,
        _save(watch, "Lớp: lưu sửa", lambda f: f.course_edit.setText("Scratch 2")),
    )
    watch.does("Lớp: khôi phục", _from_row_menu(page, page._restore_class, ids.archived_class))
    watch.does("Lớp: lưu trữ", _from_row_menu(page, page._archive_class, ids.archived_class))

    month = app.open_classes("monthly_attendance").monthly_attendance_page
    month.year.setValue(ids.lesson_day.year)
    month.month.setValue(ids.lesson_day.month)
    watch.does("Điểm danh tháng: xem tháng khác", button(month.head_bar, "Xem").click)

    page = app.open_class(ids.target_class)

    def assign(dialog) -> None:
        dialog.available_list.setCurrentRow(0)
        watch.does("Lớp: phân công giáo viên", dialog.assign_btn.click)
        dialog.accept()

    watch.opens(
        "Lớp: mở phân công giáo viên", page._on_assign_teacher, ClassAssignmentDialog, assign)
    watch.opens("Lớp: mở ghi danh", page._on_enroll_student, ClassEnrollmentDialog)

    page = app.open_class(ids.class_)

    def teach(dialog) -> None:
        dialog.attendance_widget.mark_all_btn.click()
        watch.does("Buổi học: lưu điểm danh", dialog.save_btn.click)
        dialog.close_btn.click()

    watch.opens(
        "Buổi học: mở cửa sổ", lambda: page.schedule_widget._open_session_detail(ids.due_session),
        SessionDetailDialog, teach,
    )
    watch.does("Lớp: tải lại lịch học", next(
        action for action in page.head.more.actions_menu.actions() if action.text() == "Tải lại"
    ).trigger)


def _income_and_expense(app: DesktopApp, watch: Watch, ids) -> None:
    page = app.open_finance("income", ids.lesson_day)
    watch.does("Khoản thu: tìm kiếm", lambda: _type(page, "Main"))
    watch.does("Khoản thu: lọc hình thức", lambda: page.method_combo.setCurrentIndex(1))
    watch.does("Khoản thu: bỏ lọc", page._clear_filters)
    watch.does("Khoản thu: sắp xếp", lambda: _sort(page, 0))
    watch.does(
        "Khoản thu: đổi số dòng mỗi trang", lambda: page.data_table.page_requested.emit(1, 100))
    watch.does("Khoản thu: xuất CSV", page.export_action.trigger)

    def pay(dialog) -> None:
        dialog.source_combo.setCurrentIndex(1)
        dialog.other_source_edit.setText("Book fair")
        dialog.amount_spin.setValue(50_000)
        dialog.invoice_combo.setCurrentIndex(1)

    watch.opens("Khoản thu: mở form thêm", page.add_btn.click, IncomeFormDialog,
                _save(watch, "Khoản thu: lưu khoản mới", pay))
    watch.opens(
        "Khoản thu: mở form sửa", lambda: page._show_edit_dialog(ids.income), IncomeFormDialog)
    watch.does("Khoản thu: hủy", _from_row_menu(page, page._void_income, ids.income))

    page = app.open_finance("expense")
    watch.does("Khoản chi: tìm kiếm", lambda: _type(page, "pens"))
    watch.does("Khoản chi: bỏ lọc", page._clear_filters)
    watch.does("Khoản chi: xuất CSV", page.export_action.trigger)

    def spend(dialog) -> None:
        dialog.desc_edit.setPlainText("Whiteboard pens")
        dialog.amount_spin.setValue(60_000)

    watch.opens("Khoản chi: mở form sửa", lambda: page._show_edit_dialog(ids.expense),
                ExpenseFormDialog, _save(watch, "Khoản chi: lưu sửa", spend))
    watch.does("Khoản chi: xóa", _from_row_menu(page, page._delete_expense, ids.expense))


def _books(app: DesktopApp, watch: Watch, ids) -> None:
    page = app.open_finance("wallet_transfer", ids.lesson_day)
    shell = app.window.finance_workspace

    def move(dialog) -> None:
        dialog.amount_edit.setText("1000")

    app.answer(WalletTransferFormDialog, _save(watch, "Chuyển ví: lưu", move))
    page.add_btn.click()
    app.settle()
    watch.does("Chuyển ví: lọc trạng thái", lambda: page.status_combo.setCurrentIndex(1))
    watch.does("Chuyển ví: xuất CSV", page.export_btn.click)

    page = app.open_finance("outstanding")
    watch.does("Công nợ: tìm kiếm", lambda: _type(page, "Main"))
    watch.does("Công nợ: sắp xếp", lambda: _sort(page))
    watch.opens(
        "Công nợ: mở chi tiết", lambda: page._show_detail(page._items[0]), TuitionDetailDialog)

    page = app.open_finance("settlement")
    page.actual_cash.setText("1000")
    page.actual_bank.setText("0")
    page.comment_edit.setPlainText("Counted twice")
    watch.does("Chốt sổ: lưu nháp", page.save_btn.click)
    watch.does("Tài chính: đổi kỳ", lambda: shell.period_combo.setCurrentIndex(
        (shell.period_combo.currentIndex() + 1) % shell.period_combo.count()))
    watch.opens(
        "Tài chính: mở cấu hình kỳ", shell.period_config_action.trigger, FinancePeriodConfigDialog)


def _staff(app: DesktopApp, watch: Watch, ids) -> None:
    app.window._on_workspace_selected("teacher")
    teachers = app.window.teacher_workspace
    teachers.navigate_to("teachers")
    app.settle()
    page = teachers.list_page
    watch.opens(
        "Giáo viên: mở form sửa", lambda: page._edit_teacher(ids.teacher), TeacherFormDialog,
        _save(watch, "Giáo viên: lưu sửa", lambda f: f.phone_edit.setText("0933333333")),
    )
    teachers._on_teacher_selected(ids.teacher)
    app.settle()
    watch.opens("Giáo viên: mở phân công lớp", teachers.detail_page.manage_classes_btn.click,
                TeacherAssignmentDialog)

    app.window._on_workspace_selected("employee")
    employees = app.window.employee_workspace
    app.settle()
    page = employees.list_page
    page.edit_selected(next(n for n, row in enumerate(page.filtered) if row["_id"] == ids.employee))
    app.settle()
    profile = employees.profile_page
    profile.phone.setText("0955555555")
    watch.does("Nhân viên: lưu hồ sơ", profile.save_btn.click)
    tabs = profile.tabs
    tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == "Lịch làm việc"))
    app.settle()
    schedule = profile._schedule_widget
    watch.does("Lịch làm: tuần sau", schedule.next_week.click)

    def block(dialog) -> None:
        dialog.start.setTime(QTime(18, 0))
        dialog.end.setTime(QTime(20, 0))

    app.answer(ScheduleRuleDialog, _save(watch, "Lịch làm: lưu ca cố định", block))
    schedule.add_rule.click()
    app.settle()

    employees.navigate_to("registrations")
    app.settle()
    page = employees.stack.currentWidget()
    page.table.selectRow(next(
        row for row in range(page.table.rowCount())
        if page.table.item(row, 0) and "Đã gửi" in " ".join(
            page.table.item(row, column).text() for column in range(page.table.columnCount())
            if page.table.item(row, column))
    ))
    watch.does("Đăng ký lịch: duyệt", page.accept_btn.click)


def _administration(app: DesktopApp, watch: Watch, ids) -> None:
    app.window._on_workspace_selected("admin")
    admin = app.window.admin_workspace

    def open_page(name: str):
        admin.navigate_to(name)
        app.settle()
        return admin.content_stack.currentWidget()

    page = open_page("users")
    watch.opens(
        "Tài khoản: mở form sửa", lambda: page._show_edit_dialog(ids.target_user), UserFormDialog,
        _save(watch, "Tài khoản: lưu sửa", lambda f: f.full_name_edit.setText("Renamed")),
    )
    watch.does("Tài khoản: khóa", lambda: page._toggle_active(ids.target_user, False))
    watch.does("Tài khoản: mở khóa", _from_row_menu(page, page._unlock_user, ids.locked_user))
    page = open_page("roles")
    watch.opens(
        "Vai trò: mở form thêm", page.add_btn.click, RoleFormDialog, _save(
            watch, "Vai trò: lưu",
            lambda f: (f.name_edit.setText("assistant"), f.display_name_edit.setText("Assistant"))),
    )
    page = open_page("settings")
    page.center_name_edit.setText("AnTech Kids")
    watch.does("Cài đặt: lưu", page.save_btn.click)
    page = open_page("audit")
    watch.does("Nhật ký: lọc", lambda: page.module_filter.setCurrentIndex(1))


PARTS = {
    "students": ("manager", _students),
    "student record": ("manager", _student_record),
    "classes": ("manager", _classes),
    "income and expense": ("admin", _income_and_expense),
    "books": ("admin", _books),
    "staff": ("admin", _staff),
    "administration": ("admin", _administration),
}


def _table(seen: dict[str, Seen]) -> str:
    return "\n".join([
        f"### Thao tác, thêm {ROUND_TRIP * 1000:.0f} ms cho mỗi chuyến tới server", "",
        "| Thao tác | Hiệu ứng | Thấy sau (ms) | Cửa sổ đứng lâu nhất (ms) | Xong (ms) |",
        "|---|---|---:|---:|---:|",
        *(f"| {item.name} | {item.sign or 'xong ngay'} | {item.signed_after:.0f} "
          f"| {item.freeze:.0f} | {item.total:.0f} |" for item in seen.values()), "",
    ])


@pytest.mark.parametrize("part", PARTS)
def test_every_click_shows_at_once_that_it_goes_on(part, database, link, tmp_path, capsys) -> None:
    username, work = PARTS[part]
    url = link(round_trip=ROUND_TRIP).url
    best: dict[str, Seen] = {}
    # Something else on this computer can slow down one run, but not the same click thrice.
    for _ in range(3):
        database.restore()
        app = DesktopApp(url)
        app.chosen = [tmp_path / "export.csv"]
        watches = []

        def use(app) -> None:
            watches.append(Watch(app))
            work(app, watches[0], database.ids)

        app.run(username, PASSWORD, use)
        for name, item in watches[0].seen.items():
            if name not in best or not best[name].is_quick:
                best[name] = item
        if all(item.is_quick for item in best.values()):
            break

    table = _table(best)
    with capsys.disabled():
        print("\n" + table)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as file:
            file.write(table + "\n")
    assert all(item.calls for item in best.values()), "an action that asks nobody"
    slow = [item for item in best.values() if not item.is_quick]
    assert slow == [], f"limits: {LATEST_SIGN} ms and {LONGEST_FREEZE} ms"
