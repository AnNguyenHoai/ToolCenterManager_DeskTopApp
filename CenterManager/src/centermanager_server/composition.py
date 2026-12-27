"""Server composition of the authentication and RPC services."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy.orm import sessionmaker

from centermanager.services.permission_service import PermissionService
from centermanager_server.auth.session_service import SessionService
from centermanager_server.settings import Settings


def build_auth_services(
    session_factory: sessionmaker,
    settings: Settings,
) -> tuple[PermissionService, SessionService]:
    """Build the canonical authentication services over the server DB factory."""
    session_service = SessionService(session_factory, settings)
    permission_service = PermissionService(
        session_factory,
        on_security_event=session_service.revoke_all_for_users_in_session,
    )
    return permission_service, session_service


def build_rpc_services(
    session_factory: sessionmaker,
    permission_service: PermissionService,
    *,
    timezone: str,
    attachments_root: Path,
    backup_status_dir: Path | None = None,
) -> dict[str, object]:
    """Build the canonical RPC services on the server DB."""
    # Import model modules and the DTO before any wire payload is decoded. This
    # registers ORM mappings while keeping app-module import headless (TECH-103a).
    import centermanager.models  # noqa: F401
    from centermanager.events.handlers import HighlightTimelineHandler
    from centermanager.events.highlight_events import StudentHighlightCreated
    from centermanager.services.assessment_service import AssessmentService
    from centermanager.services.attendance_service import AttendanceService
    from centermanager.services.audit_service import AuditService
    from centermanager.services.class_timeline_service import ClassTimelineService
    from centermanager.services.employee_admin_management_service import (
        EmployeeAdminManagementService,
    )
    from centermanager.services.employee_schedule_service import EmployeeScheduleService
    from centermanager.services.employee_service import EmployeeService
    from centermanager.services.employee_work_registration_service import (
        EmployeeWorkRegistrationService,
    )
    from centermanager.services.employee_working_time_service import EmployeeWorkingTimeService
    from centermanager.services.enrollment_service import EnrollmentService
    from centermanager.services.expense_service import ExpenseService
    from centermanager.services.expense_timeline_service import ExpenseTimelineService
    from centermanager.services.finance_attachment_service import FinanceAttachmentService
    from centermanager.services.finance_dashboard_service import FinanceDashboardService
    from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
    from centermanager.services.finance_period_service import FinancePeriodService
    from centermanager.services.financial_settlement_service import FinancialSettlementService
    from centermanager.services.wallet_service import WalletService
    from centermanager.services.wallet_transfer_service import WalletTransferService
    from centermanager.services.income_service import IncomeService
    from centermanager.services.monthly_attendance_exception_service import (
        MonthlyAttendanceExceptionService,
    )
    from centermanager.services.outstanding_service import OutstandingService
    from centermanager.services.parent_service import ParentService
    from centermanager.services.session_note_service import SessionNoteService
    from centermanager.services.session_report_service import SessionReportService
    from centermanager.services.session_service import SessionService
    from centermanager.services.student_analytics_service import StudentAnalyticsService
    from centermanager.services.student_dashboard_service import StudentDashboardService
    from centermanager.services.student_document_service import StudentDocumentService
    from centermanager.services.student_export_service import StudentExportService
    from centermanager.services.student_filter_service import StudentFilterService
    from centermanager.services.student_highlight_service import StudentHighlightService
    from centermanager.services.student_import_service import StudentImportService
    from centermanager.services.student_note_service import StudentNoteService
    from centermanager.services.student_service import StudentService
    from centermanager.services.student_summary_service import StudentSummaryService
    from centermanager.services.teacher_assignment_service import TeacherAssignmentService
    from centermanager.services.teacher_document_service import TeacherDocumentService
    from centermanager.services.teacher_service import TeacherService
    from centermanager.services.teacher_timeline_service import TeacherTimelineService
    from centermanager.services.tuition_detail_service import TuitionDetailService
    from centermanager.services.tuition_period_movement_service import (
        TuitionPeriodMovementService,
    )
    from centermanager_server.center.backup_status import BackupStatusService
    from centermanager_server.center.service import CenterSettingsService
    from centermanager_server.rpc.adapters import (
        DebtScopedStudentOverviewService,
        FinanceScopedClassService,
        FinanceScopedEnrollmentTransferService,
        FinanceScopedTimelineService,
        FinanceScopedTuitionAdjustmentService,
        PerRequestHomeDashboardService,
        ProfileScopedEmployeeDocumentService,
        StudentReportService,
    )
    from centermanager_server.rpc.events import RequestEventDispatcher

    event_bus = RequestEventDispatcher()
    timeline_service = FinanceScopedTimelineService(session_factory, permission_service)
    student_service = StudentService(
        session_factory, timeline_service=timeline_service, event_bus=event_bus,
        attachments_root=attachments_root,
    )
    parent_service = ParentService(
        session_factory, timeline_service=timeline_service, event_bus=event_bus
    )
    assessment_service = AssessmentService(
        session_factory, timeline_service=timeline_service, event_bus=event_bus
    )
    summary_service = StudentSummaryService(
        student_service, parent_service, assessment_service, timeline_service, session_factory
    )
    session_service = SessionService(session_factory, event_bus=event_bus)
    event_bus.register(
        StudentHighlightCreated, HighlightTimelineHandler(timeline_service, session_service)
    )
    class_timeline_service = ClassTimelineService(session_factory)
    class_service = FinanceScopedClassService(
        session_factory,
        permission_service,
        timeline_service=class_timeline_service,
        event_bus=event_bus,
    )
    outstanding_service = OutstandingService(session_factory)
    income_service = IncomeService(
        session_factory=session_factory,
        student_service=student_service,
        class_service=class_service,
        timeline_service=timeline_service,
        permission_service=permission_service,
        event_bus=event_bus,
    )
    expense_service = ExpenseService(
        session_factory,
        ExpenseTimelineService(session_factory),
        permission_service,
        event_bus=event_bus,
    )
    wallet_service = WalletService(session_factory)
    finance_period_service = FinancePeriodService(session_factory)
    # Reports are made on request only, so none is wired here (D-019).
    attendance_service = AttendanceService(
        session_factory=session_factory,
        timeline_service=timeline_service,
        permission_service=permission_service,
        report_policy=None,
        report_service=None,
        event_bus=event_bus,
    )
    note_service = StudentNoteService(session_factory, timeline_service)
    session_note_service = SessionNoteService(session_factory, session_service)
    highlight_service = StudentHighlightService(session_factory, session_service, event_bus)
    teacher_timeline_service = TeacherTimelineService(session_factory)
    employee_service = EmployeeService(session_factory, permission_service=permission_service)
    employee_schedule_service = EmployeeScheduleService(session_factory)
    return {
        "PermissionService": permission_service,
        "AuditService": AuditService(session_factory),
        "CenterSettingsService": CenterSettingsService(session_factory, timezone=timezone),
        "BackupStatusService": BackupStatusService(backup_status_dir),
        "StudentService": student_service,
        "ParentService": parent_service,
        "StudentSummaryService": summary_service,
        "TimelineService": timeline_service,
        "AssessmentService": assessment_service,
        "StudentNoteService": note_service,
        "StudentDocumentService": StudentDocumentService(
            session_factory, timeline_service, attachments_root=attachments_root
        ),
        "StudentDashboardService": StudentDashboardService(session_factory),
        "StudentFilterService": StudentFilterService(session_factory),
        "StudentAnalyticsService": StudentAnalyticsService(session_factory),
        "StudentOverviewService": DebtScopedStudentOverviewService(
            session_factory, outstanding_service, permission_service
        ),
        "StudentExportService": StudentExportService(session_factory),
        "StudentImportService": StudentImportService(session_factory, student_service),
        "StudentReportService": StudentReportService(
            session_factory,
            permission_service,
            student_service=student_service,
            parent_service=parent_service,
            student_note_service=note_service,
            outstanding_service=outstanding_service,
            income_service=income_service,
        ),
        "SessionReportService": SessionReportService(
            session_service, session_note_service, attendance_service, class_service,
            highlight_service,
        ),
        "SessionService": session_service,
        "SessionNoteService": session_note_service,
        "StudentHighlightService": highlight_service,
        "ClassService": class_service,
        "ClassTimelineService": class_timeline_service,
        "EnrollmentService": EnrollmentService(session_factory, event_bus=event_bus),
        "EnrollmentTransferService": FinanceScopedEnrollmentTransferService(
            session_factory, permission_service
        ),
        "AttendanceService": attendance_service,
        "MonthlyAttendanceExceptionService": MonthlyAttendanceExceptionService(session_factory),
        "OutstandingService": outstanding_service,
        "IncomeService": income_service,
        "ExpenseService": expense_service,
        "FinanceAttachmentService": FinanceAttachmentService(
            session_factory, attachments_root, event_bus=event_bus
        ),
        "FinancePeriodService": finance_period_service,
        "FinanceDashboardService": FinanceDashboardService(
            income_service, expense_service, outstanding_service, finance_period_service,
            wallet_service=wallet_service,
        ),
        "WalletTransferService": WalletTransferService(
            session_factory, event_bus=event_bus, wallet_service=wallet_service
        ),
        "FinancialSettlementService": FinancialSettlementService(session_factory),
        "FinanceDiagnosticsService": FinanceDiagnosticsService(session_factory),
        "TuitionDetailService": TuitionDetailService(session_factory),
        "TuitionPeriodMovementService": TuitionPeriodMovementService(outstanding_service),
        "TuitionAdjustmentService": FinanceScopedTuitionAdjustmentService(
            session_factory, permission_service, event_bus=event_bus
        ),
        "HomeDashboardService": PerRequestHomeDashboardService(session_factory),
        "TeacherService": TeacherService(session_factory, teacher_timeline_service, event_bus),
        "TeacherTimelineService": teacher_timeline_service,
        "TeacherDocumentService": TeacherDocumentService(
            session_factory, teacher_timeline_service, event_bus,
            attachments_root=attachments_root,
        ),
        "TeacherAssignmentService": TeacherAssignmentService(
            session_factory, teacher_timeline_service, event_bus
        ),
        "EmployeeService": employee_service,
        "EmployeeDocumentService": ProfileScopedEmployeeDocumentService(
            session_factory, employee_service, attachments_root=attachments_root
        ),
        "EmployeeWorkingTimeService": EmployeeWorkingTimeService(
            session_factory, employee_schedule_service
        ),
        "EmployeeScheduleService": employee_schedule_service,
        "EmployeeWorkRegistrationService": EmployeeWorkRegistrationService(session_factory),
        "EmployeeAdminManagementService": EmployeeAdminManagementService(session_factory),
    }


__all__ = ["build_auth_services", "build_rpc_services"]
