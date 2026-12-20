# -*- coding: utf-8 -*-
"""Collaboration - Platform collaboration runtime."""

from .collaboration_manager import CollaborationManager, WriteRequestResult, WriteRequestInfo
from .finishing_authority_compat import install_finishing_authority_compat

# Queue intent and typed lease contention are owned by CollaborationManager.
# Normalize the legacy authority response at the same package boundary.  The
# transaction/lock implementation remains the source of truth for finishing
# state; this only makes the public validation result consistent with it.
install_finishing_authority_compat(CollaborationManager)

from .runtime_session import RuntimeSession
from .runtime_lock import RuntimeLock
from .write_queue import WriteQueue, WriteRequest
from .heartbeat import HeartbeatRepository, HeartbeatManager
from .presence_manager import PresenceManager
from .arbitration import Priority, Arbitration
from .events import (
    SessionStarted,
    SessionEnded,
    WriteRequested,
    WriteGranted,
    WriteReleased,
    HeartbeatUpdated,
    HeartbeatTimeout,
    QueueUpdated,
    LockReleased,
    ModeChanged,
)
from .exceptions import (
    CollaborationError,
    LockAlreadyHeldError,
    LockNotHeldError,
    LockTimeoutError,
    SessionNotFoundError,
    SessionExpiredError,
    QueueEmptyError,
    InvalidPriorityError,
    HeartbeatTimeoutError,
    CollaborationNotInitializedError,
)
from .mode_manager import ModeManager, CollaborationMode
from .lock_manager import LockManager
from .edit_session_manager import EditSessionManager
from .json_lock_repository import JsonLockRepository
from .json_metadata_repository import JsonMetadataRepository
from .metadata_repository import MetadataRepository
from .lock_repository import LockRepository


_POLLING_EXPORTS = {
    "CollaborationPoller",
    "CollaborationSnapshot",
    "CollaborationStateChanged",
    "PollerMode",
}


def __getattr__(name: str):
    """Load the optional Qt polling adapter only when explicitly requested.

    The collaboration package is also imported by service-layer WRITE
    transaction code. Eagerly importing poller here would make every service
    import require PySide6, even though the poller is a desktop UI adapter.
    """
    if name in _POLLING_EXPORTS:
        from importlib import import_module

        poller = import_module(".poller", __name__)
        value = getattr(poller, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "CollaborationManager",
    "WriteRequestResult",
    "WriteRequestInfo",
    "RuntimeSession",
    "RuntimeLock",
    "WriteQueue",
    "WriteRequest",
    "HeartbeatRepository",
    "HeartbeatManager",
    "PresenceManager",
    "Priority",
    "Arbitration",
    "SessionStarted",
    "SessionEnded",
    "WriteRequested",
    "WriteGranted",
    "WriteReleased",
    "HeartbeatUpdated",
    "HeartbeatTimeout",
    "QueueUpdated",
    "LockReleased",
    "ModeChanged",
    "CollaborationError",
    "LockAlreadyHeldError",
    "LockNotHeldError",
    "LockTimeoutError",
    "SessionNotFoundError",
    "SessionExpiredError",
    "QueueEmptyError",
    "InvalidPriorityError",
    "HeartbeatTimeoutError",
    "CollaborationNotInitializedError",
    "ModeManager",
    "CollaborationMode",
    "LockManager",
    "EditSessionManager",
    "JsonLockRepository",
    "JsonMetadataRepository",
    "MetadataRepository",
    "LockRepository",
    "CollaborationPoller",
    "CollaborationSnapshot",
    "CollaborationStateChanged",
    "PollerMode",
]
