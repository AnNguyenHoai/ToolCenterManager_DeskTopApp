"""PermissionService counterpart for a desktop that is signed in to the server."""
from __future__ import annotations

from typing import TYPE_CHECKING

from centermanager.client import sign_outs
from centermanager.client.auth import error_detail
from centermanager.client.transport import RemoteHTTPError
from centermanager.models.user import User
from centermanager.services.permission_service import AuthenticationError, PermissionService

if TYPE_CHECKING:
    from centermanager.client.backend import PreparedSession, RemoteBackend

_INVALID_CREDENTIALS = "Invalid username or password."
_SIGN_IN_AGAIN = "Your password was changed. Please sign in again with the new password."


class RemotePermissionService:
    """Check permissions on the loaded user; sign in and administer remotely.

    Methods not defined here are forwarded to the server's PermissionService.
    """

    # The canonical checks read only the user passed in or the current user,
    # so they are shared instead of being written a second time.
    has_permission = PermissionService.has_permission
    has_any_permission = PermissionService.has_any_permission
    has_all_permissions = PermissionService.has_all_permissions
    require_permission = PermissionService.require_permission
    require_any_permission = PermissionService.require_any_permission
    get_user_permissions = PermissionService.get_user_permissions
    get_user_role = PermissionService.get_user_role
    is_admin = PermissionService.is_admin
    is_teacher = PermissionService.is_teacher
    is_reception = PermissionService.is_reception
    get_current_user = PermissionService.get_current_user
    set_current_user = PermissionService.set_current_user

    def __init__(self, backend: RemoteBackend) -> None:
        self._backend = backend
        self._remote = backend.service("PermissionService")

    def __getattr__(self, method_name: str):
        if method_name.startswith("_"):
            raise AttributeError(method_name)
        return getattr(self._remote, method_name)

    def authenticate_user(self, username: str, password: str) -> User:
        return self.use_session(self.prepare_session(username, password))

    def prepare_session(self, username: str, password: str) -> PreparedSession:
        """Check the password, in any thread; nobody is signed in by this alone."""
        try:
            return self._backend.prepare_session(username, password)
        except RemoteHTTPError as exc:
            # 401 wrong credentials, 422 a value no account can have, 423 locked,
            # 426 outdated application, 429 too many attempts.
            if exc.status_code in {401, 422}:
                raise AuthenticationError(_INVALID_CREDENTIALS) from exc
            if exc.status_code in {423, 426, 429}:
                raise AuthenticationError(str(exc)) from exc
            raise

    def use_session(self, session: PreparedSession) -> User:
        return self._backend.use_session(session)

    def sign_out(self) -> None:
        """Forget the user here at once; the server is told in the background."""
        sign_outs.start(self._backend.end_session())

    def get_user(self, user_id: int) -> User | None:
        """Read an account; users without that right can still read their own."""
        user = self._backend.user
        if user is not None and user.id == user_id and (
            user.force_password_change
            or not self._backend.can_call("PermissionService.get_user")
        ):
            return self._backend.fetch_user()
        return self._remote.get_user(user_id)

    def change_password(self, user_id: int, current_password: str, new_password: str) -> User:
        """Change the signed-in user's password and keep that user signed in."""
        username = self._send_new_password(user_id, current_password, new_password)
        # The server ends every session of the user, including this one.
        try:
            return self._backend.login(username, new_password)
        except Exception as exc:
            self._backend.forget_session()
            raise AuthenticationError(_SIGN_IN_AGAIN) from exc

    def prepare_password_change(
        self, user_id: int, current_password: str, new_password: str
    ) -> PreparedSession:
        """``change_password`` for another thread; ``use_session`` goes on with the result."""
        username = self._send_new_password(user_id, current_password, new_password)
        try:
            return self._backend.prepare_session(username, new_password)
        except Exception as exc:
            raise AuthenticationError(_SIGN_IN_AGAIN) from exc

    def _send_new_password(self, user_id: int, current_password: str, new_password: str) -> str:
        """Change the password on the server; returns whose it is."""
        user = self._backend.user
        if user is None or user.id != user_id:
            raise AuthenticationError("You can only change your own password.")
        response = self._backend.auth.request(
            "POST",
            "/api/v1/auth/change-password",
            json={"current_password": current_password, "new_password": new_password},
        )
        if response.status_code == 422:
            raise AuthenticationError("Current or new password is missing or too long.")
        if response.status_code in {400, 429}:
            raise AuthenticationError(
                error_detail(response, "The password change was rejected.")
            )
        if response.status_code != 204:
            raise RemoteHTTPError(response.status_code, "Password change failed.")
        return user.username
