# -*- coding: utf-8 -*-
"""Which actions a screen may offer, besides the Start/Finish Editing state.

The local app decides with its edit session alone, so everything here is
allowed. In server mode there is no edit session: an action is offered only if
the server lists its RPC method for the signed-in user. The server checks
every call again.
"""
from __future__ import annotations

from typing import Optional, Protocol

from PySide6.QtWidgets import QGraphicsOpacityEffect, QWidget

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


def restrict(control, *methods: str, capability: str = "", unavailable: str = "") -> None:
    """Lock a button or menu action whose server methods the user may not call.

    The caller first sets the state that its screen wants; this only takes away.
    ``unavailable`` says why a permitted user cannot use it now, if so.
    """
    if not server_mode():
        return
    reason = unavailable if can(*methods, capability=capability) else NOT_PERMITTED_TEXT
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
    "NOT_PERMITTED_TEXT", "UNSUPPORTED_TEXT", "can", "lock_local_only", "restrict",
    "server_mode", "use_server_permissions",
]
