# -*- coding: utf-8 -*-
"""Start the desktop app on the server's data instead of a local database.

Nothing of the local runtime takes part: no bootstrap, Git, SQLCipher, Alembic,
edit lease, poller or report generation, and no center.db is created or opened.
"""
from __future__ import annotations

import logging
from urllib.parse import urlsplit

from PySide6.QtWidgets import QApplication, QMessageBox

from centermanager.client import (
    AuthClient,
    HTTPTransport,
    KeyringTokenStore,
    RemoteBackend,
    RemoteCollaborationAdapter,
)
from centermanager.core.config import Config
from centermanager.core.version import APPLICATION_VERSION
from centermanager.events.event_bus import EventBus
from centermanager.platform.notification import NotificationService
from centermanager.services.expense_service import ExpenseService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.ui.edit_access import use_server_permissions
from centermanager.ui.remote_errors import RemoteErrorPresenter
from centermanager.ui.remote_login_dialog import RemoteLoginDialog
from centermanager.ui.remote_main_window import RemoteMainWindow

logger = logging.getLogger(__name__)

# MainWindow argument -> service on the server.
_SERVER_SERVICES = {
    "student_service": "StudentService",
    "parent_service": "ParentService",
    "timeline_service": "TimelineService",
    "assessment_service": "AssessmentService",
    "summary_service": "StudentSummaryService",
    "session_service": "SessionService",
    "note_service": "SessionNoteService",
    "highlight_service": "StudentHighlightService",
    "dashboard_service": "StudentDashboardService",
    "home_service": "HomeDashboardService",
    "student_note_service": "StudentNoteService",
    "document_service": "StudentDocumentService",
    "analytics_service": "StudentAnalyticsService",
    "filter_service": "StudentFilterService",
    "class_service": "ClassService",
    "enrollment_service": "EnrollmentService",
    "class_timeline_service": "ClassTimelineService",
    "income_service": "IncomeService",
    "outstanding_service": "OutstandingService",
    "attendance_service": "AttendanceService",
    "tuition_adjustment_service": "TuitionAdjustmentService",
    "enrollment_transfer_service": "EnrollmentTransferService",
    "student_overview_service": "StudentOverviewService",
    "monthly_attendance_exception_service": "MonthlyAttendanceExceptionService",
    "finance_dashboard_service": "FinanceDashboardService",
    "settlement_service": "FinancialSettlementService",
    "diagnostics_service": "FinanceDiagnosticsService",
    "tuition_period_movement_service": "TuitionPeriodMovementService",
    "tuition_detail_service": "TuitionDetailService",
}

# Used only by screens and buttons that server mode locks. They stay None, so a
# missed lock fails instead of reading or writing data on this computer.
_LOCKED_SERVICES = (
    "export_service",
    "import_service",
    "report_service",
    "session_report_service",
    "teacher_service",
    "teacher_assignment_service",
    "teacher_assignment_service_for_class",
    "teacher_document_service",
    "teacher_timeline_service",
    "employee_service",
    "employee_document_service",
    "employee_schedule_service",
    "employee_working_time_service",
    "employee_work_registration_service",
    "employee_admin_management_service",
    "attachment_service",
    "audit_service",
    "system_operations_service",
    "admin_data_reset_service",
    "backup_operations_service",
    "configuration_service",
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


class RemoteExpenseService:
    """Expenses on the server; the CSV file is written on this computer."""

    def __init__(self, backend: RemoteBackend) -> None:
        self._remote = backend.service("ExpenseService")

    def export_expenses_csv(self, destination: str, **filters) -> int:
        """The path stays here: the server only sends the content."""
        csv_text, count = self._remote.export_expenses_csv_text(**filters)
        ExpenseService.write_csv_file(destination, csv_text)
        return count

    def __getattr__(self, name: str):
        return getattr(self.__dict__["_remote"], name)


def create_main_window(
    backend: RemoteBackend,
    event_bus: EventBus,
    errors: RemoteErrorPresenter,
    *,
    server_name: str,
) -> RemoteMainWindow:
    """Build the window for the signed-in user."""
    use_server_permissions(backend)
    window = RemoteMainWindow(
        backend=backend,
        server_name=server_name,
        **{name: backend.service(service) for name, service in _SERVER_SERVICES.items()},
        **dict.fromkeys(_LOCKED_SERVICES),
        finance_period_service=RemoteFinancePeriodService(backend),
        expense_service=RemoteExpenseService(backend),
        permission_service=backend.permission_service,
        collaboration_manager=RemoteCollaborationAdapter(backend, event_bus),
        notification_service=NotificationService(),
        event_bus=event_bus,
    )
    errors.attach(window)
    return window


def run_remote_app(qapp: QApplication, config: Config) -> int:
    """Sign in to the configured server, then show the window until it closes."""
    server_url = str(config.get("backend.server_url") or "").strip()
    try:
        transport = HTTPTransport(server_url, APPLICATION_VERSION)
    except ValueError as exc:
        logger.error("[STARTUP] Invalid backend.server_url: %s", exc)
        QMessageBox.critical(
            None,
            "Cấu hình máy chủ không hợp lệ",
            "backend.server_url phải là địa chỉ HTTPS đầy đủ, ví dụ "
            "https://may-chu.example.com. Chỉ localhost được dùng HTTP.",
        )
        return 1

    event_bus = EventBus()
    errors = RemoteErrorPresenter(qapp)
    backend = RemoteBackend(
        AuthClient(transport, KeyringTokenStore()),
        APPLICATION_VERSION,
        event_dispatcher=event_bus,
        observer=errors,
    )
    try:
        login = RemoteLoginDialog(backend.permission_service)
        if login.exec() != RemoteLoginDialog.DialogCode.Accepted:
            logger.info("[STARTUP] Sign-in cancelled")
            return 0
        window = create_main_window(
            backend, event_bus, errors, server_name=urlsplit(server_url).netloc
        )
        window.show()
        logger.info("[STARTUP] MainWindow shown in server mode")
        return qapp.exec()
    finally:
        use_server_permissions(None)
        _sign_out(backend)


def _sign_out(backend: RemoteBackend) -> None:
    if backend.user is None:
        return
    try:
        backend.logout()
    except Exception as exc:
        # The session is forgotten here; on the server it expires by itself.
        logger.warning("Sign-out did not reach the server: %s", type(exc).__name__)


__all__ = ["RemoteExpenseService", "RemoteFinancePeriodService", "create_main_window", "run_remote_app"]
