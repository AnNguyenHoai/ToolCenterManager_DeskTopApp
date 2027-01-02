# -*- coding: utf-8 -*-
"""The one place that takes the user from a record to another part of the app, and back.

A page asks with ``RecordNavigator.of(self)`` and offers only what ``can_...`` allows, so
that no menu leads to a refused page. A page without a main window has no navigator and
offers nothing. "Back" returns to where the record was opened, with the filters, page,
order, selection and scroll position that the user left there (FEAT-018).
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import date
from typing import Optional

from PySide6.QtWidgets import QDialog, QMessageBox, QWidget

from centermanager.client.read_ahead import Read
from centermanager.core.capabilities import Capability
from centermanager.ui.background_action import act, opening
from centermanager.ui.edit_access import can, holds
from centermanager.ui.page_loading import after_loading, at_once
from centermanager.ui.remote_errors import shown_by_main_window
from centermanager.ui.shared.row_actions import RowAction
from centermanager.ui.view_state import ViewState

logger = logging.getLogger(__name__)

SESSION_GONE_TEXT = "Buổi học này không còn trong dữ liệu. Có thể người khác vừa xóa."


@dataclass(frozen=True)
class _Place:
    """A page the user left through a record."""

    show: Callable[[], None]  # brings the page to the front and reads it again
    view: ViewState
    is_record: bool  # itself opened from somewhere, so it has a way back too


class RecordNavigator:
    def __init__(self, window) -> None:
        self._window = window
        # From the first page to the last record left: Outstanding, a student, a class ...
        self._trail: list[_Place] = []
        self._returning = False

    @staticmethod
    def of(widget: Optional[QWidget]) -> Optional[RecordNavigator]:
        """The navigator of the main window around ``widget``, also from inside a dialog."""
        while widget is not None:
            found = getattr(widget, "records", None)
            if isinstance(found, RecordNavigator):
                return found
            widget = widget.parentWidget()
        return None

    # ---- What the signed-in user may open ----

    @staticmethod
    def can_open_student() -> bool:
        return holds(Capability.STUDENT_VIEW) and can(
            "StudentOverviewService.list_student_page", "StudentService.get_student"
        )

    @staticmethod
    def can_open_class() -> bool:
        return holds(Capability.CLASS_VIEW) and can(
            "ClassService.list_classes", "ClassService.get_class_with_details"
        )

    @staticmethod
    def can_open_teacher() -> bool:
        return holds(Capability.TEACHER_VIEW) and can(
            "TeacherService.list_teachers", "TeacherService.get_teacher_with_details"
        )

    @staticmethod
    def can_open_employee() -> bool:
        return holds(Capability.EMPLOYEE_VIEW_ALL) and can("EmployeeService.get_employee")

    @staticmethod
    def can_view_account() -> bool:
        return holds(Capability.USER_MANAGE) and can("PermissionService.get_user")

    @staticmethod
    def can_view_session() -> bool:
        return (
            holds(Capability.LESSON_VIEW) and holds(Capability.ATTENDANCE_VIEW)
            and can("SessionService.get_session")
        )

    @staticmethod
    def can_view_finance() -> bool:
        return holds(Capability.FINANCE_VIEW)

    # ---- To another part of the app ----

    def open_student(self, student_id: int) -> None:
        if self.can_open_student():
            # Shown first: the workspace notes the page that is still in front.
            self._window.student_workspace.show_student(student_id)
            self._bring_to_front(self._window.student_workspace, "student")

    def open_student_finance(self, student_id: int) -> None:
        if self.can_open_student() and self.can_view_finance():
            self._window.student_workspace.detail_page.choose_finance_tab()
            self.open_student(student_id)

    def open_class(self, class_id: int) -> None:
        if self.can_open_class():
            self._window.class_workspace.show_class(class_id)
            self._bring_to_front(self._window.class_workspace, "class")

    def open_teacher(self, teacher_id: int) -> None:
        if self.can_open_teacher():
            self._window.teacher_workspace.show_record(teacher_id)
            self._bring_to_front(self._window.teacher_workspace, "teacher")

    def open_employee(self, employee_id: int) -> None:
        # A profile that cannot be read is told, and the page in front stays.
        if self.can_open_employee() and self._window.employee_workspace.show_employee(employee_id):
            self._bring_to_front(self._window.employee_workspace, "employee")

    def _bring_to_front(self, workspace: QWidget, item: str) -> None:
        window = self._window
        window.global_sidebar.set_active(item)
        window.central_stack.setCurrentWidget(workspace)
        window._update_waiting_status()

    # ---- Back ----

    def leaving_for(self, workspace: QWidget, record_id: int) -> None:
        """``workspace`` is about to show a record; keep the way back to the page in front."""
        if self._returning:
            return
        front = self._window.central_stack.currentWidget()
        current_record = getattr(front, "current_record", None)
        if current_record is None:
            self._trail.clear()
            return
        record = current_record()
        if front is workspace and record is not None and record[0] == record_id:
            return  # The same record is only read again.
        if record is None:
            # A page of the menu on the left: nothing before it matters any more.
            self._trail.clear()
            page_id = front.nav.active_page()
            show = lambda: front.navigate_to(page_id)  # noqa: E731
        else:
            show = lambda: front.show_record(*record)  # noqa: E731
        item = self._window.global_sidebar.active_item()

        def return_there() -> None:
            self._window.central_stack.setCurrentWidget(front)
            self._window.global_sidebar.set_active(item)
            show()

        self._trail.append(_Place(return_there, ViewState(front.visible_page()), record is not None))

    def go_back(self) -> bool:
        """Return to where the record in front was opened; False if that is not known."""
        if not self._trail:
            return False
        place = self._trail.pop()
        self._returning = True
        try:
            place.show()
        finally:
            self._returning = False
        after_loading(self._window, place.view.restore)
        self._window.statusBar().clearMessage()
        self._window._update_waiting_status()
        return True

    def forget_trail(self) -> None:
        """The user has chosen a part of the app in the menu."""
        self._trail.clear()

    # ---- Over the page in front ----
    # The dialogs are imported here, because their tables ask this module for actions.

    def view_session(self, session_id: int, parent: QWidget) -> None:
        """The session as it is stored; it is edited from the page of its class."""
        act(parent, lambda: self._view_session(session_id, parent))

    def _view_session(self, session_id: int, parent: QWidget) -> Generator:
        from centermanager.ui.session.session_detail_dialog import SessionDetailDialog

        window = self._window
        try:
            dialog = yield opening(
                lambda: SessionDetailDialog(
                    window._session_service, window._class_service, window._attendance_service,
                    session_id, parent=parent,
                ),
                lambda: SessionDetailDialog.reads(
                    window._session_service, window._attendance_service, session_id
                ),
                title="Buổi học", size=(920, 640),
            )
        except Exception as exc:
            logger.exception("Could not open session %s", session_id)
            if not shown_by_main_window(exc):
                QMessageBox.critical(parent, "Lỗi", "Không thể tải buổi học.")
            return
        if dialog.is_loaded():  # The dialog has said why it is not.
            dialog.exec()

    def view_numbered_session(self, class_id: int, session_number: int, parent: QWidget) -> None:
        """A number belongs to one session of a class (uq_session_number_per_class)."""
        act(parent, lambda: self._view_numbered_session(class_id, session_number, parent))

    def _view_numbered_session(
        self, class_id: int, session_number: int, parent: QWidget
    ) -> Generator:
        try:
            sessions = yield lambda: self._window._session_service.get_sessions_for_class(class_id)
        except Exception as exc:
            logger.exception("Could not read the sessions of class %s", class_id)
            if not shown_by_main_window(exc):
                QMessageBox.critical(parent, "Lỗi", "Không thể tải buổi học.")
            return
        for session in sessions:
            if session.session_number == session_number:
                yield from self._view_session(session.id, parent)
                return
        QMessageBox.warning(parent, "Không mở được buổi học", SESSION_GONE_TEXT)

    def view_tuition(
        self, enrollment_id: int, parent: QWidget, *, as_of_date: Optional[date] = None,
        may_open_student: bool = True,
    ) -> None:
        act(parent, lambda: self._view_tuition(
            enrollment_id, parent, as_of_date, may_open_student and self.can_open_student()
        ))

    def _view_tuition(
        self, enrollment_id: int, parent: QWidget, as_of_date: Optional[date],
        may_open_student: bool,
    ) -> Generator:
        from centermanager.ui.finance_workspace.tuition_detail_dialog import open_tuition_detail

        dialog = yield from open_tuition_detail(
            self._window._tuition_detail_service, enrollment_id, parent, as_of_date=as_of_date,
            can_open_student=may_open_student,
        )
        if dialog is not None and dialog.student_requested:
            self.open_student(dialog.student_id)

    def view_income(self, income_id: int, parent: QWidget) -> None:
        from centermanager.ui.finance_workspace.income_detail_dialog import IncomeDetailDialog

        service = self._window._income_service
        self._open(
            parent, lambda: IncomeDetailDialog(service, income_id, parent=parent),
            Read(service, "get_income", income_id),
            title="Chi tiết thu nhập", size=(520, 560),
        )

    def record_income(self, student_code: str, parent: QWidget) -> Generator:
        """The form for a payment of this student, over the page in front; True if saved."""
        from centermanager.ui.finance_workspace.income_form_dialog import IncomeFormDialog

        window = self._window
        dialog = yield opening(
            lambda: IncomeFormDialog(
                window._income_service, window._student_service, window._class_service,
                parent=parent, attachment_service=window._attachment_service,
                search_for=student_code,
            ),
            lambda: IncomeFormDialog.reads(
                window._income_service, window._attachment_service, search_for=student_code
            ),
            title="Thêm khoản thu", size=(620, 760),
        )
        return dialog.exec() == QDialog.DialogCode.Accepted

    def view_vouchers(self, income_id: int, parent: QWidget) -> None:
        """The vouchers to look at; they are added and removed on the Income page."""
        from centermanager.ui.finance_workspace.voucher_attachment_widget import (
            VoucherAttachmentDialog,
        )

        service = self._window._attachment_service
        self._open(
            parent, lambda: VoucherAttachmentDialog(
                service, "INCOME", income_id,
                title="Chứng từ khoản thu", can_modify=False, parent=parent,
            ),
            Read(service, "list_attachments", "INCOME", income_id),
            title="Chứng từ khoản thu", size=(460, 260),
        )

    def view_account(self, user_id: int, parent: QWidget) -> None:
        """The account to look at; it is changed on the Users page."""
        from centermanager.ui.admin_workspace.user_detail import show_user_detail

        show_user_detail(self._window._permission_service, user_id, parent)

    def view_payments(self, student_id: int, student_name: str, parent: QWidget) -> None:
        from centermanager.ui.finance_workspace.student_payments_dialog import (
            StudentPaymentsDialog,
        )

        service = self._window._income_service
        self._open(
            parent, lambda: StudentPaymentsDialog(
                service, student_id, student_name, parent=parent
            ),
            Read(
                service, "list_incomes", student_id=student_id, page=1, per_page=20,
                sort_by="payment_date", ascending=False,
            ),
            title=f"Các khoản đã thu · {student_name}", size=(900, 560),
        )

    @staticmethod
    def _open(
        parent: QWidget, build: Callable[[], QDialog], read: Read, *, title: str,
        size: tuple[int, int],
    ) -> None:
        def steps() -> Generator:
            dialog = yield opening(build, lambda: at_once(read), title=title, size=size)
            dialog.exec()

        act(parent, steps)

    # ---- The same entry has the same name in every menu ----

    def student_action(self, student_id: Optional[int], *, main: bool = False) -> list[RowAction]:
        if student_id is None or not self.can_open_student():
            return []
        return [RowAction("Mở học sinh", lambda: self.open_student(student_id), main)]

    def student_finance_action(self, student_id: int) -> list[RowAction]:
        if not (self.can_open_student() and self.can_view_finance()):
            return []
        return [RowAction("Xem học phí", lambda: self.open_student_finance(student_id))]

    def class_action(
        self, class_id: Optional[int], text: str = "Mở lớp", *, main: bool = False
    ) -> list[RowAction]:
        if class_id is None or not self.can_open_class():
            return []
        return [RowAction(text, lambda: self.open_class(class_id), main)]

    def teacher_action(self, teacher_id: int, *, main: bool = False) -> list[RowAction]:
        if not self.can_open_teacher():
            return []
        return [RowAction("Mở giáo viên", lambda: self.open_teacher(teacher_id), main)]

    def employee_action(self, employee_id: int) -> list[RowAction]:
        if not self.can_open_employee():
            return []
        return [RowAction("Mở hồ sơ nhân viên", lambda: self.open_employee(employee_id))]

    def account_action(self, user_id: Optional[int], parent: QWidget) -> list[RowAction]:
        if user_id is None or not self.can_view_account():
            return []
        return [RowAction("Mở tài khoản", lambda: self.view_account(user_id, parent))]

    def income_actions(self, income_id: int, parent: QWidget) -> list[RowAction]:
        """For a table of payments: the entry itself and its vouchers."""
        if not self.can_view_finance():
            return []
        return [
            RowAction("Xem khoản thu", lambda: self.view_income(income_id, parent), main=True),
            RowAction("Chứng từ…", lambda: self.view_vouchers(income_id, parent)),
        ]


def note_origin(workspace: QWidget, record_id: int) -> None:
    """Called by a workspace before it shows a record."""
    records = RecordNavigator.of(workspace)
    if records is not None:
        records.leaving_for(workspace, record_id)


def go_back(workspace: QWidget) -> bool:
    records = RecordNavigator.of(workspace)
    return records is not None and records.go_back()


__all__ = ["RecordNavigator", "go_back", "note_origin"]
