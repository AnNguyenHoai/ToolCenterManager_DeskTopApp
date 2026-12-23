"""Server variants of services whose desktop form assumes a single user."""

from __future__ import annotations

from dataclasses import replace
from typing import TypeVar

from sqlalchemy import inspect as sa_inspect
from sqlalchemy.orm import sessionmaker

from centermanager.core.capabilities import Capability
from centermanager.models.employee_document import EmployeeDocument
from centermanager.models.enrollment_transfer import EnrollmentTransfer
from centermanager.models.timeline_event import TimelineEvent, TimelineEventType
from centermanager.models.tuition_adjustment import TuitionAdjustment
from centermanager.repositories.provider import SqlAlchemyRepositoryProvider
from centermanager.services.class_service import ClassService
from centermanager.services.class_timeline_service import ClassTimelineService
from centermanager.services.employee_service import EmployeeService
from centermanager.services.enrollment_transfer_service import EnrollmentTransferService
from centermanager.services.home_dashboard_service import (
    HomeDashboardService,
    WorkspaceSummary,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionDeniedError, PermissionService
from centermanager.services.student_overview_service import StudentOverviewService
from centermanager.services.timeline_service import TimelineService
from centermanager.services.tuition_adjustment_service import (
    RefundExceedsAvailableError,
    TuitionAdjustmentService,
    TuitionAdjustmentValidationError,
)

# Their description and metadata quote payment amounts.
_MONEY_EVENTS = frozenset({
    TimelineEventType.INCOME_CREATED.value,
    TimelineEventType.INCOME_UPDATED.value,
    TimelineEventType.INCOME_DELETED.value,
    TimelineEventType.TUITION_COLLECTED.value,
})
_Row = TypeVar("_Row")


def _can_view_finance(permission_service: PermissionService) -> bool:
    return permission_service.has_permission(Capability.FINANCE_VIEW.value)


def _withhold(row: _Row, *columns: str) -> _Row:
    """Copy a mapped row with ``columns`` set to None, which means "withheld".

    The original may still belong to a session, where a change could be saved.
    The copy carries no relationships.
    """
    state = sa_inspect(row)
    values = {
        prop.key: state.dict[prop.key]
        for prop in state.mapper.column_attrs
        if prop.key in state.dict
    }
    return type(row)(**{**values, **dict.fromkeys(columns)})


class PerRequestHomeDashboardService:
    """Compute the home summaries for the calling user on every request.

    HomeDashboardService caches the summaries of whichever user asked first. On
    a shared server that would show one user's finance totals to another, and
    would go stale because not every write publishes an invalidating event.
    """

    def __init__(self, session_factory: sessionmaker) -> None:
        self._session_factory = session_factory

    def get_workspace_summaries(self) -> list[WorkspaceSummary]:
        return HomeDashboardService(self._session_factory).get_workspace_summaries()


class DebtScopedStudentOverviewService(StudentOverviewService):
    """Student overview whose debt column is visible only with finance.view."""

    def __init__(
        self,
        session_factory: sessionmaker,
        outstanding_service: OutstandingService,
        permission_service: PermissionService,
    ) -> None:
        super().__init__(session_factory, outstanding_service)
        self._permission_service = permission_service

    def list_rows(self, **filters):
        rows = super().list_rows(**filters)
        if _can_view_finance(self._permission_service):
            return rows
        # None means "withheld"; zero would read as "owes nothing".
        return [{**row, "debt": None} for row in rows]


class FinanceScopedTimelineService(TimelineService):
    """Student timeline whose payment details are visible only with finance.view."""

    def __init__(
        self, session_factory: sessionmaker, permission_service: PermissionService
    ) -> None:
        super().__init__(session_factory)
        self._permission_service = permission_service

    def get_student_timeline(
        self, student_id: int, limit: int | None = None
    ) -> list[TimelineEvent]:
        events = super().get_student_timeline(student_id, limit)
        if _can_view_finance(self._permission_service):
            return events
        return [
            _withhold(event, "description", "metadata_json")
            if event.event_type in _MONEY_EVENTS else event
            for event in events
        ]


class FinanceScopedClassService(ClassService):
    """Class service whose tuition totals are visible only with finance.view."""

    def __init__(
        self,
        session_factory: sessionmaker,
        permission_service: PermissionService,
        *,
        timeline_service: ClassTimelineService,
        event_bus,
    ) -> None:
        super().__init__(session_factory, timeline_service=timeline_service, event_bus=event_bus)
        self._permission_service = permission_service

    def find_legacy_enrollment_duplicates(self, class_id: int):
        candidates = super().find_legacy_enrollment_duplicates(class_id)
        if _can_view_finance(self._permission_service):
            return candidates
        return [replace(candidate, tuition_income_total=None) for candidate in candidates]


class FinanceScopedEnrollmentTransferService(EnrollmentTransferService):
    """Transfers without finance.view move the whole credit and never show it."""

    def __init__(
        self, session_factory: sessionmaker, permission_service: PermissionService
    ) -> None:
        super().__init__(session_factory)
        self._permission_service = permission_service

    def preview(self, source_enrollment_id: int, target_class_id: int) -> dict:
        result = super().preview(source_enrollment_id, target_class_id)
        if _can_view_finance(self._permission_service):
            return result
        return {**result, "source_balance": None, "available_prepaid_credit": None}

    def transfer(
        self,
        source_enrollment_id: int,
        target_class_id: int,
        *,
        transferred_credit=0,
        transfer_all_credit: bool = False,
        reason: str,
        actor=None,
        idempotency_key: str | None = None,
    ) -> EnrollmentTransfer:
        can_view_finance = _can_view_finance(self._permission_service)
        # A chosen amount would reveal the balance through the error that caps it.
        if not can_view_finance and (transfer_all_credit is not True or transferred_credit != 0):
            raise PermissionDeniedError(
                "Capability 'finance.view' is required to choose the transferred credit."
            )
        result = super().transfer(
            source_enrollment_id,
            target_class_id,
            transferred_credit=transferred_credit,
            transfer_all_credit=transfer_all_credit,
            reason=reason,
            actor=actor,
            idempotency_key=idempotency_key,
        )
        if can_view_finance:
            return result
        return _withhold(result, "transferred_credit", "source_balance_before")


class ProfileScopedEmployeeDocumentService:
    """List an employee's documents for callers who may open that profile.

    EmployeeDocumentService checks nothing: the desktop only shows the list
    inside a profile that EmployeeService already allowed.
    """

    def __init__(self, session_factory: sessionmaker, employee_service: EmployeeService) -> None:
        self._session_factory = session_factory
        self._employee_service = employee_service
        self._repository_provider = SqlAlchemyRepositoryProvider()

    def list_documents(self, employee_id: int) -> list[EmployeeDocument]:
        self._employee_service.get_employee(employee_id)
        with self._session_factory() as session:
            return self._repository_provider.employee_documents(session).list_for_employee(
                employee_id
            )


class FinanceScopedTuitionAdjustmentService(TuitionAdjustmentService):
    """Refunds whose errors quote the available amount only with finance.view."""

    def __init__(
        self, session_factory: sessionmaker, permission_service: PermissionService, *, event_bus
    ) -> None:
        super().__init__(session_factory, event_bus=event_bus)
        self._permission_service = permission_service

    def refund(self, *args, **kwargs) -> TuitionAdjustment:
        try:
            return super().refund(*args, **kwargs)
        except RefundExceedsAvailableError:
            if _can_view_finance(self._permission_service):
                raise
            raise TuitionAdjustmentValidationError(
                "Refund amount exceeds the refundable tuition."
            ) from None


__all__ = [
    "DebtScopedStudentOverviewService",
    "FinanceScopedClassService",
    "FinanceScopedEnrollmentTransferService",
    "FinanceScopedTimelineService",
    "FinanceScopedTuitionAdjustmentService",
    "PerRequestHomeDashboardService",
    "ProfileScopedEmployeeDocumentService",
]
