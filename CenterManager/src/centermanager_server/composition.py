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
    return (
        PermissionService(session_factory),
        SessionService(session_factory, settings),
    )


__all__ = ["build_auth_services"]
