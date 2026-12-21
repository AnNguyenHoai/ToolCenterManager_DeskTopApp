# -*- coding: utf-8 -*-
"""Current authenticated user context, isolated per thread and async task."""

from contextvars import ContextVar
from typing import Optional

from centermanager.models.user import User


_current_user: ContextVar[Optional[User]] = ContextVar(
    "centermanager_current_user",
    default=None,
)


def get_current_user() -> Optional[User]:
    """Return the user bound to the current execution context."""
    return _current_user.get()


def set_current_user(user: Optional[User]) -> None:
    """Set the user for the current thread/async execution context."""
    _current_user.set(user)


def clear_current_user() -> None:
    """Clear the user for the current execution context."""
    _current_user.set(None)


class CurrentUserContext:
    """Temporarily bind a user and restore the exact previous context value."""

    def __init__(self, user: Optional[User]):
        self._user = user
        self._token = None

    def __enter__(self):
        self._token = _current_user.set(self._user)
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        if self._token is not None:
            _current_user.reset(self._token)
            self._token = None
