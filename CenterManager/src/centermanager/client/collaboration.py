"""What replaces CollaborationManager when every save goes straight to the server."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from centermanager.events.dispatcher import EventDispatcherProtocol

if TYPE_CHECKING:
    from centermanager.client.backend import RemoteBackend


class RemoteCollaborationAdapter:
    """The part of CollaborationManager that screens use, without an edit session.

    There is no lock to take: a signed-in user is always "writing", and the
    server decides each call from that user's permissions. Every member is
    listed here on purpose, so a screen that needs anything else fails loudly.
    """

    # WriteGuard then skips the checks of the local database and its journal.
    writes_go_to_server = True

    def __init__(self, backend: RemoteBackend, event_bus: EventDispatcherProtocol) -> None:
        self._backend = backend
        self._event_bus = event_bus

    def is_initialized(self) -> bool:
        return True

    def is_writing(self) -> bool:
        return self._backend.user is not None

    def ensure_write(self) -> bool:
        return self.is_writing()

    def get_session_id(self) -> str | None:
        """There is no collaboration session, so no event can belong to it."""
        return None

    def get_lock_status(self) -> dict[str, Any]:
        return {"locked": False, "owner": None, "session_id": None}

    def get_diagnostics(self) -> dict[str, Any]:
        user = self._backend.user
        return {
            "mode": "SERVER",
            "user": user.username if user else None,
            "session_id": None,
            "lock": self.get_lock_status(),
            "waiting_users": [],
        }

    def get_health(self) -> dict[str, Any]:
        return {"status": "HEALTHY", "details": {"mode": "SERVER"}}

    def shutdown(self) -> None:
        """Nothing to release."""


__all__ = ["RemoteCollaborationAdapter"]
