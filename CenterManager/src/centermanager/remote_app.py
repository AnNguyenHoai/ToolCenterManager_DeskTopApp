# -*- coding: utf-8 -*-
"""Start the desktop app on the server's data instead of a local database.

Nothing of the local runtime takes part: no bootstrap, Git, SQLCipher, Alembic,
edit lease, poller or automatic reports, and no center.db is created or opened.
"""
from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from enum import Enum
from typing import Optional, Union
from zoneinfo import ZoneInfo

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QMessageBox, QWidget

from centermanager.client import (
    AuthClient,
    HTTPTransport,
    RemoteBackend,
    RemoteCollaborationAdapter,
    RemoteEmployeeDocumentService,
    RemoteExpenseService,
    RemoteFinanceAttachmentService,
    RemoteIncomeService,
    RemoteMonthlyAttendanceExceptionService,
    RemoteStudentDocumentService,
    RemoteStudentExportService,
    RemoteStudentImportService,
    RemoteStudentReportService,
    RemoteStudentService,
    RemoteTeacherDocumentService,
    RemoteWalletTransferService,
    forget_stored_session,
    sign_outs,
)
from centermanager.client.server_address import parse_server_address, server_display_name
from centermanager.core.based_on import RowVersion
from centermanager.core.clock import reset_clock, set_clock, zoned_clock
from centermanager.core.config import Config
from centermanager.core.private_files import close_private_files
from centermanager.core.version import APPLICATION_VERSION
from centermanager.events.event_bus import EventBus
from centermanager.models.user import User
from centermanager.platform.notification import NotificationService
from centermanager.services.employee_schedule_service import EmployeeScheduleService
from centermanager.services.employee_work_registration_service import EmployeeWorkRegistrationService
from centermanager.services.employee_working_time_service import EmployeeWorkingTimeService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.ui.design_system.desktop import (
    WindowPlace, place_first_window, use_app_style,
)
from centermanager.ui.edit_access import use_server_permissions
from centermanager.ui.find_widgets import top_level_widgets
from centermanager.ui.remote_errors import RemoteErrorPresenter
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.remote_main_window import RemoteMainWindow
from centermanager.ui.remote_server_dialog import INVALID_ADDRESS_TEXT, RemoteServerDialog

logger = logging.getLogger(__name__)

# MainWindow argument -> service on the server.
_SERVER_SERVICES = {
    "parent_service": "ParentService",
    "timeline_service": "TimelineService",
    "assessment_service": "AssessmentService",
    "summary_service": "StudentSummaryService",
    "session_service": "SessionService",
    "dashboard_service": "StudentDashboardService",
    "home_service": "HomeDashboardService",
    "student_note_service": "StudentNoteService",
    "analytics_service": "StudentAnalyticsService",
    "filter_service": "StudentFilterService",
    "class_service": "ClassService",
    "enrollment_service": "EnrollmentService",
    "class_timeline_service": "ClassTimelineService",
    "outstanding_service": "OutstandingService",
    "attendance_service": "AttendanceService",
    "tuition_adjustment_service": "TuitionAdjustmentService",
    "enrollment_transfer_service": "EnrollmentTransferService",
    "student_overview_service": "StudentOverviewService",
    "finance_dashboard_service": "FinanceDashboardService",
    "settlement_service": "FinancialSettlementService",
    "diagnostics_service": "FinanceDiagnosticsService",
    "tuition_period_movement_service": "TuitionPeriodMovementService",
    "tuition_detail_service": "TuitionDetailService",
    "teacher_service": "TeacherService",
    "teacher_assignment_service": "TeacherAssignmentService",
    "teacher_assignment_service_for_class": "TeacherAssignmentService",
    "teacher_timeline_service": "TeacherTimelineService",
    "employee_service": "EmployeeService",
    "employee_admin_management_service": "EmployeeAdminManagementService",
    "audit_service": "AuditService",
}

# Used only by screens and buttons that server mode locks. They stay None, so a
# missed lock fails instead of reading or writing data on this computer.
_LOCKED_SERVICES = (
    "system_operations_service",
    "admin_data_reset_service",
    "backup_operations_service",
    "git_config_service",
    "module_registry",
)


class RemoteFinancePeriodService:
    """Periods on the server; the bounds of a period are plain date arithmetic."""

    get_period_bounds = staticmethod(FinancePeriodService.get_period_bounds)

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("FinancePeriodService")

    def __getattr__(self, name: str):
        return getattr(self.__dict__["_remote"], name)


class RemoteEmployeeScheduleService:
    """Working schedules on the server; a week is plain date arithmetic."""

    week_start = staticmethod(EmployeeScheduleService.week_start)
    next_week = staticmethod(EmployeeScheduleService.next_week)

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("EmployeeScheduleService")

    def __getattr__(self, name: str):
        return getattr(self.__dict__["_remote"], name)


class RemoteEmployeeWorkRegistrationService:
    """Work registrations on the server; weeks and permissions are known here."""

    week_start = staticmethod(EmployeeWorkRegistrationService.week_start)
    next_week = staticmethod(EmployeeWorkRegistrationService.next_week)

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("EmployeeWorkRegistrationService")
        self._permissions = backend.permission_service

    def can_admin_override(self, user: Optional[User] = None) -> bool:
        return self._permissions.has_permission(
            EmployeeWorkRegistrationService.ADMIN_OVERRIDE_PERMISSION, user
        )

    def __getattr__(self, name: str):
        return getattr(self.__dict__["_remote"], name)


class RemoteEmployeeWorkingTimeService:
    """Working time on the server; a duration is plain arithmetic."""

    minutes = staticmethod(EmployeeWorkingTimeService.minutes)

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("EmployeeWorkingTimeService")

    def __getattr__(self, name: str):
        return getattr(self.__dict__["_remote"], name)


class RemoteConfigurationService:
    """The center's information on the server, for the Settings page.

    The other settings of ConfigurationService belong to one computer. ``version``
    is the one the values were read at, None if nobody has saved settings yet.
    """

    # The server keeps the settings in the only row of this table.
    _TABLE, _ROW_ID = "center_settings", 1

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("CenterSettingsService")
        self._backups = backend.service("BackupStatusService")

    def load(self) -> dict[str, dict]:
        return self._answer(self._remote.load())

    def save(self, settings: Mapping[str, dict]) -> dict:
        saved = self._remote.save(settings["system"])
        return {**self._answer(saved), "restart_required": False}

    def backup_status(self) -> dict:
        """For the same page; the server alone makes and watches the backups."""
        return self._backups.get_status()

    def _answer(self, values: Mapping) -> dict:
        system = dict(values)
        updated_at = system.pop("updated_at")
        version = None if updated_at is None else RowVersion(self._TABLE, self._ROW_ID, updated_at)
        return {"system": system, "version": version}


def use_center_clock(timezone: Optional[str]) -> None:
    """Make "now" and "today" those of the center, whatever this computer shows."""
    if not timezone:
        logger.warning("[STARTUP] The server does not name its time zone; using this computer's")
        return
    try:
        set_clock(zoned_clock(ZoneInfo(timezone)))
    except (OSError, ValueError, LookupError):
        logger.error("[STARTUP] Unknown time zone %r; using this computer's", timezone)


def create_main_window(
    backend: RemoteBackend,
    event_bus: EventBus,
    errors: RemoteErrorPresenter,
    *,
    server_name: str,
) -> RemoteMainWindow:
    """Build the window for the signed-in user."""
    use_server_permissions(backend)
    use_center_clock(backend.center_timezone)
    student_service = RemoteStudentService(backend)
    window = RemoteMainWindow(
        backend=backend,
        server_name=server_name,
        **{name: backend.service(service) for name, service in _SERVER_SERVICES.items()},
        **dict.fromkeys(_LOCKED_SERVICES),
        student_service=student_service,
        export_service=RemoteStudentExportService(backend),
        import_service=RemoteStudentImportService(backend),
        report_service=RemoteStudentReportService(backend, student_service),
        monthly_attendance_exception_service=RemoteMonthlyAttendanceExceptionService(backend),
        income_service=RemoteIncomeService(backend),
        document_service=RemoteStudentDocumentService(backend),
        teacher_document_service=RemoteTeacherDocumentService(backend),
        employee_document_service=RemoteEmployeeDocumentService(backend),
        attachment_service=RemoteFinanceAttachmentService(backend),
        finance_period_service=RemoteFinancePeriodService(backend),
        expense_service=RemoteExpenseService(backend),
        wallet_transfer_service=RemoteWalletTransferService(backend),
        employee_schedule_service=RemoteEmployeeScheduleService(backend),
        employee_work_registration_service=RemoteEmployeeWorkRegistrationService(backend),
        employee_working_time_service=RemoteEmployeeWorkingTimeService(backend),
        configuration_service=RemoteConfigurationService(backend),
        permission_service=backend.permission_service,
        collaboration_manager=RemoteCollaborationAdapter(backend, event_bus),
        notification_service=NotificationService(),
        event_bus=event_bus,
    )
    errors.attach(window)
    window.signing_out.connect(errors.detach)
    window.backup_warning_line.check()
    return window


class _Next(Enum):
    """Why the window or the sign-in dialog was left, if not to end the app."""

    SIGN_IN = "sign in on the same server"
    OTHER_SERVER = "choose another server"


class _Stage:
    """Lets each window of the app stand exactly where the one before it stood."""

    def __init__(self) -> None:
        self._place: Optional[WindowPlace] = None

    def enter(self, window: QWidget) -> None:
        if self._place is None:
            place_first_window(window)
        else:
            self._place.give_to(window)

    def leave(self, window: QWidget) -> None:
        self._place = WindowPlace.of(window)


def run_remote_app(qapp: QApplication, config: Config) -> int:
    """Sign in to the configured server, then show the window until it closes."""
    forget_stored_session()
    use_app_style(qapp)
    stage = _Stage()
    server_url, problem = _configured_server(config)
    if server_url is None:
        server_url = _ask_for_server(config, stage, problem=problem)
    try:
        while server_url is not None:
            outcome = _run_on_server(qapp, server_url, stage)
            if outcome is _Next.OTHER_SERVER:
                # Cancelling the change leads back to this server.
                server_url = _ask_for_server(config, stage, address=server_url) or server_url
            elif outcome is not _Next.SIGN_IN:
                return outcome
        logger.info("[STARTUP] No server was chosen")
        return 0
    finally:
        # No window is open any more, so nobody sees this.
        sign_outs.wait()


def _configured_server(config: Config) -> tuple[Optional[str], Optional[str]]:
    """The address in config.json, or None and what is wrong with it."""
    configured = str(config.get("backend.server_url") or "").strip()
    if not configured:
        return None, None
    try:
        return parse_server_address(configured), None
    except ValueError as exc:
        logger.error("[STARTUP] Invalid backend.server_url: %s", exc)
        return None, f"Địa chỉ đang lưu không dùng được. {INVALID_ADDRESS_TEXT}"


def _ask_for_server(
    config: Config, stage: _Stage, *, address: str = "", problem: Optional[str] = None
) -> Optional[str]:
    """Let the user enter an address and remember it; None if they cancel."""
    dialog = RemoteServerDialog(address=address, problem=problem)
    stage.enter(dialog)
    result = dialog.exec()
    stage.leave(dialog)
    if result != RemoteServerDialog.DialogCode.Accepted:
        return None
    server_url = dialog.server_url
    try:
        config.set_server_url(server_url)
    except OSError as exc:
        logger.error("[STARTUP] The server address was not saved: %s", type(exc).__name__)
        QMessageBox.warning(
            None,
            "Chưa lưu được địa chỉ máy chủ",
            "App vẫn dùng địa chỉ này cho lần chạy hiện tại, nhưng lần sau sẽ hỏi lại. "
            "Kiểm tra dung lượng ổ đĩa và quyền ghi vào thư mục cài đặt.",
        )
    return server_url


def _run_on_server(qapp: QApplication, server_url: str, stage: _Stage) -> Union[int, _Next]:
    """One sign-in and its window; the exit code, or what the user wants next.

    Everything that belongs to a session is made here, so nothing of it is left for the
    next one.
    """
    others = set(top_level_widgets())
    transport = HTTPTransport(server_url, APPLICATION_VERSION)
    server_name = server_display_name(server_url)
    event_bus = EventBus()
    errors = RemoteErrorPresenter(qapp)
    backend = RemoteBackend(
        AuthClient(transport),
        APPLICATION_VERSION,
        event_dispatcher=event_bus,
        observer=errors,
    )
    window: Optional[RemoteMainWindow] = None

    def open_window() -> RemoteMainWindow:
        nonlocal window
        window = create_main_window(backend, event_bus, errors, server_name=server_name)
        window.start_page_loader()
        stage.leave(login)
        stage.enter(window)
        window.show()
        window.home_page.load_to_do()
        return window

    try:
        login = RemoteLoginDialog(
            backend.permission_service, server_name=server_name, open_window=open_window
        )
        stage.enter(login)
        result = login.exec()
        if login.failure is not None:
            raise login.failure
        if result == RemoteLoginDialog.CHANGE_SERVER:
            stage.leave(login)
            return _Next.OTHER_SERVER
        if result != RemoteLoginDialog.DialogCode.Accepted:
            logger.info("[STARTUP] Sign-in cancelled")
            return 0
        # The dialog was in front until now.
        window.raise_()
        window.activateWindow()
        # Every request would add several lines to the log, one request every 5 seconds.
        for name in ("httpx", "httpcore"):
            logging.getLogger(name).setLevel(logging.WARNING)
        backend.watch_changes()
        logger.info("[STARTUP] MainWindow shown in server mode")
        exit_code = qapp.exec()
        stage.leave(window)
        return _Next.SIGN_IN if window.signed_out else exit_code
    finally:
        if backend.user is not None:
            sign_outs.start(backend.end_session())
        if window is not None and window.signed_out:
            _delete_windows(set(top_level_widgets()) - others)
        use_server_permissions(None)
        reset_clock()
        close_private_files()


def _delete_windows(widgets: Iterable[QWidget]) -> None:
    """Now and not later: the next user must not meet them, nor a timer of theirs."""
    for widget in widgets:
        widget.hide()
        widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


__all__ = [
    "RemoteConfigurationService", "RemoteEmployeeScheduleService",
    "RemoteEmployeeWorkRegistrationService", "RemoteEmployeeWorkingTimeService",
    "RemoteFinancePeriodService", "create_main_window",
    "run_remote_app", "use_center_clock",
]
