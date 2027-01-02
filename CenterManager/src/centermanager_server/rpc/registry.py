"""RPC registry and declarative authorization policies."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Mapping

from centermanager.core.capabilities import Capability
from centermanager.core.data_areas import DataArea


@dataclass(frozen=True)
class Requires:
    """Capability checked by the RPC endpoint before service invocation."""

    capability: Capability
    writes: bool = False
    # (parameter, capability) pairs also required when the caller passes the parameter.
    when_given: tuple[tuple[str, Capability], ...] = ()
    # Capabilities required in addition to ``capability``.
    also: tuple[Capability, ...] = ()
    # (parameter, values) pairs: any other supplied value is an invalid argument.
    allowed_values: tuple[tuple[str, tuple[object, ...]], ...] = ()

    @property
    def capabilities(self) -> tuple[Capability, ...]:
        return (self.capability, *self.also)


@dataclass(frozen=True)
class ServiceEnforced:
    """The canonical service enforces authorization internally."""

    note: str
    writes: bool = False


def _reads(capability: Capability, *methods: str) -> dict[str, Requires]:
    """Declare read methods that share one capability."""
    return {method: Requires(capability) for method in methods}


def _enforced(note: str, *methods: str, writes: bool = False) -> dict[str, ServiceEnforced]:
    """Declare methods whose service checks the caller, all by the same rule."""
    return {method: ServiceEnforced(note, writes=writes) for method in methods}


def _writes(capability: Capability, *methods: str) -> dict[str, Requires]:
    """Declare write methods that share one capability.

    Most of these services do not check permissions themselves, so this policy
    is the only authorization a remote write gets.
    """
    return {method: Requires(capability, writes=True) for method in methods}


def _finance_writes(capability: Capability, *methods: str) -> dict[str, Requires]:
    """Declare writes of the Finance workspace, which opens only with finance.view.

    Their answers hold stored amounts, so a custom role needs it as well (D-016).
    """
    return {
        method: Requires(capability, writes=True, also=(Capability.FINANCE_VIEW,))
        for method in methods
    }


def _administration(
    capability: Capability, *methods: str, writes: bool = False
) -> dict[str, Requires]:
    """Declare methods on accounts and roles.

    The desktop opens Administration only with user.manage, and PermissionService
    checks nothing itself, so each method needs both (Issue #67).
    """
    return {
        method: Requires(capability, writes=writes, also=(Capability.USER_MANAGE,))
        for method in methods
    }


def _changes(service: str, areas: set[DataArea], *methods: str) -> dict[str, frozenset[DataArea]]:
    """Declare writes of one service that change the same areas."""
    return {f"{service}.{method}": frozenset(areas) for method in methods}


# ClassService stores any status text; archiving has its own method and permission.
_CLASS_STATUS = (("status", ("ACTIVE", "INACTIVE")),)

# Deliberately absent (TECH-106a): methods taking file paths, which stay on the
# client (TECH-110c): it writes the files from what the methods here return; pure helpers the client runs locally (FinancePeriodService.
# get_period_bounds, MonthlyAttendanceExceptionService.to_csv); and
# StudentService.get_student_including_deleted, which no screen calls.
# Deliberately absent (TECH-106b): SessionService.delete_session (BUG-007),
# StudentService.set_profile_image and every other upload or download of a file,
# which have an endpoint of their own (files/registry.py), and two compatibility
# aliases no screen calls: ClassService.remove_student and
# AttendanceService.create_or_update_attendance.
# Deliberately absent (TECH-107a): deleting the documents of employees, which no
# screen does; creating or linking an employee without its account; methods no screen
# calls (approve, lock_month, set_submission_deadline, ...); and checks and week
# arithmetic the client runs locally (can_*, minutes, week_start, next_week).
# Deliberately absent: the ZIP exports that contain vouchers and read_voucher_export,
# which have an endpoint of their own (files/exports.py),
# and ExpenseService.export_expenses_csv, which takes a file path. The CSV
# exports here return the content; the client writes the file (TECH-108c).
# Deliberately absent (TECH-108b): IncomeService.reconcile_tuition_enrollment,
# which no screen calls.
# Deliberately absent (TECH-107b): Git, backup, system operations, diagnostics and
# data reset, which act on one computer or on the whole database; and
# PermissionService.create_user, which takes a ready password hash.
RPC_METHODS: Mapping[str, Mapping[str, Requires | ServiceEnforced]] = MappingProxyType({
    "PermissionService": MappingProxyType({
        **_administration(Capability.USER_VIEW, "get_all_users", "get_user"),
        **_administration(
            Capability.ROLE_VIEW, "get_all_roles", "get_role", "get_permissions_by_category"
        ),
        **_administration(
            Capability.USER_CREATE, "create_user_with_temp_password", writes=True
        ),
        **_administration(
            Capability.USER_UPDATE,
            "set_user_active",
            "unlock_user",
            "update_user",
            "update_user_role",
            writes=True,
        ),
        **_administration(Capability.USER_RESET_PASSWORD, "reset_user_password", writes=True),
        **_administration(Capability.USER_DELETE, "delete_user", writes=True),
        **_administration(
            Capability.ROLE_MANAGE, "create_role", "update_role", "delete_role", writes=True
        ),
    }),
    "AuditService": MappingProxyType(_reads(Capability.AUDIT_VIEW, "search_logs_page")),
    "CenterSettingsService": MappingProxyType({
        **_reads(Capability.SETTING_UPDATE, "load"),
        **_writes(Capability.SETTING_UPDATE, "save"),
    }),
    # Administrators only: no other role can be given this capability.
    "BackupStatusService": MappingProxyType(_reads(Capability.BACKUP_VIEW, "get_status")),
    "StudentService": MappingProxyType({
        **_reads(
            Capability.STUDENT_VIEW,
            "get_student",
            "get_student_by_code",
            "list_students",
            "list_active_non_archived_students",
            "search_students",
            "search_students_page",
            "get_student_with_relations",
        ),
        # It answers amounts only to users with finance.view (D-016).
        **_reads(Capability.STUDENT_ARCHIVE, "preview_archive_student"),
        **_writes(Capability.STUDENT_CREATE, "create_student"),
        # Changing the status through an edit would archive or reactivate (D-015).
        "update_student": Requires(
            Capability.STUDENT_UPDATE,
            writes=True,
            when_given=(("status", Capability.STUDENT_ARCHIVE),),
        ),
        **_writes(
            Capability.STUDENT_ARCHIVE,
            "archive_student",
            "activate_student",
            "restore_student",
        ),
        **_writes(Capability.STUDENT_DELETE, "delete_student"),
        **_writes(Capability.STUDENT_UPDATE, "remove_profile_image"),
    }),
    "ParentService": MappingProxyType({
        **_reads(
            Capability.STUDENT_VIEW,
            "get_parents_for_student",
        ),
        **_writes(
            Capability.STUDENT_UPDATE,
            "create_parent",
            "update_parent",
            "delete_parent",
        ),
    }),
    "StudentSummaryService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_summary",
    )),
    "AssessmentService": MappingProxyType({
        **_reads(
            Capability.STUDENT_VIEW,
            "get_assessment",
            "get_assessments_for_student",
            "get_latest_assessment",
            "get_all_assessments_with_student",
            "get_assessments_for_student_with_student",
        ),
        **_writes(
            Capability.STUDENT_UPDATE,
            "create_assessment",
            "update_assessment",
            "delete_assessment",
        ),
    }),
    "StudentNoteService": MappingProxyType({
        **_reads(
            Capability.STUDENT_VIEW,
            "get_notes_for_student",
            "get_note_by_id",
        ),
        **_writes(Capability.STUDENT_UPDATE, "create_note", "update_note", "delete_note"),
    }),
    "TimelineService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_student_timeline",
    )),
    "StudentDashboardService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_stats",
        "get_recent_activities",
        "list_recent_class_activities",
        "get_students_requiring_attention",
        "get_upcoming_events",
        "get_quick_insights",
        "get_today_summary",
    )),
    "StudentFilterService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "filter_students",
    )),
    "StudentAnalyticsService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_dashboard_analytics",
        "get_recent_students",
    )),
    "StudentDocumentService": MappingProxyType({
        **_reads(Capability.STUDENT_VIEW, "get_documents_for_student"),
        # Adding needs student.update, deleting is for good and needs more (D-019).
        **_writes(Capability.STUDENT_DELETE, "delete_document"),
    }),
    # Callers without finance.view get None instead of money amounts (D-016) from
    # StudentOverviewService, TimelineService, ClassService and
    # EnrollmentTransferService; see rpc/adapters.py.
    "StudentOverviewService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "list_rows",
        "list_student_page",
    )),
    "StudentExportService": MappingProxyType(_reads(Capability.STUDENT_EXPORT, "list_rows")),
    "StudentImportService": MappingProxyType({
        **_reads(Capability.STUDENT_IMPORT, "preview_rows"),
        **_writes(Capability.STUDENT_IMPORT, "import_rows"),
    }),
    # Without finance.view the data has no tuition (D-016); see rpc/adapters.py.
    "StudentReportService": MappingProxyType({
        "get_student_report_data": Requires(Capability.STUDENT_VIEW, also=(Capability.REPORT_VIEW,)),
    }),
    "SessionReportService": MappingProxyType({
        "get_session_report_data": Requires(
            Capability.LESSON_VIEW, also=(Capability.REPORT_VIEW, Capability.ATTENDANCE_VIEW)
        ),
    }),
    "ClassService": MappingProxyType({
        **_reads(
            Capability.CLASS_VIEW,
            "get_class",
            "get_class_with_details",
            "get_archived_class_with_details",
            "get_historical_enrolled_students",
            "get_enrolled_students",
            "get_assigned_teachers",
            "list_classes",
            "list_archived_classes",
            "get_active_class_overview",
            "search_classes",
            "list_active_teachers",
            "list_active_students",
            "get_active_enrollment",
            "get_student_enrollments",
            "get_latest_restorable_enrollment",
            "find_legacy_enrollment_duplicates",
            "preview_enrollment_pricing",
            "get_contract_alerts",
        ),
        # Renewing completes one contract and enrolls into the next (BUG-042).
        **_reads(Capability.STUDENT_UPDATE, "preview_renewals"),
        "create_class": Requires(
            Capability.CLASS_CREATE, writes=True, allowed_values=_CLASS_STATUS
        ),
        "update_class": Requires(
            Capability.CLASS_UPDATE, writes=True, allowed_values=_CLASS_STATUS
        ),
        # Archiving settles tuition, so its figures and its result are finance data.
        "preview_archive_class": Requires(
            Capability.CLASS_DELETE, also=(Capability.FINANCE_VIEW,)
        ),
        "archive_class": Requires(
            Capability.CLASS_DELETE, writes=True, also=(Capability.FINANCE_VIEW,)
        ),
        **_writes(Capability.CLASS_DELETE, "restore_class"),
        **_writes(
            Capability.CLASS_TEACHER_ASSIGNMENT_MANAGE,
            "assign_teacher",
            "remove_teacher",
        ),
        # Duplicate handling also needs tuition.enrollment.override (service check).
        **_writes(
            Capability.STUDENT_UPDATE,
            "enroll_student",
            "renew_student",
            "withdraw_student",
            "reconcile_legacy_enrollment_duplicate",
            "mark_legacy_enrollment_legitimate",
        ),
        # They change what the student owes, so student.update is not enough (D-024).
        **_reads(Capability.ENROLLMENT_MANAGE, "preview_restore_student"),
        **_writes(Capability.ENROLLMENT_MANAGE, "restore_student"),
    }),
    "ClassTimelineService": MappingProxyType(_reads(
        Capability.CLASS_VIEW,
        "get_class_timeline",
        "get_timelines_for_classes",
    )),
    # Methods opened from the student screens require student.view.
    "EnrollmentService": MappingProxyType({
        **_reads(
            Capability.STUDENT_VIEW,
            "get_student_history",
            "preview_enrollment_pricing",
        ),
        **_reads(
            Capability.CLASS_VIEW,
            "get_active_students",
            "get_latest_restorable",
            "list_freezes",
        ),
        **_writes(
            Capability.STUDENT_UPDATE,
            "enroll",
            "withdraw",
            "complete",
        ),
        **_writes(Capability.ENROLLMENT_MANAGE, "freeze", "resume", "restore"),
    }),
    "EnrollmentTransferService": MappingProxyType({
        **_reads(
            Capability.STUDENT_VIEW,
            "preview",
        ),
        **_writes(Capability.ENROLLMENT_MANAGE, "transfer"),
    }),
    "SessionService": MappingProxyType({
        **_reads(
            Capability.LESSON_VIEW,
            "get_session",
            "get_sessions_for_class",
            "get_sessions_for_classes",
        ),
        **_writes(Capability.LESSON_CREATE, "create_session"),
        **_writes(
            Capability.LESSON_UPDATE,
            "complete_scheduled_session",
            "update_session",
        ),
        **_writes(Capability.LESSON_CANCEL, "cancel_session"),
    }),
    "SessionNoteService": MappingProxyType({
        **_reads(
            Capability.LESSON_VIEW,
            "get_note",
            "get_notes_for_sessions",
        ),
        **_writes(Capability.LESSON_UPDATE, "create_note", "update_note", "delete_note"),
    }),
    "StudentHighlightService": MappingProxyType({
        **_reads(
            Capability.LESSON_VIEW,
            "get_highlights_for_session",
            "get_highlights_for_sessions",
            "get_highlights_for_student",
        ),
        **_writes(
            Capability.LESSON_UPDATE,
            "create_highlight",
            "update_highlight",
            "delete_highlight",
        ),
    }),
    "AttendanceService": MappingProxyType({
        **_reads(
            Capability.ATTENDANCE_VIEW,
            "get_roster_for_session",
            "get_students_outside_session",
            "get_session_sheet",
            "can_edit_session_attendance",
            "get_attendance_for_session",
            "get_attendance_for_student",
            "get_summary_for_session",
            "get_session_attendance_overview",
            "get_attendance_rate_for_student",
            "get_missing_attendance_counts",
        ),
        **_writes(
            Capability.ATTENDANCE_CREATE,
            "save_session_attendance",
            "batch_update_attendance",
        ),
    }),
    "MonthlyAttendanceExceptionService": MappingProxyType(_reads(
        Capability.ATTENDANCE_VIEW,
        "list_rows",
        "list_sessions",
        "list_student_sessions",
    )),
    "OutstandingService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "get_student_summary",
        "get_outstanding_page",
        "list_outstanding_classes",
        "export_outstanding_csv",
    )),
    "IncomeService": MappingProxyType({
        **_reads(
            Capability.FINANCE_VIEW,
            "get_income",
            "list_incomes",
            "sum_incomes",
            "search_tuition_enrollment_choices",
            "list_tuition_enrollments",
            "list_student_choices",
            "list_class_choices",
            "export_incomes_csv",
        ),
        **_finance_writes(
            Capability.FINANCE_INCOME_CREATE,
            "create_income",
            "create_tuition_credit_only",
            "create_tuition_payment_with_credit",
        ),
        **_finance_writes(Capability.FINANCE_INCOME_UPDATE, "update_income"),
        **_finance_writes(Capability.FINANCE_INCOME_DELETE, "void_income", "delete_income"),
    }),
    "ExpenseService": MappingProxyType({
        **_reads(
            Capability.FINANCE_VIEW,
            "get_expense",
            "list_expenses",
            "sum_expenses",
            "export_expenses_csv_text",
        ),
        **_finance_writes(Capability.FINANCE_EXPENSE_CREATE, "create_expense"),
        **_finance_writes(
            Capability.FINANCE_EXPENSE_UPDATE, "update_expense", "reimburse_expense"
        ),
        **_finance_writes(Capability.FINANCE_EXPENSE_DELETE, "delete_expense"),
    }),
    # Money between the wallets; EnrollmentTransferService moves students. An entry is
    # written like an expense: accountant and manager hold both rights.
    "WalletTransferService": MappingProxyType({
        **_reads(
            Capability.FINANCE_VIEW,
            "list_transfers",
            "sum_by_direction",
            # The service answers None without finance.settlement.view.
            "get_expected_balance",
            "export_transfers_csv_text",
        ),
        **_finance_writes(Capability.FINANCE_EXPENSE_CREATE, "create_transfer"),
        **_finance_writes(Capability.FINANCE_EXPENSE_DELETE, "void_transfer"),
    }),
    "FinanceDashboardService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "get_dashboard_data",
    )),
    "TuitionDetailService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "get_detail",
    )),
    "TuitionPeriodMovementService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "build",
    )),
    "FinanceDiagnosticsService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "get_findings",
        "export_findings_csv",
    )),
    "FinanceAttachmentService": MappingProxyType({
        **_reads(Capability.FINANCE_VIEW, "list_attachments", "count_for"),
        # The service also requires the create or update capability of the income or
        # expense that the voucher belongs to.
        **_writes(Capability.FINANCE_VIEW, "remove_attachment"),
    }),
    "FinancePeriodService": MappingProxyType({
        **_reads(
            Capability.FINANCE_VIEW,
            "get_active_period",
            "list_resolved_periods",
            "is_period_closed",
        ),
        # The Finance workspace opens only with finance.view, so a custom role
        # cannot reach its period setup or its balances with less.
        "list_period_configurations": Requires(
            Capability.FINANCE_PERIOD_VIEW, also=(Capability.FINANCE_VIEW,)
        ),
        **_finance_writes(Capability.FINANCE_PERIOD_MANAGE, "configure", "deactivate"),
    }),
    "FinancialSettlementService": MappingProxyType({
        "get_preview": Requires(
            Capability.FINANCE_SETTLEMENT_VIEW, also=(Capability.FINANCE_VIEW,)
        ),
        # The service requires finance.settlement.create for the first draft of
        # a period and finance.settlement.update for the following ones.
        **_finance_writes(Capability.FINANCE_SETTLEMENT_VIEW, "save_draft"),
        **_finance_writes(Capability.FINANCE_SETTLEMENT_CONFIRM, "confirm"),
        **_finance_writes(Capability.FINANCE_SETTLEMENT_REOPEN, "reopen"),
    }),
    "TuitionAdjustmentService": MappingProxyType({
        **_reads(
            Capability.FINANCE_VIEW,
            "preview",
        ),
        **_writes(Capability.FINANCE_INCOME_CREATE, "refund", "credit_adjustment"),
    }),
    "HomeDashboardService": MappingProxyType({
        "get_workspace_summaries": ServiceEnforced(
            "Each workspace card is added only when the current user holds that "
            "workspace's view capability; the student card is common to all users."
        ),
    }),
    # Teachers: these services check nothing, so the policy is the only guard.
    "TeacherService": MappingProxyType({
        **_reads(
            Capability.TEACHER_VIEW,
            "get_teacher",
            "get_teacher_with_details",
            "get_archived_teacher",
            "list_teachers",
            "list_archived_teachers",
        ),
        **_writes(Capability.TEACHER_CREATE, "create_teacher"),
        **_writes(Capability.TEACHER_UPDATE, "update_teacher"),
        **_writes(Capability.TEACHER_DELETE, "delete_teacher", "restore_teacher"),
    }),
    "TeacherTimelineService": MappingProxyType(_reads(
        Capability.TEACHER_VIEW,
        "get_teacher_timeline",
        "get_recent_events",
    )),
    "TeacherDocumentService": MappingProxyType({
        **_reads(Capability.TEACHER_VIEW, "get_documents_for_teacher"),
        **_writes(Capability.TEACHER_UPDATE, "delete_document"),
    }),
    "TeacherAssignmentService": MappingProxyType({
        **_reads(
            Capability.CLASS_TEACHER_ASSIGNMENT_MANAGE,
            "list_available_classes",
            "get_assigned_classes",
        ),
        **_writes(
            Capability.CLASS_TEACHER_ASSIGNMENT_MANAGE,
            "assign_teacher_to_class",
            "unassign_teacher_from_class",
        ),
    }),
    # Employees: "own" or "everyone's" depends on the row, so the services decide.
    "EmployeeService": MappingProxyType({
        **_enforced(
            "employee.view.all sees everyone; employee.view.self only the own profile.",
            "list_visible_employees",
            "get_employee",
        ),
        # A write: it creates the profile of an old account that has none.
        **_enforced(
            "Always the caller's own profile; refused for administrator accounts.",
            "get_current_employee",
            writes=True,
        ),
        **_enforced(
            "employee.update with employee.view.all changes anyone; employee.update.self "
            "only the own contact details.",
            "update_employee",
            writes=True,
        ),
    }),
    "EmployeeDocumentService": MappingProxyType(_enforced(
        "Whoever may open the employee's profile; see rpc/adapters.py.",
        "list_documents",
    )),
    "EmployeeWorkingTimeService": MappingProxyType({
        **_enforced(
            "working_time.view.all, or working_time.view.self for the own entries.",
            "list_entries",
            "monthly_summary",
        ),
        **_enforced(
            "working_time.manage, or working_time.create.self for the own entries.",
            "create_booking",
            "check_in",
            "check_out",
            "update_booking",
            "delete_entry",
            writes=True,
        ),
    }),
    "EmployeeScheduleService": MappingProxyType({
        **_enforced(
            "schedule.view.all or schedule.manage, or schedule.view.self for the own schedule.",
            "list_rules",
            "list_exceptions",
            "list_official_employee_week",
            "employee_week_state",
        ),
        # The service lets employees read their own week even as a draft, which
        # employee_week_state hides; only the planning screen calls these.
        **_reads(
            Capability.SCHEDULE_MANAGE,
            "list_employee_week",
            "registered_vs_scheduled",
        ),
        **_enforced(
            "schedule.manage.",
            "add_rule",
            "update_rule",
            "delete_rule",
            "add_exception",
            "delete_exception",
            "add_week_assignment",
            "delete_week_assignment",
            "seed_week_from_registration",
            "seed_week_from_template",
            "publish_week",
            "freeze_week",
            "reopen_week_for_override",
            writes=True,
        ),
    }),
    "EmployeeWorkRegistrationService": MappingProxyType({
        **_enforced(
            "work_registration.view.all, or work_registration.self for the own registration.",
            "get_period",
            "list_for_employee",
        ),
        **_enforced("work_registration.view.all.", "list_all"),
        **_enforced(
            "work_registration.self for the own registration, work_registration.view.all "
            "for another employee's.",
            "create",
            "update",
            "delete",
            "submit_week",
            writes=True,
        ),
        **_enforced(
            "work_registration.manage.",
            "accept",
            "reopen",
            "close_week",
            writes=True,
        ),
    }),
    "EmployeeAdminManagementService": MappingProxyType(_enforced(
        "Administrators only, with a reason.",
        "reopen_period",
        "delete_registration",
        "delete_employee",
        writes=True,
    )),
})


# The table of the rows that each editing method overwrites with the content of a form.
# The client must state the versions its form shows as ``based_on`` (D-017); an edit
# without it is refused. A write that is not listed adds or removes a row, or moves it
# to another state, which its service checks itself.
EDITED_TABLES: Mapping[str, str] = MappingProxyType({
    "StudentService.update_student": "students",
    "ParentService.update_parent": "parents",
    "AssessmentService.update_assessment": "assessments",
    "StudentNoteService.update_note": "notes",
    "ClassService.update_class": "classes",
    "SessionService.update_session": "sessions",
    "SessionNoteService.update_note": "session_notes",
    "StudentHighlightService.update_highlight": "student_highlights",
    # Every row the sheet shows; none for a sheet that was not saved yet.
    "AttendanceService.save_session_attendance": "attendances",
    "AttendanceService.batch_update_attendance": "attendances",
    "IncomeService.update_income": "incomes",
    "ExpenseService.update_expense": "expenses",
    # No row if the period had no draft yet.
    "FinancialSettlementService.save_draft": "financial_settlements",
    # It closes the period, but with the amounts and the note of the form.
    "FinancialSettlementService.confirm": "financial_settlements",
    "TeacherService.update_teacher": "teachers",
    "EmployeeService.update_employee": "employees",
    "EmployeeWorkingTimeService.update_booking": "employee_working_time_entries",
    "EmployeeScheduleService.update_rule": "employee_schedule_rules",
    "EmployeeWorkRegistrationService.update": "employee_work_registration_blocks",
    "PermissionService.update_user": "users",
    "PermissionService.update_user_role": "users",
    "PermissionService.update_role": "roles",
    # No row until the settings are first saved.
    "CenterSettingsService.save": "center_settings",
})


# The areas each write changes, sent to the other sessions as names only (D-018): the
# areas of the tables it stores rows in. The audit log is no area, because nearly every
# write adds to it and its page is a history that nobody edits.
CHANGED_AREAS: Mapping[str, frozenset[DataArea]] = MappingProxyType({
    **_changes(
        "StudentService", {DataArea.STUDENTS},
        "create_student", "update_student", "activate_student",
        "restore_student", "delete_student", "remove_profile_image",
    ),
    # It ends the open enrollments of the student.
    **_changes("StudentService", {DataArea.STUDENTS, DataArea.ENROLLMENTS}, "archive_student"),
    **_changes("StudentDocumentService", {DataArea.STUDENTS}, "delete_document"),
    **_changes("StudentImportService", {DataArea.STUDENTS}, "import_rows"),
    **_changes(
        "ParentService", {DataArea.STUDENTS},
        "create_parent", "update_parent", "delete_parent",
    ),
    **_changes(
        "AssessmentService", {DataArea.STUDENTS},
        "create_assessment", "update_assessment", "delete_assessment",
    ),
    **_changes(
        "StudentNoteService", {DataArea.STUDENTS},
        "create_note", "update_note", "delete_note",
    ),
    **_changes(
        "ClassService", {DataArea.CLASSES},
        "create_class", "update_class", "restore_class",
    ),
    **_changes(
        "ClassService", {DataArea.CLASSES, DataArea.ENROLLMENTS},
        "archive_class", "enroll_student", "renew_student", "withdraw_student", "restore_student",
    ),
    **_changes(
        "ClassService", {DataArea.ENROLLMENTS},
        "reconcile_legacy_enrollment_duplicate", "mark_legacy_enrollment_legitimate",
    ),
    **_changes(
        "EnrollmentService", {DataArea.ENROLLMENTS},
        "enroll", "withdraw", "complete", "freeze", "resume", "restore",
    ),
    **_changes(
        "EnrollmentTransferService", {DataArea.ENROLLMENTS},
        "transfer",
    ),
    **_changes(
        "ClassService", {DataArea.CLASSES, DataArea.TEACHERS},
        "assign_teacher", "remove_teacher",
    ),
    **_changes(
        "TeacherService", {DataArea.TEACHERS},
        "create_teacher", "update_teacher", "delete_teacher", "restore_teacher",
    ),
    **_changes("TeacherDocumentService", {DataArea.TEACHERS}, "delete_document"),
    **_changes(
        "TeacherAssignmentService", {DataArea.TEACHERS},
        "assign_teacher_to_class", "unassign_teacher_from_class",
    ),
    **_changes(
        "SessionService", {DataArea.SESSIONS, DataArea.CLASSES},
        "complete_scheduled_session",
    ),
    # A cancelled session moves the range of the enrollments that covered it.
    **_changes(
        "SessionService", {DataArea.SESSIONS, DataArea.CLASSES, DataArea.ENROLLMENTS},
        "create_session", "update_session", "cancel_session",
    ),
    **_changes(
        "SessionNoteService", {DataArea.SESSIONS},
        "create_note", "update_note", "delete_note",
    ),
    **_changes(
        "StudentHighlightService", {DataArea.SESSIONS},
        "update_highlight", "delete_highlight",
    ),
    **_changes(
        "StudentHighlightService", {DataArea.SESSIONS, DataArea.STUDENTS},
        "create_highlight",
    ),
    **_changes(
        "AttendanceService", {DataArea.SESSIONS, DataArea.STUDENTS},
        "save_session_attendance", "batch_update_attendance",
    ),
    **_changes(
        "IncomeService", {DataArea.FINANCE, DataArea.STUDENTS},
        "create_income", "create_tuition_payment_with_credit", "update_income", "void_income",
        "delete_income",
    ),
    **_changes(
        "IncomeService", {DataArea.FINANCE},
        "create_tuition_credit_only",
    ),
    **_changes(
        "TuitionAdjustmentService", {DataArea.FINANCE},
        "refund", "credit_adjustment",
    ),
    **_changes(
        "ExpenseService", {DataArea.FINANCE},
        "create_expense", "update_expense", "reimburse_expense", "delete_expense",
    ),
    **_changes(
        "WalletTransferService", {DataArea.FINANCE},
        "create_transfer", "void_transfer",
    ),
    **_changes("FinanceAttachmentService", {DataArea.FINANCE}, "remove_attachment"),
    **_changes(
        "FinancePeriodService", {DataArea.FINANCE},
        "configure", "deactivate",
    ),
    **_changes(
        "FinancialSettlementService", {DataArea.FINANCE},
        "save_draft", "confirm", "reopen",
    ),
    **_changes(
        "EmployeeService", {DataArea.EMPLOYEES},
        "get_current_employee",
    ),
    # Ending the employment deactivates the account.
    **_changes(
        "EmployeeService", {DataArea.EMPLOYEES, DataArea.ADMINISTRATION},
        "update_employee",
    ),
    **_changes(
        "EmployeeWorkingTimeService", {DataArea.EMPLOYEES},
        "create_booking", "check_in", "check_out", "update_booking", "delete_entry",
    ),
    **_changes(
        "EmployeeScheduleService", {DataArea.EMPLOYEES},
        "add_rule", "update_rule", "delete_rule", "add_exception", "delete_exception",
        "add_week_assignment", "delete_week_assignment", "seed_week_from_registration",
        "seed_week_from_template", "publish_week", "freeze_week", "reopen_week_for_override",
    ),
    **_changes(
        "EmployeeWorkRegistrationService", {DataArea.EMPLOYEES},
        "create", "update", "delete", "submit_week", "accept", "reopen", "close_week",
    ),
    **_changes(
        "EmployeeAdminManagementService", {DataArea.EMPLOYEES},
        "reopen_period", "delete_registration", "delete_employee",
    ),
    **_changes(
        "PermissionService", {DataArea.ADMINISTRATION, DataArea.EMPLOYEES},
        "create_user_with_temp_password",
    ),
    **_changes(
        "PermissionService", {DataArea.ADMINISTRATION},
        "set_user_active", "unlock_user", "update_user", "update_user_role",
        "reset_user_password", "delete_user", "create_role", "update_role", "delete_role",
    ),
    **_changes(
        "CenterSettingsService", {DataArea.ADMINISTRATION},
        "save",
    ),
})


class RPCRegistry:
    """Resolve only explicitly declared RPC methods and authorization policies."""

    def __init__(self, services: Mapping[str, object]) -> None:
        self._services = dict(services)

    def policy_for(self, service_name: str, method_name: str) -> Requires | ServiceEnforced | None:
        return RPC_METHODS.get(service_name, {}).get(method_name)

    def resolve(self, service_name: str, method_name: str) -> Callable | None:
        if self.policy_for(service_name, method_name) is None:
            return None
        service = self._services.get(service_name)
        method = getattr(service, method_name, None)
        return method if callable(method) else None

    def edited_table(self, service_name: str, method_name: str) -> str | None:
        return EDITED_TABLES.get(f"{service_name}.{method_name}")

    def changed_areas(self, service_name: str, method_name: str) -> frozenset[DataArea]:
        return CHANGED_AREAS[f"{service_name}.{method_name}"]

    def is_write(self, service_name: str, method_name: str) -> bool:
        policy = self.policy_for(service_name, method_name)
        return policy is not None and policy.writes

    def manifest(self, user: object, permission_service: object) -> tuple[str, ...]:
        methods = []
        for service_name in sorted(RPC_METHODS):
            for method_name in sorted(RPC_METHODS[service_name]):
                policy = self.policy_for(service_name, method_name)
                if self.resolve(service_name, method_name) is None:
                    continue
                if isinstance(policy, Requires) and not all(
                    permission_service.has_permission(capability.value, user)
                    for capability in policy.capabilities
                ):
                    continue
                methods.append(f"{service_name}.{method_name}")
        return tuple(methods)


__all__ = [
    "CHANGED_AREAS", "EDITED_TABLES", "Requires", "ServiceEnforced", "RPC_METHODS", "RPCRegistry",
]
