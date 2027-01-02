"""TECH-106a: every read RPC equals the direct service call and enforces its policy."""

from __future__ import annotations

import inspect
import os
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

import centermanager.models  # noqa: F401
from centermanager.core.capabilities import Capability
from centermanager.core.current_user import CurrentUserContext
from centermanager.database.base import Base
from centermanager.dto.student_filter_dto import StudentFilter
from centermanager.events.dispatcher import EventDispatcher
from centermanager.models.assessment import Assessment
from centermanager.models.attendance import Attendance
from centermanager.models.class_ import Class
from centermanager.models.class_timeline_event import ClassTimelineEvent
from centermanager.models.document import Document
from centermanager.models.enrollment import Enrollment
from centermanager.models.enrollment_freeze import EnrollmentFreeze
from centermanager.models.expense import Expense
from centermanager.models.finance_attachment import FinanceAttachment
from centermanager.models.finance_period import FinancePeriod
from centermanager.models.financial_settlement import FinancialSettlement
from centermanager.models.income import Income
from centermanager.models.note import Note
from centermanager.models.parent import Parent
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.session import Session
from centermanager.models.session_note import SessionNote
from centermanager.models.student import Student
from centermanager.models.student_highlight import StudentHighlight
from centermanager.models.teacher import Teacher
from centermanager.models.teacher_assignment import TeacherAssignment
from centermanager.models.timeline_event import TimelineEvent
from centermanager.models.user import User
from centermanager.models.wallet_transfer import WalletTransfer
from centermanager.security.password import hash_password
from centermanager.services.assessment_service import AssessmentService
from centermanager.services.attendance_service import AttendanceService
from centermanager.services.class_service import ClassNotFoundError, ClassService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.enrollment_service import EnrollmentNotFoundError, EnrollmentService
from centermanager.services.enrollment_transfer_service import (
    EnrollmentTransferService,
    EnrollmentTransferValidationError,
)
from centermanager.services.expense_service import ExpenseNotFoundError, ExpenseService
from centermanager.services.expense_timeline_service import ExpenseTimelineService
from centermanager.services.finance_attachment_service import FinanceAttachmentService
from centermanager.services.finance_dashboard_service import FinanceDashboardService
from centermanager.services.finance_diagnostics_service import FinanceDiagnosticsService
from centermanager.services.finance_period_service import FinancePeriodService
from centermanager.services.financial_settlement_service import FinancialSettlementService
from centermanager.services.wallet_service import WalletService
from centermanager.services.wallet_transfer_service import WalletTransferService
from centermanager.services.home_dashboard_service import HomeDashboardService
from centermanager.services.income_service import (
    IncomeNotFoundError,
    IncomeService,
    IncomeValidationError,
)
from centermanager.services.monthly_attendance_exception_service import (
    MonthlyAttendanceExceptionService,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.parent_service import ParentService
from centermanager.services.permission_service import PermissionDeniedError, PermissionService
from centermanager.services.session_note_service import SessionNoteService
from centermanager.services.session_report_service import SessionReportService
from centermanager.services.session_service import SessionNotFoundError, SessionService
from centermanager.services.student_analytics_service import StudentAnalyticsService
from centermanager.services.student_dashboard_service import StudentDashboardService
from centermanager.services.student_document_service import StudentDocumentService
from centermanager.services.student_export_service import StudentExportService
from centermanager.services.student_filter_service import StudentFilterService
from centermanager.services.student_highlight_service import StudentHighlightService
from centermanager.services.student_import_service import StudentImportRow, StudentImportService
from centermanager.services.student_note_service import StudentNoteService
from centermanager.services.student_overview_service import StudentOverviewService
from centermanager.services.student_report_data import StudentReportDataService
from centermanager.services.student_service import StudentService
from centermanager.services.student_summary_service import StudentSummaryService
from centermanager.services.timeline_service import TimelineService
from centermanager.services.tuition_adjustment_service import (
    TuitionAdjustmentService,
    TuitionAdjustmentValidationError,
)
from centermanager.services.tuition_detail_service import (
    TuitionDetailNotFoundError,
    TuitionDetailService,
)
from centermanager.services.tuition_period_movement_service import TuitionPeriodMovementService
from centermanager.wire import decode, decode_exception, encode
from centermanager_server.app import create_app
from centermanager_server.rpc.registry import RPC_METHODS, Requires, ServiceEnforced
from centermanager_server.settings import Settings
import admin_cases
import staff_cases
from stated_versions import current_versions

PASSWORD = "Correct-Horse-123!"
# The server runs on the center's date, whatever the zone of the test computer.
TODAY = datetime.now(ZoneInfo("Asia/Ho_Chi_Minh")).date()
# More rows than any default limit in the allowlist (10, 20 or 5).
BULK_STUDENTS = 25
MISSING_ID = 99999999
# The seeded files do not exist: see test_files.py for those that do.
ATTACHMENTS_ROOT = Path("unused")
# The month before the one of the lessons, so it is the period before that one.
LESSON_MONTH = (TODAY.replace(day=1) - timedelta(days=1)).replace(day=1)
CLOSED_MONTH = (LESSON_MONTH - timedelta(days=1)).replace(day=1)

IMPORT_ROWS = [
    StudentImportRow(
        3, None, "Trần Thị Mới", "Mới", date(2015, 3, 4), "Female", "ACTIVE", "Scratch", "=1+1"
    ),
    StudentImportRow(4, "HS7001", "Lê Văn Đủ", None, None, "Male", "ARCHIVED", None, None),
]

# The approved capability of every read method (Issue #42), kept apart from the
# registry so that changing a policy there fails here.
EXPECTED_CAPABILITY = {
    Capability.STUDENT_VIEW: {
        "StudentService.get_student",
        "StudentService.get_student_by_code",
        "StudentService.list_students",
        "StudentService.list_active_non_archived_students",
        "StudentService.search_students",
        "StudentService.search_students_page",
        "StudentService.get_student_with_relations",
        "ParentService.get_parents_for_student",
        "StudentSummaryService.get_summary",
        "AssessmentService.get_assessment",
        "AssessmentService.get_assessments_for_student",
        "AssessmentService.get_latest_assessment",
        "AssessmentService.get_all_assessments_with_student",
        "AssessmentService.get_assessments_for_student_with_student",
        "StudentNoteService.get_notes_for_student",
        "StudentNoteService.get_note_by_id",
        "TimelineService.get_student_timeline",
        "StudentDashboardService.get_stats",
        "StudentDashboardService.get_recent_activities",
        "StudentDashboardService.list_recent_class_activities",
        "StudentDashboardService.get_students_requiring_attention",
        "StudentDashboardService.get_upcoming_events",
        "StudentDashboardService.get_quick_insights",
        "StudentDashboardService.get_today_summary",
        "StudentFilterService.filter_students",
        "StudentAnalyticsService.get_dashboard_analytics",
        "StudentAnalyticsService.get_recent_students",
        "StudentDocumentService.get_documents_for_student",
        "StudentOverviewService.list_rows",
        "StudentOverviewService.list_student_page",
        "EnrollmentService.get_student_history",
        "EnrollmentService.preview_enrollment_pricing",
        "EnrollmentTransferService.preview",
    },
    Capability.CLASS_VIEW: {
        "ClassService.get_class",
        "ClassService.get_class_with_details",
        "ClassService.get_archived_class_with_details",
        "ClassService.get_historical_enrolled_students",
        "ClassService.get_enrolled_students",
        "ClassService.get_assigned_teachers",
        "ClassService.list_classes",
        "ClassService.list_archived_classes",
        "ClassService.get_active_class_overview",
        "ClassService.search_classes",
        "ClassService.list_active_teachers",
        "ClassService.list_active_students",
        "ClassService.get_active_enrollment",
        "ClassService.get_student_enrollments",
        "ClassService.get_latest_restorable_enrollment",
        "ClassService.find_legacy_enrollment_duplicates",
        "ClassService.preview_enrollment_pricing",
        "ClassService.get_contract_alerts",
        "ClassTimelineService.get_class_timeline",
        "ClassTimelineService.get_timelines_for_classes",
        "EnrollmentService.get_active_students",
        "EnrollmentService.get_latest_restorable",
        "EnrollmentService.list_freezes",
    },
    Capability.ENROLLMENT_MANAGE: {"ClassService.preview_restore_student"},
    Capability.STUDENT_UPDATE: {"ClassService.preview_renewals"},
    Capability.LESSON_VIEW: {
        "SessionService.get_session",
        "SessionService.get_sessions_for_class",
        "SessionService.get_sessions_for_classes",
        "SessionNoteService.get_note",
        "SessionNoteService.get_notes_for_sessions",
        "StudentHighlightService.get_highlights_for_session",
        "StudentHighlightService.get_highlights_for_sessions",
        "StudentHighlightService.get_highlights_for_student",
    },
    Capability.ATTENDANCE_VIEW: {
        "AttendanceService.get_roster_for_session",
        "AttendanceService.get_students_outside_session",
        "AttendanceService.get_session_sheet",
        "AttendanceService.can_edit_session_attendance",
        "AttendanceService.get_attendance_for_session",
        "AttendanceService.get_attendance_for_student",
        "AttendanceService.get_summary_for_session",
        "AttendanceService.get_session_attendance_overview",
        "AttendanceService.get_attendance_rate_for_student",
        "AttendanceService.get_missing_attendance_counts",
        "MonthlyAttendanceExceptionService.list_sessions",
        "MonthlyAttendanceExceptionService.list_rows",
        "MonthlyAttendanceExceptionService.list_student_sessions",
    },
    Capability.FINANCE_VIEW: {
        "OutstandingService.get_student_summary",
        "OutstandingService.get_outstanding_page",
        "OutstandingService.list_outstanding_classes",
        "OutstandingService.export_outstanding_csv",
        "IncomeService.export_incomes_csv",
        "ExpenseService.export_expenses_csv_text",
        "FinanceDiagnosticsService.export_findings_csv",
        "IncomeService.get_income",
        "IncomeService.list_incomes",
        "IncomeService.sum_incomes",
        "IncomeService.search_tuition_enrollment_choices",
        "IncomeService.list_tuition_enrollments",
        "IncomeService.list_student_choices",
        "IncomeService.list_class_choices",
        "ExpenseService.get_expense",
        "FinanceAttachmentService.list_attachments",
        "FinanceAttachmentService.count_for",
        "ExpenseService.list_expenses",
        "ExpenseService.sum_expenses",
        "WalletTransferService.list_transfers",
        "WalletTransferService.sum_by_direction",
        "WalletTransferService.get_expected_balance",
        "WalletTransferService.export_transfers_csv_text",
        "FinanceDashboardService.get_dashboard_data",
        "FinanceDiagnosticsService.get_findings",
        "FinancePeriodService.get_active_period",
        "FinancePeriodService.list_resolved_periods",
        "FinancePeriodService.is_period_closed",
        "TuitionDetailService.get_detail",
        "TuitionPeriodMovementService.build",
        "TuitionAdjustmentService.preview",
    },
    Capability.STUDENT_ARCHIVE: {"StudentService.preview_archive_student"},
    Capability.STUDENT_EXPORT: {"StudentExportService.list_rows"},
    Capability.STUDENT_IMPORT: {"StudentImportService.preview_rows"},
    **staff_cases.EXPECTED_CAPABILITY,
    **admin_cases.EXPECTED_CAPABILITY,
}
# Reads that need every capability listed (D-016, Issue #63).
EXPECTED_SEVERAL = {
    "FinancePeriodService.list_period_configurations": (
        Capability.FINANCE_PERIOD_VIEW, Capability.FINANCE_VIEW
    ),
    "FinancialSettlementService.get_preview": (
        Capability.FINANCE_SETTLEMENT_VIEW, Capability.FINANCE_VIEW
    ),
    "ClassService.preview_archive_class": (Capability.CLASS_DELETE, Capability.FINANCE_VIEW),
    # Issue #87, item 4. The lesson report also needs what its screen needs.
    "StudentReportService.get_student_report_data": (Capability.STUDENT_VIEW, Capability.REPORT_VIEW),
    "SessionReportService.get_session_report_data": (
        Capability.LESSON_VIEW, Capability.REPORT_VIEW, Capability.ATTENDANCE_VIEW
    ),
    **admin_cases.EXPECTED_SEVERAL,
}
SERVICE_ENFORCED = {
    "HomeDashboardService.get_workspace_summaries", *staff_cases.SERVICE_ENFORCED_READS
}

READ_METHODS = {
    f"{service}.{method}"
    for service, policies in RPC_METHODS.items()
    for method, policy in policies.items()
    if not policy.writes
}

# name -> (ids -> (args, kwargs)). Every read method needs at least one case.
PARITY_CASES = {
    "StudentService.get_student": lambda i: ((i.student,), {}),
    "StudentService.get_student_by_code": lambda i: (("HS-MAIN",), {}),
    "StudentService.list_students": lambda i: ((), {}),
    "StudentService.list_active_non_archived_students": lambda i: ((), {}),
    "StudentService.search_students": lambda i: (("Parent Main",), {}),
    "StudentService.search_students_page": lambda i: (
        (), {"enrollment_status": "enrolled", "assessment_status": "has_assessment"}
    ),
    "StudentService.get_student_with_relations": lambda i: ((i.student,), {}),
    "StudentService.preview_archive_student": lambda i: ((i.student,), {}),
    "ParentService.get_parents_for_student": lambda i: ((i.student,), {}),
    "StudentSummaryService.get_summary": lambda i: ((i.student,), {}),
    "AssessmentService.get_assessment": lambda i: ((i.assessment,), {}),
    "AssessmentService.get_assessments_for_student": lambda i: ((i.student,), {}),
    "AssessmentService.get_latest_assessment": lambda i: ((i.student,), {}),
    "AssessmentService.get_all_assessments_with_student": lambda i: ((), {}),
    "AssessmentService.get_assessments_for_student_with_student": lambda i: ((i.student,), {}),
    "StudentNoteService.get_notes_for_student": lambda i: ((i.student,), {}),
    "StudentNoteService.get_note_by_id": lambda i: ((i.note,), {}),
    "TimelineService.get_student_timeline": lambda i: ((i.student,), {}),
    "StudentDashboardService.get_stats": lambda i: ((), {}),
    "StudentDashboardService.get_recent_activities": lambda i: ((), {}),
    "StudentDashboardService.list_recent_class_activities": lambda i: ((), {}),
    "StudentDashboardService.get_students_requiring_attention": lambda i: ((), {}),
    "StudentDashboardService.get_upcoming_events": lambda i: ((), {}),
    "StudentDashboardService.get_quick_insights": lambda i: ((), {}),
    "StudentDashboardService.get_today_summary": lambda i: ((), {}),
    "StudentFilterService.filter_students": lambda i: (
        (StudentFilter(status="ACTIVE", assessment_status="has_assessment", age_min=5),), {}
    ),
    "StudentAnalyticsService.get_dashboard_analytics": lambda i: ((), {}),
    "StudentAnalyticsService.get_recent_students": lambda i: ((), {}),
    "StudentDocumentService.get_documents_for_student": lambda i: ((i.student,), {}),
    "StudentOverviewService.list_rows": lambda i: (
        (), {"year": i.lesson_day.year, "month": i.lesson_day.month, "as_of_date": TODAY}
    ),
    "StudentOverviewService.list_student_page": lambda i: (
        (), {"status": "ACTIVE", "sort_by": "sessions_left", "per_page": 500}
    ),
    "StudentExportService.list_rows": lambda i: (
        (), {"status": "ACTIVE", "enrollment_status": "enrolled", "sort_by": "full_name"}
    ),
    "StudentImportService.preview_rows": lambda i: ((IMPORT_ROWS,), {}),
    "StudentReportService.get_student_report_data": lambda i: ((i.student,), {}),
    "SessionReportService.get_session_report_data": lambda i: ((i.session,), {}),
    "ClassService.get_class": lambda i: ((i.class_,), {}),
    "ClassService.get_class_with_details": lambda i: ((i.class_,), {}),
    "ClassService.get_archived_class_with_details": lambda i: ((i.archived_class,), {}),
    "ClassService.get_historical_enrolled_students": lambda i: ((i.archived_class,), {}),
    "ClassService.get_enrolled_students": lambda i: ((i.class_,), {}),
    "ClassService.get_assigned_teachers": lambda i: ((i.class_,), {}),
    "ClassService.list_classes": lambda i: ((), {"include_archived": True}),
    "ClassService.list_archived_classes": lambda i: ((), {}),
    "ClassService.get_active_class_overview": lambda i: ((), {}),
    "ClassService.search_classes": lambda i: (("Python",), {}),
    "ClassService.list_active_teachers": lambda i: ((), {}),
    "ClassService.list_active_students": lambda i: ((), {}),
    "ClassService.get_active_enrollment": lambda i: ((i.class_, i.student), {}),
    "ClassService.get_student_enrollments": lambda i: ((i.student,), {}),
    "ClassService.get_latest_restorable_enrollment": lambda i: ((i.class_, i.withdrawn), {}),
    "ClassService.preview_restore_student": lambda i: (
        (i.class_, i.withdrawn, i.withdrawn_enrollment), {}
    ),
    "ClassService.find_legacy_enrollment_duplicates": lambda i: ((i.class_,), {}),
    "ClassService.preview_enrollment_pricing": lambda i: (
        (i.class_,), {"discount_amount": Decimal("50000")}
    ),
    "ClassService.get_contract_alerts": lambda i: (([i.class_, MISSING_ID],), {}),
    "ClassService.preview_renewals": lambda i: ((i.class_,), {}),
    "ClassService.preview_archive_class": lambda i: ((i.class_,), {}),
    "ClassTimelineService.get_class_timeline": lambda i: ((i.class_,), {}),
    "ClassTimelineService.get_timelines_for_classes": lambda i: (
        ([i.class_, i.target_class, MISSING_ID],), {"limit": 5}
    ),
    "EnrollmentService.get_student_history": lambda i: ((i.student,), {}),
    "EnrollmentService.preview_enrollment_pricing": lambda i: (
        (i.target_class,), {"enrolled_from_session": 2}
    ),
    "EnrollmentService.get_active_students": lambda i: ((i.class_,), {}),
    "EnrollmentService.get_latest_restorable": lambda i: ((i.withdrawn, i.class_), {}),
    "EnrollmentService.list_freezes": lambda i: ((i.enrollment,), {}),
    "EnrollmentTransferService.preview": lambda i: ((i.enrollment, i.target_class), {}),
    "SessionService.get_session": lambda i: ((i.session,), {}),
    "SessionService.get_sessions_for_class": lambda i: ((i.class_,), {}),
    "SessionService.get_sessions_for_classes": lambda i: (
        ([i.class_, i.target_class, MISSING_ID],), {}
    ),
    "SessionNoteService.get_note": lambda i: ((i.session,), {}),
    "SessionNoteService.get_notes_for_sessions": lambda i: (([i.session, MISSING_ID],), {}),
    "StudentHighlightService.get_highlights_for_session": lambda i: ((i.session,), {}),
    "StudentHighlightService.get_highlights_for_sessions": lambda i: (
        ([i.session, MISSING_ID],), {}
    ),
    "StudentHighlightService.get_highlights_for_student": lambda i: ((i.student,), {}),
    "AttendanceService.get_roster_for_session": lambda i: ((i.session,), {}),
    "AttendanceService.get_students_outside_session": lambda i: ((i.session,), {}),
    "AttendanceService.get_session_sheet": lambda i: ((i.session,), {}),
    "AttendanceService.can_edit_session_attendance": lambda i: ((i.session,), {}),
    "AttendanceService.get_attendance_for_session": lambda i: ((i.session,), {}),
    "AttendanceService.get_attendance_for_student": lambda i: ((i.student,), {}),
    "AttendanceService.get_summary_for_session": lambda i: ((i.session,), {}),
    "AttendanceService.get_session_attendance_overview": lambda i: ((i.session,), {}),
    "AttendanceService.get_attendance_rate_for_student": lambda i: ((i.student,), {}),
    "AttendanceService.get_missing_attendance_counts": lambda i: ((i.class_,), {}),
    "MonthlyAttendanceExceptionService.list_sessions": lambda i: (
        (), {"year": i.lesson_day.year, "month": i.lesson_day.month},
    ),
    "MonthlyAttendanceExceptionService.list_rows": lambda i: (
        (),
        {"year": i.lesson_day.year, "month": i.lesson_day.month, "include_all": True},
    ),
    "MonthlyAttendanceExceptionService.list_student_sessions": lambda i: (
        (),
        {"year": i.lesson_day.year, "month": i.lesson_day.month,
         "class_id": i.class_, "student_id": i.student},
    ),
    "OutstandingService.get_student_summary": lambda i: ((i.student,), {}),
    "OutstandingService.get_outstanding_page": lambda i: (
        (), {"view": "COURSE_BALANCES", "as_of_date": TODAY}
    ),
    "OutstandingService.list_outstanding_classes": lambda i: (
        (), {"view": "COURSE_BALANCES"}
    ),
    "OutstandingService.export_outstanding_csv": lambda i: (
        (), {"view": "COURSE_BALANCES", "on_date": i.lesson_day, "as_of_date": i.lesson_day}
    ),
    "IncomeService.export_incomes_csv": lambda i: ((), {"student_id": i.student}),
    "ExpenseService.export_expenses_csv_text": lambda i: ((), {"category": "Rent"}),
    "FinanceDiagnosticsService.export_findings_csv": lambda i: (
        (), {"as_of_date": i.lesson_day, "rule_id": "D02"}
    ),
    "IncomeService.get_income": lambda i: ((i.income,), {}),
    "IncomeService.list_incomes": lambda i: ((), {"student_id": i.student}),
    "IncomeService.sum_incomes": lambda i: ((), {"student_id": i.student}),
    "IncomeService.search_tuition_enrollment_choices": lambda i: (("HS-MAIN",), {"mode": "ALL"}),
    "IncomeService.list_tuition_enrollments": lambda i: ((i.student, i.class_), {}),
    "IncomeService.list_student_choices": lambda i: ((), {"include_archived": True}),
    "IncomeService.list_class_choices": lambda i: ((), {}),
    "ExpenseService.get_expense": lambda i: ((i.expense,), {}),
    "FinanceAttachmentService.list_attachments": lambda i: (("INCOME", i.income), {}),
    "FinanceAttachmentService.count_for": lambda i: (("INCOME", [i.income]), {}),
    "ExpenseService.list_expenses": lambda i: ((), {"category": "Rent"}),
    "ExpenseService.sum_expenses": lambda i: ((), {"category": "Rent"}),
    "WalletTransferService.list_transfers": lambda i: ((), {"status": None}),
    "WalletTransferService.sum_by_direction": lambda i: ((LESSON_MONTH, TODAY), {}),
    "WalletTransferService.get_expected_balance": lambda i: (("CASH", i.lesson_day), {}),
    "WalletTransferService.export_transfers_csv_text": lambda i: ((), {"status": None}),
    "FinanceDashboardService.get_dashboard_data": lambda i: (
        (), {"target_date": i.lesson_day}
    ),
    "FinanceDiagnosticsService.get_findings": lambda i: (
        (), {"as_of_date": TODAY, "page": 1, "per_page": 50}
    ),
    "FinancePeriodService.get_active_period": lambda i: ((), {}),
    "FinancePeriodService.list_resolved_periods": lambda i: ((TODAY,), {}),
    "FinancePeriodService.is_period_closed": lambda i: ((CLOSED_MONTH,), {}),
    "FinancePeriodService.list_period_configurations": lambda i: ((), {}),
    "FinancialSettlementService.get_preview": lambda i: ((), {"target_date": i.lesson_day}),
    "TuitionDetailService.get_detail": lambda i: ((i.enrollment,), {"as_of_date": TODAY}),
    "TuitionPeriodMovementService.build": lambda i: (
        (), {"period_start": i.lesson_day.replace(day=1), "period_end": TODAY}
    ),
    "TuitionAdjustmentService.preview": lambda i: (
        (i.enrollment,), {"origin_income_id": i.income}
    ),
    "HomeDashboardService.get_workspace_summaries": lambda i: ((), {}),
    **staff_cases.PARITY_CASES,
    **admin_cases.PARITY_CASES,
}


def _seed(factory, existing_permissions: bool = False) -> SimpleNamespace:
    """One student with every relation, each Enrollment status, and bulk rows."""
    ids = SimpleNamespace()
    # Previous month, so the lessons are past and share one reporting month.
    lesson_day = LESSON_MONTH.replace(day=10)
    ids.lesson_day = lesson_day
    with factory.begin() as db:
        permissions = {
            capability.value: Permission(
                name=capability.value, description=capability.value, category="test"
            )
            for capability in Capability
        }
        if existing_permissions:
            permissions = {row.name: row for row in db.query(Permission)}
        views = {
            capability: permissions[capability.value]
            for capability in dict.fromkeys(
                [*EXPECTED_CAPABILITY, *(item for group in EXPECTED_SEVERAL.values() for item in group)]
            )
        }
        db.add_all(permissions.values())
        password_hash = hash_password(PASSWORD)

        def add_user(username: str, granted: list[Permission]) -> None:
            role = Role(name=username, display_name=username)
            role.permissions.extend(granted)
            db.add(role)
            db.flush()
            db.add(User(
                username=username, password_hash=password_hash, full_name=username,
                role_id=role.id, is_active=True, force_password_change=False,
                login_attempts=0,
            ))

        add_user("all_reads", list(permissions.values()))
        add_user("no_reads", [])
        for capability, permission in views.items():
            add_user(f"only_{capability.name.lower()}", [permission])
            add_user(
                f"without_{capability.name.lower()}",
                [item for item in permissions.values() if item is not permission],
            )
        for name, needed in EXPECTED_SEVERAL.items():
            add_user(f"only_{name.split('.')[1]}", [permissions[item.value] for item in needed])

        teacher = Teacher(teacher_code="TCH001", full_name="Teacher Main", status="ACTIVE")
        class_ = Class(
            name="CLS001", course="Python", capacity=20, status="ACTIVE",
            course_fee=1_000_000, planned_sessions=10, sessions_per_week=2,
            duration_months=2, start_date=lesson_day,
        )
        target = Class(
            name="CLS002", course="Scratch", capacity=20, status="ACTIVE",
            course_fee=800_000, planned_sessions=8, sessions_per_week=1,
            duration_months=2, start_date=lesson_day,
        )
        archived = Class(
            name="CLS003", course="Robotics", status="ACTIVE", course_fee=500_000,
            planned_sessions=5, deleted_at=datetime(2026, 1, 2, 3, 4, 5),
        )
        birthday = TODAY + timedelta(days=3)
        main = Student(
            student_code="HS-MAIN", full_name="Student Main", status="ACTIVE",
            current_level="L1", profile_image_path="HS-MAIN/profile.png",
            date_of_birth=date(TODAY.year - 12, birthday.month, min(birthday.day, 28)),
        )
        withdrawn = Student(student_code="HS-WD", full_name="Student Withdrawn", status="ACTIVE")
        completed = Student(student_code="HS-DONE", full_name="Student Completed", status="ARCHIVED")
        rejoined = Student(student_code="HS-DUP", full_name="Student Rejoined", status="ACTIVE")
        bulk = [
            Student(student_code=f"HS-BULK-{n:02d}", full_name=f"Bulk {n:02d}", status="ACTIVE")
            for n in range(BULK_STUDENTS)
        ]
        db.add_all([teacher, class_, target, archived, main, withdrawn, completed, rejoined, *bulk])
        db.flush()
        db.add(TeacherAssignment(teacher_id=teacher.id, class_id=class_.id))

        def enroll(student, enrolled_class, status, start=1, end=None, **extra):
            end = end or enrolled_class.planned_sessions
            unit_fee = Decimal(enrolled_class.course_fee) / enrolled_class.planned_sessions
            item = Enrollment(
                student_id=student.id, class_id=enrolled_class.id,
                class_name=enrolled_class.name, course_name=enrolled_class.course,
                status=status, start_date=lesson_day - timedelta(days=30),
                agreed_course_fee=unit_fee * (end - start + 1), unit_fee=unit_fee,
                planned_sessions=enrolled_class.planned_sessions,
                enrolled_from_session=start, enrolled_until_session=end, **extra,
            )
            db.add(item)
            db.flush()
            return item

        active = enroll(main, class_, "ACTIVE")
        enroll(main, archived, "WITHDRAWN", withdrawn_from_session=3)
        withdrawal = enroll(withdrawn, class_, "WITHDRAWN", withdrawn_from_session=3)
        enroll(completed, class_, "COMPLETED", end=2)
        # A legacy remove/add duplicate: withdrawn contract inside the active one.
        enroll(rejoined, class_, "WITHDRAWN", withdrawn_from_session=3)
        enroll(rejoined, class_, "ACTIVE")
        db.add(EnrollmentFreeze(
            enrollment_id=active.id, start_session=6, end_session=7, reason="Travel"
        ))

        lessons = [
            Session(
                class_id=class_.id, session_number=number, title=f"Lesson {number}",
                scheduled_date=lesson_day + timedelta(days=number),
                actual_date=lesson_day + timedelta(days=number),
                start_time=time(18, 0), end_time=time(19, 30), status="Completed",
            )
            for number in (1, 2, 3)
        ]
        upcoming = Session(
            class_id=class_.id, session_number=4, title="Upcoming lesson",
            scheduled_date=TODAY + timedelta(days=1), status="Scheduled",
        )
        db.add_all([*lessons, upcoming])
        db.flush()
        db.add_all([
            Attendance(session_id=lessons[0].id, student_id=main.id, status="Present",
                       arrival_time=time(18, 5), teacher_note="On time"),
            Attendance(session_id=lessons[1].id, student_id=main.id, status="Absent"),
            Attendance(session_id=lessons[0].id, student_id=rejoined.id, status="Late"),
            SessionNote(session_id=lessons[0].id, teaching_progress="COMPLETED",
                        class_atmosphere="GOOD", homework="Exercise 1"),
            StudentHighlight(session_id=lessons[0].id, student_id=main.id,
                             type="POSITIVE", title="Great question"),
        ])
        assessment = Assessment(
            student_id=main.id, assessment_date=lesson_day, assessment_type="Monthly",
            overall_score=4, strengths="Logic", improvements="Typing", next_goal="Loops",
        )
        note = Note(student_id=main.id, note_type="General", content="Needs a front seat")
        income = Income(
            student_id=main.id, class_id=class_.id, enrollment_id=active.id,
            amount=Decimal("123456.7800"), income_type="Tuition", payment_method="CASH",
            payment_date=lesson_day, received_by="Cashier", status="ACTIVE",
        )
        expense = Expense(
            category="Rent", description="Room rent", amount=Decimal("2500000.5000"),
            payment_method="BANK", status="Completed", payment_date=lesson_day, paid_by="Cashier",
        )
        # Paid by a student nobody linked to a contract: finding D01.
        unlinked = Income(
            student_id=main.id, class_id=class_.id, amount=Decimal("1500.2500"),
            income_type="Tuition", payment_method="BANK", payment_date=lesson_day, status="ACTIVE",
        )
        period = FinancePeriod(
            duration_months=1, status="ACTIVE", effective_from=date(2020, 1, 1)
        )
        db.add_all([
            assessment, note, income, expense, unlinked,
            FinancialSettlement(
                finance_period_start=CLOSED_MONTH, finance_period_end=LESSON_MONTH - timedelta(days=1),
                status="CONFIRMED", confirmed_at=datetime(2020, 2, 1, 9, 0),
                actual_closing_cash=Decimal("1000"), actual_closing_bank=Decimal("0"),
                expected_closing_cash=Decimal("0"), difference_cash=Decimal("1000"),
                difference_bank=Decimal("0"), comment="Counted",
            ),
            Assessment(student_id=main.id, assessment_date=lesson_day - timedelta(days=60),
                       assessment_type="Final", overall_score=3),
            Parent(student_id=main.id, name="Parent Main", relation_type="Mother",
                   phone="0900000000", is_primary_contact=True),
            Parent(student_id=main.id, name="Parent Second", relation_type="Father"),
            period,
        ])
        db.flush()
        moved = WalletTransfer(
            transfer_date=lesson_day, finance_period_id=period.id, from_wallet="CASH",
            to_wallet="BANK", amount=Decimal("400000.50"), note="Slip 12", created_by="Cashier",
        )
        db.add(moved)
        # Distinct timestamps: ties would make both sides' order arbitrary.
        base = datetime(2026, 1, 1, 8, 0, 0)
        for number in range(BULK_STUDENTS):
            created_at = base + timedelta(minutes=number)
            db.add_all([
                TimelineEvent(student_id=main.id, event_type="System",
                              title=f"Student event {number}", created_at=created_at),
                ClassTimelineEvent(class_id=class_.id, event_type="ClassUpdated",
                                   title=f"Class event {number}", created_at=created_at),
                Income(student_id=bulk[0].id, amount=Decimal("1000"), income_type="Other",
                       payment_method="CASH", payment_date=lesson_day, status="ACTIVE",
                       created_at=created_at),
            ])
        db.flush()
        document = Document(
            student_id=main.id, file_name="form.pdf", file_path="documents/form.pdf"
        )
        voucher = FinanceAttachment(
            entity_type=FinanceAttachment.ENTITY_INCOME, entity_id=income.id,
            original_filename="receipt.pdf", stored_path="Finance/2026/01/receipt.pdf",
            mime_type="application/pdf", size_bytes=10, sha256="0" * 64,
            uploaded_by="Cashier", uploaded_at=datetime(2026, 1, 1),
        )
        db.add_all([document, voucher])
        db.flush()
        ids.withdrawn_enrollment = withdrawal.id
        ids.document, ids.voucher = document.id, voucher.id
        ids.student, ids.withdrawn, ids.bulk_payer = main.id, withdrawn.id, bulk[0].id
        ids.class_, ids.target_class, ids.archived_class = class_.id, target.id, archived.id
        ids.session, ids.enrollment, ids.income = lessons[0].id, active.id, income.id
        ids.assessment, ids.note, ids.expense = assessment.id, note.id, expense.id
        ids.wallet_transfer = moved.id
        staff_cases.seed_staff(db, ids, add_user, permissions, TODAY, BULK_STUDENTS)
        admin_cases.seed_admin(db, ids, BULK_STUDENTS)
        account = db.query(User).filter(User.username == "staff_a").one()
        ids.some_user, ids.some_role = account.id, account.role_id
    return ids


def _desktop_services(factory) -> dict[str, object]:
    """The services as app.py composes them, independent of the server composition."""
    bus = EventDispatcher()
    timeline = TimelineService(factory)
    students = StudentService(
        factory, timeline, event_bus=bus, attachments_root=ATTACHMENTS_ROOT
    )
    parents = ParentService(factory, timeline, bus)
    assessments = AssessmentService(factory, timeline, event_bus=bus)
    sessions = SessionService(factory, event_bus=bus)
    class_timeline = ClassTimelineService(factory)
    classes = ClassService(factory, timeline_service=class_timeline, event_bus=bus)
    permissions = PermissionService(factory)
    outstanding = OutstandingService(factory)
    incomes = IncomeService(factory, students, classes, timeline, permissions, event_bus=bus)
    expenses = ExpenseService(
        factory, ExpenseTimelineService(factory), permissions, event_bus=bus
    )
    notes = StudentNoteService(factory, timeline)
    session_notes = SessionNoteService(factory, sessions)
    highlights = StudentHighlightService(factory, sessions, bus)
    attendance = AttendanceService(factory, timeline, permissions, event_bus=bus)
    return {
        "TimelineService": timeline,
        "StudentService": students,
        "ParentService": parents,
        "AssessmentService": assessments,
        "SessionService": sessions,
        "SessionNoteService": session_notes,
        "StudentNoteService": notes,
        "StudentDocumentService": StudentDocumentService(
            factory, timeline, attachments_root=ATTACHMENTS_ROOT
        ),
        "StudentSummaryService": StudentSummaryService(
            students, parents, assessments, timeline, factory
        ),
        "StudentHighlightService": highlights,
        "StudentExportService": StudentExportService(factory),
        "StudentImportService": StudentImportService(factory, students),
        "StudentReportService": StudentReportDataService(
            students, parents, attendance, sessions, notes, outstanding, incomes
        ),
        "SessionReportService": SessionReportService(
            sessions, session_notes, attendance, classes, highlights
        ),
        "StudentDashboardService": StudentDashboardService(factory),
        "StudentFilterService": StudentFilterService(factory),
        "StudentAnalyticsService": StudentAnalyticsService(factory),
        "StudentOverviewService": StudentOverviewService(factory, outstanding),
        "ClassTimelineService": class_timeline,
        "ClassService": classes,
        "EnrollmentService": EnrollmentService(factory, event_bus=bus),
        "EnrollmentTransferService": EnrollmentTransferService.from_class_service(classes),
        "AttendanceService": attendance,
        "MonthlyAttendanceExceptionService": MonthlyAttendanceExceptionService(factory),
        "OutstandingService": outstanding,
        "IncomeService": incomes,
        "ExpenseService": expenses,
        "FinanceDashboardService": FinanceDashboardService(
            incomes, expenses, outstanding, wallet_service=WalletService(factory)
        ),
        "WalletTransferService": WalletTransferService(
            factory, event_bus=bus, wallet_service=WalletService(factory)
        ),
        "FinancialSettlementService": FinancialSettlementService(factory),
        "FinanceDiagnosticsService": FinanceDiagnosticsService(factory),
        "TuitionDetailService": TuitionDetailService.from_outstanding_service(outstanding),
        "TuitionPeriodMovementService": TuitionPeriodMovementService(outstanding),
        "FinancePeriodService": FinancePeriodService(factory),
        "TuitionAdjustmentService": TuitionAdjustmentService(factory, event_bus=bus),
        "HomeDashboardService": HomeDashboardService(factory, event_bus=bus),
        "FinanceAttachmentService": FinanceAttachmentService(
            factory, ATTACHMENTS_ROOT, event_bus=bus
        ),
        **staff_cases.desktop_staff_services(factory, bus, ATTACHMENTS_ROOT),
        **admin_cases.desktop_admin_services(factory),
    }


class _Env:
    def __init__(self, client: TestClient, factory, ids: SimpleNamespace) -> None:
        self.client = client
        self.factory = factory
        self.ids = ids
        self.desktop = _desktop_services(factory)
        self._tokens: dict[str, str] = {}

    def token(self, username: str) -> str:
        if username not in self._tokens:
            # The per-IP login limit is not under test here.
            self.client.app.state.login_rate_limiter._by_ip.clear()
            response = self.client.post("/api/v1/auth/login", json={
                "username": username, "password": PASSWORD, "client_version": "1.2.0",
            })
            assert response.status_code == 200, response.text
            self._tokens[username] = response.json()["access_token"]
        return self._tokens[username]

    def rpc(self, username: str, name: str, /, *args, **kwargs):
        """Call the method; an edit states the rows as they are stored now."""
        service, method = name.split(".")
        return self.client.post(
            "/api/v1/rpc",
            headers={"Authorization": f"Bearer {self.token(username)}"},
            json={"service": service, "method": method,
                  "args": encode(args), "kwargs": encode(kwargs),
                  **current_versions(self.factory, name, args)},
        )

    def result(self, username: str, name: str, /, *args, **kwargs):
        response = self.rpc(username, name, *args, **kwargs)
        assert response.status_code == 200, response.text
        return decode(response.json()["result"])

    def direct(self, username: str, name: str, /, *args, **kwargs):
        service, method = name.split(".")
        permissions = PermissionService(self.factory)
        user = permissions.get_user(permissions.get_user_by_username(username).id)
        with CurrentUserContext(user):
            return getattr(self.desktop[service], method)(*args, **kwargs)


@pytest.fixture(scope="module")
def env():
    configured_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not configured_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for RPC read tests.")
    schema = "cm_rpc_reads_" + uuid.uuid4().hex[:12]
    admin_engine = create_engine(configured_url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    scoped_url = make_url(configured_url).update_query_dict(
        {"options": f"-csearch_path={schema}"}
    ).render_as_string(hide_password=False)
    engine = create_engine(scoped_url)
    try:
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine, expire_on_commit=False)
        ids = _seed(factory)
        app = create_app(Settings(
            _env_file=None, database_url=scoped_url,
            jwt_secret="test-only-secret-with-at-least-32-characters",
            min_client_version="1.2.0",
        ))
        with TestClient(app) as client:
            yield _Env(client, factory, ids)
    finally:
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


# --- Parity -----------------------------------------------------------------


def _without_reading_time(encoded):
    """Blank the time a diagnostics report was made, which differs between two calls."""
    if isinstance(encoded, dict):
        return {
            key: "<clock>" if key == "detected_at" else _without_reading_time(value)
            for key, value in encoded.items()
        }
    return [_without_reading_time(item) for item in encoded] if isinstance(encoded, list) else encoded


def test_every_read_method_has_a_parity_case() -> None:
    assert set(PARITY_CASES) == READ_METHODS


# What the contract of the main student must look like for a read to answer anything.
CONTRACT_OF = {
    "AttendanceService.get_students_outside_session": {"enrolled_from_session": 2},
    "AttendanceService.get_session_sheet": {"enrolled_from_session": 2},
    "ClassService.get_contract_alerts": {"enrolled_until_session": 6},
}


def _change_contract(env, values: dict) -> dict:
    """Returns the values that were there before."""
    with env.factory.begin() as db:
        contract = db.get(Enrollment, env.ids.enrollment)
        before = {column: getattr(contract, column) for column in values}
        for column, value in values.items():
            setattr(contract, column, value)
    return before


@pytest.fixture
def another_contract(env, name):
    """Only while the one read that needs it runs: the other tests share the data."""
    before = _change_contract(env, CONTRACT_OF.get(name, {}))
    yield
    _change_contract(env, before)


# Whoever holds the capability can be in no custom role; test_rpc_admin.py reads them.
@pytest.mark.parametrize("name", sorted(READ_METHODS - set(admin_cases.EXPECTED_ADMIN_ONLY)))
def test_read_over_http_equals_direct_service_call(env, another_contract, name: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    env.token("all_reads")  # signing in changes the account, so do it before both calls
    expected = env.direct("all_reads", name, *args, **kwargs)
    assert expected not in (None, [], {}, ([], 0), 0), "fixture gives this method no data"

    response = env.rpc("all_reads", name, *args, **kwargs)

    assert response.status_code == 200, response.text
    payload = response.json()["result"]
    assert _without_reading_time(payload) == _without_reading_time(encode(expected))
    # The client rebuilds the same value, with the same loaded relationships.
    decoded = decode(payload)
    # isinstance, because a relationship list is SQLAlchemy's list subclass.
    assert isinstance(expected, type(decoded))
    assert encode(decoded) == payload


# --- Policy -----------------------------------------------------------------


def test_allowlist_matches_the_approved_capability_table() -> None:
    declared = {
        f"{service}.{method}": policy
        for service, policies in RPC_METHODS.items()
        for method, policy in policies.items()
        if not policy.writes
    }
    expected = {
        name: Requires(capability)
        for capability, names in EXPECTED_CAPABILITY.items()
        for name in names
    } | {
        name: Requires(first, also=tuple(others))
        for name, (first, *others) in EXPECTED_SEVERAL.items()
    } | {
        name: Requires(capability)
        for name, capability in admin_cases.EXPECTED_ADMIN_ONLY.items()
    }
    enforced = {name for name, policy in declared.items() if isinstance(policy, ServiceEnforced)}
    assert enforced == SERVICE_ENFORCED
    assert {k: v for k, v in declared.items() if k not in enforced} == expected


@pytest.mark.parametrize(
    ("capability", "name"),
    sorted(
        ((capability, name) for capability, names in EXPECTED_CAPABILITY.items() for name in names),
        key=lambda item: item[1],
    ),
)
def test_read_needs_exactly_its_capability(env, capability: Capability, name: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    # Holding every other capability is not enough.
    denied = env.rpc(f"without_{capability.name.lower()}", name, *args, **kwargs)
    assert denied.status_code == 403
    assert isinstance(decode_exception(denied.json()["error"]), PermissionDeniedError)
    # Holding only this one is.
    allowed = env.rpc(f"only_{capability.name.lower()}", name, *args, **kwargs)
    assert allowed.status_code == 200, allowed.text


@pytest.mark.parametrize("name", sorted(EXPECTED_SEVERAL))
def test_read_needs_all_of_its_capabilities(env, name: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    needed = [capability.name.lower() for capability in EXPECTED_SEVERAL[name]]
    for username in [
        *(f"without_{item}" for item in needed), *(f"only_{item}" for item in needed)
    ]:
        assert env.rpc(username, name, *args, **kwargs).status_code == 403
        manifest = env.client.get(
            "/api/v1/rpc/manifest", headers={"Authorization": f"Bearer {env.token(username)}"}
        ).json()
        assert name not in manifest["methods"]
    assert env.rpc(f"only_{name.split('.')[1]}", name, *args, **kwargs).status_code == 200


@pytest.mark.parametrize("name", [
    "FinancePeriodService.get_period_bounds",
    "MonthlyAttendanceExceptionService.to_csv",
    "StudentService.get_student_including_deleted",
    "StudentDocumentService.upload_document",
    "IncomeService.export_incomes_zip",
    "ExpenseService.export_expenses_zip",
    "SessionService.delete_session",
    "StudentService.set_profile_image",
    "ExpenseService.export_expenses_csv",
    "WalletTransferService.export_transfers_csv",
    "IncomeService.reconcile_tuition_enrollment",
])
def test_local_export_file_and_unopened_write_methods_stay_outside_the_allowlist(env, name: str) -> None:
    response = env.rpc("all_reads", name)
    assert response.status_code == 403
    assert response.json()["error"] == {"type": "RPC_NOT_ALLOWED"}


def test_seeing_a_settlement_is_not_enough_to_save_its_draft(env) -> None:
    """The policy lets it through; the service asks for the create or update capability."""
    response = env.rpc("only_get_preview", "FinancialSettlementService.save_draft",
                       target_date=env.ids.lesson_day)
    assert response.status_code == 403, response.text
    assert isinstance(decode_exception(response.json()["error"]), PermissionDeniedError)


# --- Financial figures by capability ------------------------------------------


def test_student_overview_withholds_debt_without_finance_view(env) -> None:
    args, kwargs = PARITY_CASES["StudentOverviewService.list_rows"](env.ids)
    full = env.result("all_reads", "StudentOverviewService.list_rows", *args, **kwargs)
    limited = env.result("without_finance_view", "StudentOverviewService.list_rows", *args, **kwargs)

    assert any(row["debt"] > 0 for row in full)
    assert limited == [{**row, "debt": None} for row in full]


def test_the_student_list_withholds_amounts_without_finance_view(env) -> None:
    name = "StudentOverviewService.list_student_page"
    full = env.result("all_reads", name, per_page=500)
    limited = env.result("without_finance_view", name, per_page=500)

    assert any(row["debt"] > 0 for row in full["rows"])
    assert [row["classes"] for row in limited["rows"]] == [row["classes"] for row in full["rows"]]
    assert {(row["debt"], row["prepaid"]) for row in limited["rows"]} == {(None, None)}
    # A filter or an order by amount would tell who owes.
    for request in ({"tuition": "OWED"}, {"tuition": "PREPAID"}, {"sort_by": "tuition"}):
        assert env.rpc("without_finance_view", name, **request).status_code == 403, request
        assert env.rpc("all_reads", name, **request).status_code == 200, request


def test_home_summaries_are_scoped_to_each_caller(env) -> None:
    name = "HomeDashboardService.get_workspace_summaries"

    def cards(username: str) -> dict[str, str]:
        return {card.workspace_id: card.summary_text for card in env.result(username, name)}

    # The most privileged user asks first, so a shared cache would leak below.
    everything = cards("all_reads")
    assert "Tuition paid" in everything["finance"]
    assert {"student", "teacher", "class", "finance", "employee", "admin"} == set(everything)
    assert set(cards("no_reads")) == {"student"}
    assert set(cards("only_class_view")) == {"student", "class"}
    assert cards("only_finance_view") == {
        key: everything[key] for key in ("student", "finance")
    }
    assert "finance" not in cards("without_finance_view")
    assert cards("all_reads") == everything


def test_home_summaries_are_recomputed_after_data_changes(env) -> None:
    name = "HomeDashboardService.get_workspace_summaries"
    before = env.result("only_class_view", name)[1].summary_text
    with env.factory.begin() as db:
        extra = Class(name="CLS-TEMP", status="ACTIVE")
        db.add(extra)
    try:
        after = env.result("only_class_view", name)[1].summary_text
    finally:
        with env.factory.begin() as db:
            db.delete(db.get(Class, extra.id))
    assert (before, after) == ("3 classes", "4 classes")


# --- No silent truncation -----------------------------------------------------


def _all_pages(env, name: str, per_page: int, **filters):
    rows, page = [], 1
    while True:
        items, total = env.result("all_reads", name, page=page, per_page=per_page, **filters)
        rows.extend(items)
        if not items or len(rows) >= total:
            return rows, total
        page += 1


def _check_student_page(env) -> None:
    name = "StudentService.search_students_page"
    items, total = env.result("all_reads", name, search_text="HS-BULK")
    assert (len(items), total) == (20, BULK_STUDENTS)
    rows, _ = _all_pages(env, name, 20, search_text="HS-BULK")
    assert len({row.id for row in rows}) == BULK_STUDENTS


def _check_student_list(env) -> None:
    name = "StudentOverviewService.list_student_page"
    answer = env.result("all_reads", name, search_text="HS-BULK")
    assert (len(answer["rows"]), answer["total"]) == (20, BULK_STUDENTS)
    seen = []
    while len(seen) < BULK_STUDENTS:
        page = len(seen) // 20 + 1
        seen += env.result("all_reads", name, search_text="HS-BULK", page=page)["rows"]
    assert [row["student_id"] for row in seen] == answer["matching_ids"]


def _check_incomes(env) -> None:
    name = "IncomeService.list_incomes"
    items, total = env.result("all_reads", name, student_id=env.ids.bulk_payer)
    assert (len(items), total) == (20, BULK_STUDENTS)
    rows, _ = _all_pages(env, name, 20, student_id=env.ids.bulk_payer)
    assert len({row.id for row in rows}) == BULK_STUDENTS


def _check_unlimited_timeline(name: str, owner: str):
    def check(env) -> None:
        owner_id = getattr(env.ids, owner)
        assert len(env.result("all_reads", name, owner_id)) == BULK_STUDENTS
        assert len(env.result("all_reads", name, owner_id, limit=7)) == 7
    return check


def _check_batch_timeline(env) -> None:
    name = "ClassTimelineService.get_timelines_for_classes"
    class_ids = [env.ids.class_, env.ids.target_class]
    everything = env.result("all_reads", name, class_ids)
    assert len(everything[env.ids.class_]) == BULK_STUDENTS
    limited = env.result("all_reads", name, class_ids, limit=7)
    assert len(limited[env.ids.class_]) == 7


def _check_outstanding(env) -> None:
    name = "OutstandingService.get_outstanding_page"
    everything, total, stats = env.result("all_reads", name, view="COURSE_BALANCES", limit=None)
    assert len(everything) == total > 2
    page, page_total, page_stats = env.result("all_reads", name, view="COURSE_BALANCES", limit=2)
    # A page carries the count and the totals of every row.
    assert (len(page), page_total, page_stats) == (2, total, stats)


def _check_expenses(env) -> None:
    name = "ExpenseService.list_expenses"
    with env.factory.begin() as db:
        extra = [
            Expense(category="Bulk", description=f"Row {number}", amount=Decimal("10"),
                    payment_method="CASH", status="Completed", payment_date=env.ids.lesson_day)
            for number in range(BULK_STUDENTS)
        ]
        db.add_all(extra)
    try:
        items, total = env.result("all_reads", name, category="Bulk")
        assert (len(items), total) == (20, BULK_STUDENTS)
        rows, _ = _all_pages(env, name, 20, category="Bulk")
        assert len({row.id for row in rows}) == BULK_STUDENTS
    finally:
        with env.factory.begin() as db:
            for row in extra:
                db.delete(db.get(Expense, row.id))


def _check_wallet_transfers(env) -> None:
    name = "WalletTransferService.list_transfers"
    with env.factory.begin() as db:
        period = db.scalars(select(FinancePeriod.id)).one()
        extra = [
            WalletTransfer(transfer_date=TODAY, finance_period_id=period, from_wallet="BANK",
                           to_wallet="CASH", amount=Decimal("10"))
            for _ in range(BULK_STUDENTS)
        ]
        db.add_all(extra)
    try:
        items, total = env.result("all_reads", name, date_from=TODAY)
        assert (len(items), total) == (20, BULK_STUDENTS)
        rows, _ = _all_pages(env, name, 20, date_from=TODAY)
        assert len({row.id for row in rows}) == BULK_STUDENTS
        # The totals and the file are complete, whatever a page holds.
        assert env.result("all_reads", "WalletTransferService.sum_by_direction", TODAY, TODAY)[
            "CASH"] == 10 * BULK_STUDENTS
        assert env.result("all_reads", "WalletTransferService.export_transfers_csv_text",
                          date_from=TODAY)[1] == BULK_STUDENTS
    finally:
        with env.factory.begin() as db:
            for row in extra:
                db.delete(db.get(WalletTransfer, row.id))


def _check_tuition_choices(env) -> None:
    name = "IncomeService.search_tuition_enrollment_choices"
    everything = env.result("all_reads", name, mode="ALL", limit=500)
    assert len(everything) > 2
    assert len(env.result("all_reads", name, mode="ALL", limit=2)) == 2


def _check_findings(env) -> None:
    page = env.result(
        "all_reads", "FinanceDiagnosticsService.get_findings", as_of_date=TODAY, page=2, per_page=1
    )
    assert page.state == "OK" and page.total_count == 1 and page.findings == ()


def _check_top_n(name: str, default: int):
    """Dashboard widgets show a documented top N; a larger limit must be honoured."""
    def check(env) -> None:
        assert len(env.result("all_reads", name)) == default
        assert len(env.result("all_reads", name, limit=500)) >= BULK_STUDENTS
    return check


def _check_audit_log(env) -> None:
    name = "AuditService.search_logs_page"
    items, total = env.result("all_reads", name, search_text="bulk", per_page=20)
    assert (len(items), total) == (20, BULK_STUDENTS)
    rows, _ = _all_pages(env, name, 20, search_text="bulk")
    assert [row.action for row in rows] == [
        f"BULK_{number:02d}" for number in reversed(range(BULK_STUDENTS))
    ]


LIMIT_CHECKS = {
    "AuditService.search_logs_page": _check_audit_log,
    "StudentService.search_students_page": _check_student_page,
    "StudentOverviewService.list_student_page": _check_student_list,
    "IncomeService.list_incomes": _check_incomes,
    "IncomeService.search_tuition_enrollment_choices": _check_tuition_choices,
    "ExpenseService.list_expenses": _check_expenses,
    "WalletTransferService.list_transfers": _check_wallet_transfers,
    "OutstandingService.get_outstanding_page": _check_outstanding,
    "FinanceDiagnosticsService.get_findings": _check_findings,
    "TimelineService.get_student_timeline": _check_unlimited_timeline(
        "TimelineService.get_student_timeline", "student"
    ),
    "ClassTimelineService.get_class_timeline": _check_unlimited_timeline(
        "ClassTimelineService.get_class_timeline", "class_"
    ),
    "ClassTimelineService.get_timelines_for_classes": _check_batch_timeline,
    "StudentDashboardService.get_recent_activities": _check_top_n(
        "StudentDashboardService.get_recent_activities", 10
    ),
    "StudentDashboardService.list_recent_class_activities": _check_top_n(
        "StudentDashboardService.list_recent_class_activities", 10
    ),
    "StudentDashboardService.get_students_requiring_attention": _check_top_n(
        "StudentDashboardService.get_students_requiring_attention", 10
    ),
    "StudentAnalyticsService.get_recent_students": _check_top_n(
        "StudentAnalyticsService.get_recent_students", 5
    ),
    "TeacherTimelineService.get_teacher_timeline": _check_unlimited_timeline(
        "TeacherTimelineService.get_teacher_timeline", "teacher"
    ),
    "TeacherTimelineService.get_recent_events": _check_top_n(
        "TeacherTimelineService.get_recent_events", 10
    ),
}


def test_every_limited_method_has_an_over_threshold_check(env) -> None:
    limited = set()
    for name in READ_METHODS:
        service, method = name.split(".")
        parameters = inspect.signature(getattr(env.desktop[service], method)).parameters
        if {"limit", "per_page"} & set(parameters):
            limited.add(name)
    assert limited == set(LIMIT_CHECKS)


@pytest.mark.parametrize("name", sorted(LIMIT_CHECKS))
def test_limited_list_is_not_silently_truncated(env, name: str) -> None:
    LIMIT_CHECKS[name](env)


def test_unpaged_student_lists_return_every_row(env) -> None:
    for name in ("StudentService.list_students", "ClassService.list_active_students"):
        rows = env.result("all_reads", name)
        assert len([row for row in rows if row.student_code.startswith("HS-BULK")]) == BULK_STUDENTS


# --- Domain errors --------------------------------------------------------------


@pytest.mark.parametrize(("name", "status", "error"), [
    ("ClassService.get_class", 404, ClassNotFoundError),
    ("SessionService.get_session", 404, SessionNotFoundError),
    ("EnrollmentService.list_freezes", 404, EnrollmentNotFoundError),
    ("TuitionAdjustmentService.preview", 422, TuitionAdjustmentValidationError),
    ("IncomeService.get_income", 404, IncomeNotFoundError),
    ("ExpenseService.get_expense", 404, ExpenseNotFoundError),
    ("TuitionDetailService.get_detail", 404, TuitionDetailNotFoundError),
])
def test_missing_record_keeps_its_exception_class(env, name, status, error) -> None:
    response = env.rpc("all_reads", name, MISSING_ID)
    assert response.status_code == status
    assert type(decode_exception(response.json()["error"])) is error


def test_finance_input_errors_reach_the_client_as_their_own_class(env) -> None:
    for name, kwargs, error in (
        ("IncomeService.list_incomes", {"page": 0}, IncomeValidationError),
        ("OutstandingService.get_outstanding_page", {"view": "EVERYTHING"}, ValueError),
        ("FinancePeriodService.is_period_closed", {"on_date": date(1999, 1, 1)}, ValueError),
        ("FinancialSettlementService.get_preview", {"target_date": date(1999, 1, 1)}, ValueError),
    ):
        response = env.rpc("all_reads", name, **kwargs)
        assert response.status_code == 422, name
        assert type(decode_exception(response.json()["error"])) is error


def test_transfer_preview_error_keeps_its_exception_class(env) -> None:
    response = env.rpc("all_reads", "EnrollmentTransferService.preview", MISSING_ID, MISSING_ID)
    assert response.status_code == 422
    assert type(decode_exception(response.json()["error"])) is EnrollmentTransferValidationError
