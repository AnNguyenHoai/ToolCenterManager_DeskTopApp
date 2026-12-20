# -*- coding: utf-8 -*-
"""Platform - Core platform components."""

from importlib import import_module

from .bootstrap import BootstrapManager
from .context import (
    PlatformContext,
    RuntimeContext,
    DeploymentContext,
    SessionContext,
    WorkspaceContext,
    UserContext,
    ConfigurationContext,
)
from .lifecycle import PlatformLifecycle, PlatformLifecycleState
from .workspace import WorkspaceDescriptor, WorkspaceRegistry
from .repository import (
    RepositoryManager,
    RepositoryState,
    ManifestLoader,
    RuntimeValidator,
    AtomicFileWriter,
)
from .synchronization import (
    SynchronizationManager,
    SynchronizationProvider,
    GitSynchronizationProvider,
    SynchronizationPolicy,
    SyncPolicy,
    VersionResolver,
    VersionStatus,
    SynchronizationResult,
    SyncResult,
    RetryPolicy,
)
from .collaboration import (
    CollaborationManager,
    RuntimeSession,
    RuntimeLock,
    WriteQueue,
    WriteRequest,
    HeartbeatRepository,
    HeartbeatManager,
    PresenceManager,
    Priority,
    Arbitration,
)
from .business import (
    BusinessModule,
    BusinessModuleLifecycle,
    WorkspaceRegistration,
    WriteGuard,
    ReadGuard,
    PermissionGuard,
)
from .business.module_registry import BusinessModuleRegistry   # <-- THÊM
from .runtime.context_manager import RuntimeContextManager
from .runtime.context.runtime_state import RuntimeState


_SYNC_EXPORTS = {
    "RuntimeSyncService",
    "SyncStatus",
    "AutoPullPolicy",
    "ReloadDecisionService",
    "ReloadDecision",
    "ReloadState",
}


def __getattr__(name: str):
    """Load synchronization services only when explicitly requested.

    The sync package includes the desktop Qt runtime adapter. Keeping these
    exports lazy allows platform consumers used by headless services to import
    the platform package without importing PySide6.
    """
    if name in _SYNC_EXPORTS:
        module = import_module(".sync", __name__)
        value = getattr(module, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BootstrapManager",
    "PlatformContext",
    "RuntimeContext",
    "DeploymentContext",
    "SessionContext",
    "WorkspaceContext",
    "UserContext",
    "ConfigurationContext",
    "PlatformLifecycle",
    "PlatformLifecycleState",
    "WorkspaceDescriptor",
    "WorkspaceRegistry",
    "RepositoryManager",
    "RepositoryState",
    "ManifestLoader",
    "RuntimeValidator",
    "AtomicFileWriter",
    "SynchronizationManager",
    "SynchronizationProvider",
    "GitSynchronizationProvider",
    "SynchronizationPolicy",
    "SyncPolicy",
    "VersionResolver",
    "VersionStatus",
    "SynchronizationResult",
    "SyncResult",
    "RetryPolicy",
    "CollaborationManager",
    "RuntimeSession",
    "RuntimeLock",
    "WriteQueue",
    "WriteRequest",
    "HeartbeatRepository",
    "HeartbeatManager",
    "PresenceManager",
    "Priority",
    "Arbitration",
    "RuntimeSyncService",
    "SyncStatus",
    "AutoPullPolicy",
    "ReloadDecisionService",
    "ReloadDecision",
    "ReloadState",
    "BusinessModule",
    "BusinessModuleLifecycle",
    "WorkspaceRegistration",
    "WriteGuard",
    "ReadGuard",
    "PermissionGuard",
    "BusinessModuleRegistry",   # <-- THÊM
    "RuntimeContextManager",
    "RuntimeState",
]