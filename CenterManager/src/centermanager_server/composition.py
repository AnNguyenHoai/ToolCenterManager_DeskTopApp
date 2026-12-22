"""Minimal server composition for authentication services (TECH-103c)."""

from __future__ import annotations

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
    permission_service: PermissionService | None = None,
) -> dict[str, object]:
    """Build canonical read-only RPC services on the server DB."""
    # Import model modules and the DTO before any wire payload is decoded. This
    # registers ORM mappings while keeping app-module import headless (TECH-103a).
    import centermanager.models  # noqa: F401
    from centermanager.services.assessment_service import AssessmentService
    from centermanager.services.parent_service import ParentService
    from centermanager.services.student_service import StudentService
    from centermanager.services.student_summary_service import StudentSummaryService
    from centermanager.services.timeline_service import TimelineService

    timeline_service = TimelineService(session_factory)
    student_service = StudentService(session_factory, timeline_service=timeline_service)
    parent_service = ParentService(session_factory, timeline_service=timeline_service)
    assessment_service = AssessmentService(session_factory, timeline_service=timeline_service)
    summary_service = StudentSummaryService(
        student_service, parent_service, assessment_service, timeline_service, session_factory
    )
    return {
        "PermissionService": permission_service or PermissionService(session_factory),
        "StudentService": student_service,
        "ParentService": parent_service,
        "StudentSummaryService": summary_service,
    }


__all__ = ["build_auth_services", "build_rpc_services"]
