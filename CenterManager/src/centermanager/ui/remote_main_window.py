# -*- coding: utf-8 -*-
"""MainWindow for a desktop that works on the server's data."""
from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING, Optional

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from centermanager.ui.find_widgets import widgets_in
from centermanager.client import sign_outs
from centermanager.core.version import APPLICATION_VERSION
from centermanager.models.permission import PermissionDefinitions
from centermanager.services.employee_service import EmployeeService
from centermanager.ui.auto_refresh import AutoRefresh, has_unsaved_input
from centermanager.ui.background_action import act_in_background
from centermanager.ui.backup_status_line import BackupWarningLine
from centermanager.ui.change_password_dialog import ChangePasswordDialog
from centermanager.ui.design_system.foundation import Button, ButtonVariant, ComponentSize, EmptyState
from centermanager.ui.design_system.tokens import COLORS, SPACING
from centermanager.ui.edit_access import NOT_PERMITTED_TEXT, can
from centermanager.ui.main_window import MainWindow
from centermanager.ui.new_data_line import NewDataLine
from centermanager.ui.page_loading import PageLoader, load_page
from centermanager.ui.remote_errors import SESSION_EXPIRED_TEXT
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.waiting_screen import WaitingScreen

if TYPE_CHECKING:
    from centermanager.client import RemoteBackend

logger = logging.getLogger(__name__)

SIGNING_OUT_TEXT = "Đang đăng xuất…"
CONNECTED_TEXT = "Đã kết nối"
NOT_CONNECTED_TEXT = "Mất kết nối"
_LOOK_AGAIN_MS = 30


class LockedWorkspacePage(QWidget):
    """Stands in for a workspace that this user or server mode cannot open."""

    SHOWN_AREAS = frozenset()

    def __init__(self, name: str, message: str, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.message = message
        layout = QVBoxLayout(self)
        layout.addWidget(EmptyState(icon=None, title=name, description=message, parent=self))

    # MainWindow calls these on a workspace; there is nothing here to load or stop.

    def navigate_to(self, _page_id: str) -> None:
        pass

    def refresh_current_student(self) -> None:
        pass

    def reload_current_page(self) -> None:
        pass

    def visible_page(self) -> QWidget:
        return self

    def stop(self) -> None:
        pass

    def dispose(self) -> None:
        pass


class ConnectionBanner(QFrame):
    """Stays visible until the problem is solved, with one way to solve it."""

    retry_requested = Signal()
    sign_in_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("ConnectionBanner")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SPACING["lg"], SPACING["sm"], SPACING["lg"], SPACING["sm"])
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        layout.addWidget(self.label, 1)
        self.retry_button = Button(
            "Thử lại", variant=ButtonVariant.SECONDARY, size=ComponentSize.SMALL, parent=self
        )
        self.retry_button.clicked.connect(self.retry_requested.emit)
        layout.addWidget(self.retry_button)
        self.sign_in_button = Button(
            "Đăng nhập lại", variant=ButtonVariant.PRIMARY, size=ComponentSize.SMALL, parent=self
        )
        self.sign_in_button.clicked.connect(self.sign_in_requested.emit)
        layout.addWidget(self.sign_in_button)
        self.setStyleSheet(
            f"QFrame#ConnectionBanner {{ background: {COLORS['state_warning_bg']}; "
            f"border: none; }}"
            f"QFrame#ConnectionBanner QLabel {{ color: {COLORS['state_warning']}; }}"
        )
        self.hide()

    def show_problem(self, text: str, *, sign_in: bool = False) -> None:
        self.label.setText(text)
        self.retry_button.setVisible(not sign_in)
        self.sign_in_button.setVisible(sign_in)
        self.show()


class RemoteMainWindow(MainWindow):
    """Every workspace on the server, except the parts that need local files.

    There is no transaction, poller, sync service or platform context here, and
    the services of files, reports and this computer are not passed in at all.
    """

    # The user has chosen to leave: from here on nothing is asked of them any more.
    signing_out = Signal()

    def __init__(self, *, backend: RemoteBackend, server_name: str, **services) -> None:
        self._backend = backend
        self._server_name = server_name
        self._signing_in = False
        self._leaving = False
        self.signed_out = False
        super().__init__(
            platform_context=None,
            sync_service=None,
            transaction_manager=None,
            poller=None,
            **services,
        )
        # Until start_page_loader: a page is filled as soon as it is opened.
        self.page_loader: Optional[PageLoader] = None
        self._auto_refresh = AutoRefresh(self, self._event_bus)

    def start_page_loader(self) -> None:
        """From now on pages are read in the background (D-030)."""
        self.page_loader = PageLoader(self, self._backend, self._event_bus)
        self.page_loader.already_filled(self.home_page)
        act_in_background(self._backend)

    def _reads_to_do_later(self) -> bool:
        return True  # Home is there after its first call (D-030).

    # ===== Composition =====

    def _runtime_version(self) -> str:
        return APPLICATION_VERSION

    def _setup_application_shell(self) -> None:
        super()._setup_application_shell()
        self.app_top_bar.use_server_mode()
        foot = self.global_sidebar.foot
        foot.use_server_mode(self._server_name)
        foot.set_state(CONNECTED_TEXT)
        foot.sign_out_requested.connect(self.sign_out)
        foot.password_change_requested.connect(self.change_password)
        self.connection_banner = ConnectionBanner(self._shell_root)
        self.connection_banner.retry_requested.connect(self.reload_current_page)
        self.connection_banner.sign_in_requested.connect(self.ask_to_sign_in_again)
        # Above the page.
        self._content_layout.insertWidget(1, self.connection_banner)
        # For the visible page if it holds unsaved input.
        self.new_data_line = NewDataLine(
            self._shell_root,
            has_unsaved_input=lambda: has_unsaved_input(self.visible_page()),
            reload=self._load_new_version,
        )
        self._content_layout.insertWidget(2, self.new_data_line)
        self.backup_warning_line = BackupWarningLine(self._backend, self._shell_root)
        self._content_layout.insertWidget(3, self.backup_warning_line)

    def _setup_student_workspace(self) -> None:
        if self._can_view_students():
            super()._setup_student_workspace()
        else:
            self.student_workspace = self._add_locked("Học sinh", NOT_PERMITTED_TEXT)

    def _setup_class_workspace(self) -> None:
        if can("ClassService.list_classes"):
            super()._setup_class_workspace()
        else:
            self.class_workspace = self._add_locked("Lớp", NOT_PERMITTED_TEXT)

    def _refresh_student_list(self) -> None:
        """The list reads its data when it is opened."""

    def _refresh_home_cards(self) -> None:
        """Home has read them when it was built, and reads them whenever it is opened."""

    def _setup_teacher_workspace(self) -> None:
        if can("TeacherService.list_teachers"):
            super()._setup_teacher_workspace()
        else:
            self.teacher_workspace = self._add_locked("Giáo viên", NOT_PERMITTED_TEXT)

    def _setup_finance_workspace(self) -> None:
        if can("FinanceDashboardService.get_dashboard_data"):
            super()._setup_finance_workspace()
        else:
            self.finance_workspace = self._add_locked("Tài chính", NOT_PERMITTED_TEXT)

    def _show_student_from_finance(self, student_id: int) -> None:
        # The finance role may not open student records, so it stays where it is.
        if self._can_view_students():
            super()._show_student_from_finance(student_id)

    def _setup_employee_workspace(self) -> None:
        if self._can_access_employee_workspace():
            super()._setup_employee_workspace()
        else:
            self.employee_workspace = self._add_locked("Nhân sự", NOT_PERMITTED_TEXT)

    def _setup_admin_workspace(self) -> None:
        if self._permission_helper.has_permission(PermissionDefinitions.USER_MANAGE):
            super()._setup_admin_workspace()
        else:
            self.admin_workspace = self._add_locked("Quản trị", NOT_PERMITTED_TEXT)

    def _add_locked(self, name: str, message: str) -> LockedWorkspacePage:
        page = LockedWorkspacePage(name, message, self)
        self.central_stack.addWidget(page)
        return page

    def _can_access_employee_workspace(self) -> bool:
        return self._permission_helper.has_permission(
            EmployeeService.VIEW_ALL
        ) or self._permission_helper.has_permission(EmployeeService.VIEW_SELF)

    def _apply_menu_permissions(self) -> None:
        # The local app opens Student for every role; the server refuses some.
        self.home_page.close_parts(
            frozenset() if self._can_view_students() else frozenset({"student"})
        )
        super()._apply_menu_permissions()
        for item in ("student", "reports"):
            self.global_sidebar.set_item_visible(item, self._can_view_students())

    def _on_workspace_selected(self, workspace_id: str) -> None:
        # Neither the menu nor Home leads there without the right to it; a link may.
        if workspace_id == "student" and isinstance(
            self.student_workspace, LockedWorkspacePage
        ):
            self.global_sidebar.set_active("student")
            self.central_stack.setCurrentWidget(self.student_workspace)
            return
        super()._on_workspace_selected(workspace_id)

    @staticmethod
    def _can_view_students() -> bool:
        return can("StudentOverviewService.list_student_page")

    def _employee_start_page(self) -> str:
        view_all = self._permission_helper.has_permission(EmployeeService.VIEW_ALL)
        return "employees" if view_all else "profile"

    # ===== Problems reported by RemoteErrorPresenter =====

    def reload_current_page(self) -> None:
        """Read the visible page again without leaving it."""
        page = self.central_stack.currentWidget()
        if page is self.home_page:
            load_page(page, always=True)
        else:
            page.reload_current_page()

    def visible_page(self) -> QWidget:
        """The page the user looks at, inside its workspace."""
        page = self.central_stack.currentWidget()
        return page if page is self.home_page else page.visible_page()

    def _load_new_version(self) -> None:
        """Replace what was entered on the visible page by the stored data."""
        page = self.visible_page()
        page.load_new_version()
        self._auto_refresh.page_was_loaded(page)

    # ===== Leaving =====

    _LOSS_TEXT = (
        "file có thể chưa được gửi hoặc chưa được lưu, nội dung chưa lưu sẽ mất."
    )

    def change_password(self) -> None:
        """The user changes the own password; the session goes on with the new one."""
        if self._leaving or self._signing_in or self._current_user is None:
            return
        dialog = ChangePasswordDialog(
            self._current_user, self._permission_service, required=False, parent=self
        )
        if dialog.exec() == ChangePasswordDialog.DialogCode.Accepted:
            self._current_user = self._backend.user
            self.app_top_bar.notify_success("Đã đổi mật khẩu.")

    def _work_that_would_be_lost(self) -> list[str]:
        if self._leaving:
            return []  # asked already
        return super()._work_that_would_be_lost() + [
            page.UNSAVED_INPUT_TEXT for page in widgets_in(self, QWidget)
            if hasattr(page, "UNSAVED_INPUT_TEXT") and has_unsaved_input(page)
        ]

    def sign_out(self) -> None:
        """Forget the user here, tell the server, then close with ``signed_out`` set."""
        if self._leaving or not self._may_cut_off_unfinished_work("đăng xuất"):
            return
        self._leaving = True
        self._stop_reading()
        self.signing_out.emit()
        self.waiting_screen = WaitingScreen()
        self.waiting_screen.say(SIGNING_OUT_TEXT)
        self.waiting_screen.cover(self)
        self.waiting_screen.setFocus()  # away from the fields and buttons below
        telling = sign_outs.start(self._backend.end_session())
        deadline = time.monotonic() + sign_outs.LONGEST_WAIT
        timer = QTimer(self)

        def look() -> None:
            ended = not telling.is_alive() and not self._backend.is_asking_for_changes()
            if ended or time.monotonic() >= deadline:
                timer.stop()
                self.signed_out = True
                self.close()

        timer.timeout.connect(look)
        timer.start(_LOOK_AGAIN_MS)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
        if event.isAccepted():  # The user may have chosen to stay.
            self._stop_reading()

    def _stop_reading(self) -> None:
        self._auto_refresh.stop()
        if self.page_loader is not None:
            self.page_loader.stop()
            act_in_background(None)

    def show_connection_problem(self, text: str) -> None:
        self.connection_banner.show_problem(text)
        self.global_sidebar.foot.set_state(NOT_CONNECTED_TEXT)

    def clear_connection_problem(self) -> None:
        self.connection_banner.hide()
        self.global_sidebar.foot.set_state(CONNECTED_TEXT)

    def show_outcome_unknown(self, text: str) -> None:
        dialog = QMessageBox(self)
        dialog.setIcon(QMessageBox.Icon.Warning)
        dialog.setWindowTitle("Chưa chắc đã lưu")
        dialog.setText(text)
        reload_button = dialog.addButton("Tải lại", QMessageBox.ButtonRole.AcceptRole)
        dialog.addButton("Đóng", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        if dialog.clickedButton() is reload_button:
            self.reload_current_page()

    def show_update_required(self, text: str) -> None:
        QMessageBox.warning(self, "Cần cập nhật ứng dụng", text)

    def ask_to_sign_in_again(self) -> None:
        """Sign the same user in again and keep the open screen."""
        if self._signing_in or self._leaving or self._current_user is None:
            return
        self._signing_in = True
        try:
            dialog = RemoteLoginDialog(
                self._permission_service, username=self._current_user.username, parent=self
            )
            signed_in = dialog.exec() == RemoteLoginDialog.DialogCode.Accepted
        finally:
            self._signing_in = False
        if not signed_in:
            self.connection_banner.show_problem(SESSION_EXPIRED_TEXT, sign_in=True)
            return
        self.connection_banner.hide()
        # An administrator may have changed the role since the last sign-in.
        self._current_user = self._backend.user
        self._role_name = self._current_user.role.name if self._current_user.role else None
        self.global_sidebar.foot.set_role_name(self._role_name or "")
        self._apply_menu_permissions()
        self._update_write_buttons()
        self.backup_warning_line.check()
        self.reload_current_page()


__all__ = ["ConnectionBanner", "LockedWorkspacePage", "RemoteMainWindow"]
