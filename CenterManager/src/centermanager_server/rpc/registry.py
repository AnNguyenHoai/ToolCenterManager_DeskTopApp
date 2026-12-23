"""Read-only RPC registry and declarative authorization policies."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Mapping

from centermanager.core.capabilities import Capability


@dataclass(frozen=True)
class Requires:
    """Capability checked by the RPC endpoint before service invocation."""

    capability: Capability


@dataclass(frozen=True)
class ServiceEnforced:
    """The canonical service enforces authorization internally."""

    note: str


def _reads(capability: Capability, *methods: str) -> dict[str, Requires]:
    """Declare read methods that share one capability."""
    return {method: Requires(capability) for method in methods}


# Deliberately absent (TECH-106a): methods taking file paths, import/export and
# reports; pure helpers the client runs locally (FinancePeriodService.
# get_period_bounds, MonthlyAttendanceExceptionService.to_csv); and
# StudentService.get_student_including_deleted, which no screen calls.
RPC_METHODS: Mapping[str, Mapping[str, Requires | ServiceEnforced]] = MappingProxyType({
    "PermissionService": MappingProxyType({
        "reset_user_password": Requires(Capability.USER_RESET_PASSWORD),
        "set_user_active": Requires(Capability.USER_UPDATE),
        "update_user_role": Requires(Capability.USER_UPDATE),
        "update_user": Requires(Capability.USER_UPDATE),
        "update_role": Requires(Capability.ROLE_MANAGE),
    }),
    "StudentService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_student",
        "get_student_by_code",
        "list_students",
        "list_active_non_archived_students",
        "search_students",
        "search_students_page",
        "get_student_with_relations",
    )),
    "ParentService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_parents_for_student",
    )),
    "StudentSummaryService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_summary",
    )),
    "AssessmentService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_assessment",
        "get_assessments_for_student",
        "get_latest_assessment",
        "get_all_assessments_with_student",
        "get_assessments_for_student_with_student",
    )),
    "StudentNoteService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_notes_for_student",
        "get_note_by_id",
    )),
    "TimelineService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_student_timeline",
    )),
    "StudentDashboardService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_stats",
        "get_recent_activities",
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
    "StudentDocumentService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "get_documents_for_student",
    )),
    # Debt is withheld from callers without finance.view; see rpc/adapters.py.
    "StudentOverviewService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "list_rows",
    )),
    "ClassService": MappingProxyType(_reads(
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
        "preview_archive_class",
    )),
    "ClassTimelineService": MappingProxyType(_reads(
        Capability.CLASS_VIEW,
        "get_class_timeline",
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
    }),
    "EnrollmentTransferService": MappingProxyType(_reads(
        Capability.STUDENT_VIEW,
        "preview",
    )),
    "SessionService": MappingProxyType(_reads(
        Capability.LESSON_VIEW,
        "get_session",
        "get_sessions_for_class",
    )),
    "SessionNoteService": MappingProxyType(_reads(
        Capability.LESSON_VIEW,
        "get_note",
    )),
    "StudentHighlightService": MappingProxyType(_reads(
        Capability.LESSON_VIEW,
        "get_highlights_for_session",
        "get_highlights_for_student",
    )),
    "AttendanceService": MappingProxyType(_reads(
        Capability.ATTENDANCE_VIEW,
        "get_roster_for_session",
        "can_edit_session_attendance",
        "get_attendance_for_session",
        "get_attendance_for_student",
        "get_summary_for_session",
        "get_session_attendance_overview",
        "get_attendance_rate_for_student",
    )),
    "MonthlyAttendanceExceptionService": MappingProxyType(_reads(
        Capability.ATTENDANCE_VIEW,
        "list_rows",
    )),
    "OutstandingService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "get_student_summary",
    )),
    "IncomeService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "list_incomes",
    )),
    "FinancePeriodService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "get_active_period",
    )),
    "TuitionAdjustmentService": MappingProxyType(_reads(
        Capability.FINANCE_VIEW,
        "preview",
    )),
    "HomeDashboardService": MappingProxyType({
        "get_workspace_summaries": ServiceEnforced(
            "Each workspace card is added only when the current user holds that "
            "workspace's view capability; the student card is common to all users."
        ),
    }),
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

    def manifest(self, user: object, permission_service: object) -> tuple[str, ...]:
        methods = []
        for service_name in sorted(RPC_METHODS):
            for method_name in sorted(RPC_METHODS[service_name]):
                policy = self.policy_for(service_name, method_name)
                if self.resolve(service_name, method_name) is None:
                    continue
                if isinstance(policy, Requires) and not permission_service.has_permission(
                    policy.capability.value, user
                ):
                    continue
                methods.append(f"{service_name}.{method_name}")
        return tuple(methods)


__all__ = ["Requires", "ServiceEnforced", "RPC_METHODS", "RPCRegistry"]
