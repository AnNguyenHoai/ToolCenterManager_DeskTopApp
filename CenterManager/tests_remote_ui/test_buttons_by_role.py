"""TECH-106d: every button follows the approved permission table of TECH-106b.

ALLOWED_ROLES is the approved table written down in the server tests, apart from
the registry that the app reads through the manifest.
"""

from __future__ import annotations

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu, QPushButton

from centermanager.ui.class_workspace import class_list_page
from centermanager.ui.class_workspace.class_assignment_dialog import ClassAssignmentDialog
from centermanager.ui.class_workspace.class_enrollment_dialog import ClassEnrollmentDialog
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT
from centermanager.ui.student_workspace import student_list_page
from test_rpc_writes import ALLOWED_ROLES, ROLES

# Finance has neither student.view nor class.view, so it opens only the Finance workspace.
SCREEN_ROLES = tuple(role for role in ROLES if role != "finance")


def _by_text(parent, text: str) -> QPushButton:
    found = [button for button in parent.findChildren(QPushButton) if button.text() == text]
    assert found, f"No button {text!r}"
    return found[0]


def _menu(monkeypatch, module, show) -> dict:
    """The actions of a context menu, without opening it."""
    shown: dict = {}

    class RecordedMenu(QMenu):
        def exec(self, *_args):
            shown.update({action.text(): action for action in self.actions()})

    monkeypatch.setattr(module, "QMenu", RecordedMenu)
    show()
    return shown


def _student_buttons(desktop, monkeypatch) -> dict:
    page = desktop.open_student(desktop.ids.student)
    enrollment = page.enrollment_widget
    page.tab_widget.setCurrentWidget(page.enrollment_tab)
    note = page.notes_widget.container_layout.itemAt(0).widget()
    listing = desktop.student.list_page
    desktop.student.navigate_to("students")
    menu = _menu(
        monkeypatch, student_list_page, lambda: listing._on_context_menu(QPoint(), 0)
    )
    archived = _menu(monkeypatch, student_list_page, lambda: (
        listing._rows[0].update(status="ARCHIVED"),
        listing._on_context_menu(QPoint(), 0),
    ))
    return {
        "dashboard add": (desktop.student.dashboard_page.add_btn, "StudentService.create_student"),
        "list add": (listing.add_btn, "StudentService.create_student"),
        "list bulk delete": (listing.bulk_delete_btn, "StudentService.delete_student"),
        "menu edit": (menu["Sửa hồ sơ"], "StudentService.update_student"),
        "menu archive": (menu["Lưu trữ học sinh"], "StudentService.archive_student"),
        "menu delete": (menu["Xóa học sinh"], "StudentService.delete_student"),
        "menu activate": (archived["Cho học lại"], "StudentService.activate_student"),
        "edit": (page.edit_btn, "StudentService.update_student"),
        "add parent": (page.add_parent_btn, "ParentService.create_parent"),
        "add assessment": (page.assessment_section.add_btn, "AssessmentService.create_assessment"),
        "collect tuition": (page.collect_btn, "IncomeService.create_income"),
        "note add": (page.notes_widget.add_btn, "StudentNoteService.create_note"),
        "note edit": (note.edit_btn, "StudentNoteService.update_note"),
        "note delete": (note.delete_btn, "StudentNoteService.delete_note"),
        "transfer": (_by_text(enrollment, "Chuyển lớp"), "EnrollmentTransferService.transfer"),
        "refund": (_by_text(enrollment, "Hoàn học phí"), "TuitionAdjustmentService.refund"),
        "credit": (_by_text(enrollment, "Giảm học phí"),
                   "TuitionAdjustmentService.credit_adjustment"),
        "freeze": (_by_text(enrollment, "Tạm dừng học phí"), "EnrollmentService.freeze"),
        "complete": (_by_text(enrollment, "Hoàn thành khóa"), "EnrollmentService.complete"),
        "withdraw": (_by_text(enrollment, "Cho nghỉ"), "EnrollmentService.withdraw"),
    }


def _class_buttons(desktop, monkeypatch) -> dict:
    page = desktop.open_class(desktop.ids.class_)
    listing = desktop.class_.list_page
    desktop.class_.navigate_to("classes")
    rows = {item.id: row for row, item in enumerate(listing._classes)}
    listing._filtered = list(listing._classes)
    menu = _menu(monkeypatch, class_list_page, lambda: listing._on_context_menu(
        QPoint(), rows[desktop.ids.class_]))
    archived = _menu(monkeypatch, class_list_page, lambda: listing._on_context_menu(
        QPoint(), rows[desktop.ids.archived_class]))
    collaboration = desktop.window._collaboration_manager
    enrollment = ClassEnrollmentDialog(
        page._class_service, desktop.ids.class_, collaboration,
        desktop.window._notification_service, parent=page,
    )
    return {
        "list add": (listing.add_btn, "ClassService.create_class"),
        "list bulk archive": (listing.bulk_archive_btn, "ClassService.archive_class"),
        "menu edit": (menu["Sửa lớp"], "ClassService.update_class"),
        "menu archive": (menu["Lưu trữ lớp"], "ClassService.archive_class"),
        "menu restore": (archived["Khôi phục lớp"], "ClassService.restore_class"),
        "edit": (page.edit_btn, "ClassService.update_class"),
        "add session": (page.add_session_btn, "SessionService.create_session"),
        "assign teacher": (_by_text(page.teacher_container, "Phân công giáo viên"),
                           "ClassService.assign_teacher"),
        "remove teacher": (_by_text(page.teacher_container, "Gỡ"),
                           "ClassService.remove_teacher"),
        "transfer": (_by_text(page.student_container, "Chuyển lớp"),
                     "EnrollmentTransferService.transfer"),
        "withdraw": (_by_text(page.student_container, "Cho nghỉ"),
                     "ClassService.withdraw_student"),
        "enroll": (_by_text(page.student_container, "Ghi danh học sinh"),
                   "ClassService.enroll_student"),
        "renew": (_by_text(page, "Gia hạn hợp đồng"), "ClassService.renew_student"),
        "dialog enroll": (enrollment.enroll_btn, "ClassService.enroll_student"),
        "dialog withdraw": (enrollment.remove_btn, "ClassService.withdraw_student"),
        "dialog reconcile": (enrollment.reconcile_btn,
                             "ClassService.reconcile_legacy_enrollment_duplicate"),
    }


def _session_buttons(desktop, _monkeypatch) -> dict:
    taught = desktop.session_window(desktop.ids.session)
    due = desktop.session_window(desktop.ids.due_session)
    return {
        "more": (taught.more_btn, "SessionService.update_session"),
        "complete": (due.complete_btn, "SessionService.complete_scheduled_session"),
        "mark all": (taught.attendance_widget.mark_all_btn,
                     "AttendanceService.save_session_attendance"),
    }


@pytest.mark.parametrize("buttons, role", [
    *((buttons, role) for buttons in (_student_buttons, _class_buttons) for role in SCREEN_ROLES),
    # Reception has no lesson.view and cannot open a session; see the next test.
    *((_session_buttons, role) for role in SCREEN_ROLES if role != "reception"),
])
def test_buttons_are_enabled_for_exactly_the_approved_roles(
    desktop, monkeypatch, buttons, role
) -> None:
    window = desktop(role)
    found = buttons(window, monkeypatch)
    enabled = {name: control.isEnabled() for name, (control, _method) in found.items()}
    assert enabled == {
        name: role in ALLOWED_ROLES[method] for name, (_control, method) in found.items()
    }
    for name, (control, _method) in found.items():
        assert (control.toolTip() == NOT_PERMITTED_TEXT) is (not enabled[name]), name


def test_reception_sees_the_class_but_no_sessions(desktop) -> None:
    window = desktop("reception")
    page = window.open_class(window.ids.class_)
    assert "không có quyền" in page.schedule_widget.table.item(0, 0).text()
    assert page.schedule_widget.table.cellWidget(0, 5) is None
    assert window.messages == []


def test_finance_cannot_open_student_or_class(desktop) -> None:
    opened = desktop("finance")
    window = opened.window
    for name in ("student", "reports", "class"):
        assert window.global_sidebar._items[name].isHidden()
    for workspace in (window.student_workspace, window.class_workspace):
        assert workspace.message == NOT_PERMITTED_TEXT
    window._on_workspace_selected("class")
    assert window.central_stack.currentWidget() is window.home_page
    assert opened.messages == []


@pytest.mark.parametrize("role", SCREEN_ROLES)
def test_class_assignment_dialog_follows_the_table(desktop, role) -> None:
    window = desktop(role)
    page = window.open_class(window.ids.class_)
    assert page._can_manage_teacher_assignments() is (
        role in ALLOWED_ROLES["ClassService.assign_teacher"]
    )
    assert ClassAssignmentDialog._can_manage_assignments(None) is (
        role in ALLOWED_ROLES["ClassService.assign_teacher"]
    )


def test_edit_session_controls_are_gone(desktop) -> None:
    window = desktop("teacher").window
    bar = window.app_top_bar
    window.resize(1700, 900)
    for control in (
        bar.start_edit_button, bar.finish_edit_button, bar.cancel_edit_button,
        bar.mode_badge, bar.editor_badge, bar.transaction_label, bar.guidance_label,
    ):
        assert control.isHidden() or bar.edit_strip.isHidden() and bar.edit_strip.isAncestorOf(control)
    assert window.student_workspace.list_page.edit_state_banner.isHidden()
    assert "Khôi phục" not in [button.text() for button in bar.findChildren(QPushButton)]
