# -*- coding: utf-8 -*-
"""Which actions a screen may offer, besides the Start/Finish Editing state.

The local app decides with its edit session, so here it is only asked for the
capabilities passed as ``needs``. In server mode there is no edit session: an
action is offered only if the server lists its RPC method for the signed-in
user. The service checks every call again.
"""
from __future__ import annotations

from typing import Optional, Protocol

from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

from centermanager.core.current_user import get_current_user
from centermanager.services.authorization_service import AuthorizationService

UNSUPPORTED_TEXT = "Chưa hỗ trợ ở chế độ server"
NOT_PERMITTED_TEXT = "Tài khoản của bạn không có quyền thực hiện thao tác này"

_ORIGINAL_TOOLTIP = "editAccessOriginalToolTip"


class ServerPermissions(Protocol):
    def can_call(self, name: str) -> bool: ...
    def has_capability(self, capability: str) -> bool: ...


_server: Optional[ServerPermissions] = None


def use_server_permissions(permissions: Optional[ServerPermissions]) -> None:
    """Switch every screen to server mode, or back to local mode with None."""
    global _server
    _server = permissions


def server_mode() -> bool:
    return _server is not None


def can(*methods: str, capability: str = "") -> bool:
    """Whether the user may call all ``Service.method`` names."""
    if _server is None:
        return True
    return all(_server.can_call(name) for name in methods) and (
        not capability or _server.has_capability(capability)
    )


def holds(capability: str) -> bool:
    """Whether the user has the capability, in local mode too."""
    if _server is not None:
        return _server.has_capability(capability)
    user = get_current_user()
    # As the services: without a signed-in user there is nobody to refuse.
    return user is None or AuthorizationService.allows(user, capability)


def restrict(
    control, *methods: str, capability: str = "", needs: str = "", unavailable: str = ""
) -> None:
    """Lock a button or menu action whose server methods the user may not call.

    The caller first sets the state that its screen wants; this only takes away.
    ``needs`` is a capability that the local app checks as well.
    ``unavailable`` says why a permitted user cannot use it now, if so.
    """
    if not server_mode() and not needs:
        return
    permitted = can(*methods, capability=capability) and (not needs or holds(needs))
    reason = unavailable if permitted else NOT_PERMITTED_TEXT
    if reason:
        control.setEnabled(False)
    _explain(control, reason)


def lock_local_only(control) -> None:
    """Lock a file, report, import or export action in server mode."""
    if server_mode():
        control.setEnabled(False)
        _explain(control, UNSUPPORTED_TEXT)


def _explain(control, reason: str) -> None:
    original = control.property(_ORIGINAL_TOOLTIP)
    if original is None:
        original = control.toolTip()
        control.setProperty(_ORIGINAL_TOOLTIP, original)
    control.setToolTip(reason or original)
    style = control.styleSheet() if isinstance(control, QWidget) else ""
    if style and ":disabled" not in style:
        # Its own colors would make a locked button look like a working one.
        dimmed = QGraphicsOpacityEffect(control) if reason else None
        if dimmed is not None:
            dimmed.setOpacity(0.4)
        control.setGraphicsEffect(dimmed)


__all__ = [
    "NOT_PERMITTED_TEXT", "UNSUPPORTED_TEXT", "can", "holds", "lock_local_only", "restrict",
    "server_mode", "use_server_permissions",
]
