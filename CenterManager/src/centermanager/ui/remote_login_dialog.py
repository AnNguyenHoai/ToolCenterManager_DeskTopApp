# -*- coding: utf-8 -*-
"""Sign-in dialog for server mode."""
from __future__ import annotations

from typing import Optional

from centermanager.ui.login_dialog import LoginDialog
from centermanager.ui.remote_errors import connection_error_text


class RemoteLoginDialog(LoginDialog):
    """LoginDialog that explains server problems and can keep the same account."""

    def __init__(self, permission_service, *, username: Optional[str] = None) -> None:
        """With ``username``, only that account can continue the open window."""
        super().__init__(permission_service)
        if username is not None:
            self.username_edit.setText(username)
            self.username_edit.setReadOnly(True)
            self.password_edit.setFocus()

    def _login_error_text(self, exc: Exception) -> str:
        # RemotePermissionService keeps the HTTP error as the cause.
        return (
            connection_error_text(exc.__cause__)
            or connection_error_text(exc)
            or super()._login_error_text(exc)
        )


__all__ = ["RemoteLoginDialog"]
