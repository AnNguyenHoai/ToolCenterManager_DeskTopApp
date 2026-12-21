"""Business logic services, exposed through a lazy compatibility surface.

Importing this package must not eagerly load desktop/platform integrations:
the server reuses selected service modules without installing the desktop
write-transaction guard or importing Qt/Git/SQLCipher dependencies.
"""
from __future__ import annotations

from importlib import import_module


_EXPORT_MODULES = {
    "StudentService": "student_service",
    "ParentService": "parent_service",
    "TimelineService": "timeline_service",
    "AssessmentService": "assessment_service",
    "StudentSummaryService": "student_summary_service",
    "StudentAnalyticsService": "student_analytics_service",
    "StudentServiceError": "exceptions",
    "StudentNotFoundError": "exceptions",
    "StudentValidationError": "exceptions",
    "StudentAlreadyDeletedError": "exceptions",
    "StudentNotDeletedError": "exceptions",
    "SessionService": "session_service",
    "SessionNoteService": "session_note_service",
    "ReportService": "report_service",
    "ReportPolicy": "report_policy",
    "SessionReportService": "session_report_service",
    "TeacherService": "teacher_service",
    "TeacherNotFoundError": "teacher_service",
    "TeacherValidationError": "teacher_service",
    "TeacherAssignmentService": "teacher_assignment_service",
    "TeacherDocumentService": "teacher_document_service",
    "TeacherTimelineService": "teacher_timeline_service",
    "ClassService": "class_service",
    "ClassNotFoundError": "class_service",
    "ClassValidationError": "class_service",
    "ClassFullError": "class_service",
    "StudentAlreadyEnrolledError": "class_service",
    "ClassTimelineService": "class_timeline_service",
    "IncomeService": "income_service",
    "ExpenseService": "expense_service",
    "ExpenseTimelineService": "expense_timeline_service",
    "OutstandingService": "outstanding_service",
    "FinanceDashboardService": "finance_dashboard_service",
    "WriteTransactionManager": "write_transaction",
}

__all__ = [
    "StudentService",
    "ParentService",
    "TimelineService",
    "AssessmentService",
    "StudentSummaryService",
    "StudentAnalyticsService",
    "StudentServiceError",
    "StudentNotFoundError",
    "StudentValidationError",
    "StudentAlreadyDeletedError",
    "StudentNotDeletedError",
    "SessionService",
    "SessionNoteService",
    "ReportService",
    "ReportPolicy",
    "SessionReportService",
    "TeacherService",
    "TeacherNotFoundError",
    "TeacherValidationError",
    "TeacherAssignmentService",
    "TeacherDocumentService",
    "TeacherTimelineService",
    "ClassService",
    "ClassNotFoundError",
    "ClassValidationError",
    "ClassFullError",
    "StudentAlreadyEnrolledError",
    "ClassTimelineService",
    "IncomeService",
    "ExpenseService",
    "ExpenseTimelineService",
    "OutstandingService",
    "FinanceDashboardService",
    "WriteTransactionManager",
]


def __getattr__(name: str):
    """Resolve legacy package-level exports only when a caller requests them."""
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    module = import_module(f".{module_name}", __name__)
    value = getattr(module, name)

    # The desktop transaction manager retains its existing safety wrapper.
    # Defer installing it until the desktop-only manager is explicitly used;
    # importing server-safe services must not import centermanager.platform.
    if name == "WriteTransactionManager":
        guard = import_module(".write_transaction_guard", __name__)
        guard.install_write_transaction_guard(value)

    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
