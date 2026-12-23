"""Server variants of services whose desktop form assumes a single user."""

from __future__ import annotations

from sqlalchemy.orm import sessionmaker

from centermanager.core.capabilities import Capability
from centermanager.services.home_dashboard_service import (
    HomeDashboardService,
    WorkspaceSummary,
)
from centermanager.services.outstanding_service import OutstandingService
from centermanager.services.permission_service import PermissionService
from centermanager.services.student_overview_service import StudentOverviewService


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
        if self._permission_service.has_permission(Capability.FINANCE_VIEW.value):
            return rows
        # None means "withheld"; zero would read as "owes nothing".
        return [{**row, "debt": None} for row in rows]


__all__ = ["DebtScopedStudentOverviewService", "PerRequestHomeDashboardService"]
