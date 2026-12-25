"""One signed-in connection to the server, shared by all remote services."""
from __future__ import annotations

from itertools import count

from centermanager.client.auth import AuthClient, SessionExpired
from centermanager.client.changes import ChangePoller
from centermanager.client.files import RemoteFiles
from centermanager.client.permissions import RemotePermissionService
from centermanager.client.proxy import CallObserver, RemoteServiceProxy, RpcManifest
from centermanager.client.transport import RemoteHTTPError, WriteOutcomeUnknown
from centermanager.core.current_user import set_current_user
from centermanager.core.private_files import private_files
from centermanager.events.dispatcher import EventDispatcherProtocol
from centermanager.models.user import User
from centermanager.wire import WireDecodeError, decode

_USER_FIELDS = (
    "id", "username", "full_name", "email", "phone", "is_active", "role_id",
    "force_password_change", "last_login",
)
_ROLE_FIELDS = ("id", "name", "display_name", "description", "is_system")
_PERMISSION_FIELDS = ("id", "name", "description", "category")


class _WithoutLostAnswers:
    """Passes on every outcome but WriteOutcomeUnknown."""

    def __init__(self, observer: CallObserver) -> None:
        self._observer = observer
        self.may_send = observer.may_send
        self.call_succeeded = observer.call_succeeded

    def call_failed(self, error: Exception) -> None:
        if not isinstance(error, WriteOutcomeUnknown):
            self._observer.call_failed(error)


class RemoteBackend:
    """Own the session, the user and the manifest behind every service proxy.

    Proxies read the manifest from here at call time, so those created before
    a new sign-in follow the new user without being rebuilt.
    """

    def __init__(
        self,
        auth: AuthClient,
        client_version: str,
        *,
        event_dispatcher: EventDispatcherProtocol | None = None,
        observer: CallObserver | None = None,
    ) -> None:
        self.auth = auth
        self._client_version = client_version
        self._event_dispatcher = event_dispatcher
        self._observer = observer
        self._user: User | None = None
        self._manifest: RpcManifest | None = None
        self._timezone: str | None = None
        self._changes_mark: str | None = None
        self._changes: ChangePoller | None = None
        self.permission_service = RemotePermissionService(self)
        self.files = RemoteFiles(
            auth, private_files(), event_dispatcher=event_dispatcher, observer=observer
        )

    @property
    def user(self) -> User | None:
        """The signed-in user, detached, with role and permissions loaded."""
        return self._user

    @property
    def center_timezone(self) -> str | None:
        """The center's time zone; None if an older server does not name it."""
        return self._timezone

    def service(
        self, service_name: str, *, explains_lost_answers: bool = False
    ) -> RemoteServiceProxy:
        """Create a proxy without contacting the server.

        ``explains_lost_answers`` is for a screen that tells the user itself what to do
        after WriteOutcomeUnknown, so the main window says nothing about it.
        """
        observer = self._observer
        if explains_lost_answers and observer is not None:
            observer = _WithoutLostAnswers(observer)
        return RemoteServiceProxy(
            service_name,
            self.auth,
            manifest=self._current_manifest,
            event_dispatcher=self._event_dispatcher,
            observer=observer,
        )

    def can_call(self, name: str) -> bool:
        """Whether the server offers ``Service.method`` to the signed-in user."""
        return self._manifest is not None and name in self._manifest.methods

    def has_capability(self, capability: str) -> bool:
        return self.permission_service.has_permission(capability, self._user)

    def login(self, username: str, password: str) -> User:
        """Sign in, then load the user and the manifest once.

        A user who must first change the password is returned but does not
        become the current user until change_password succeeds.
        """
        self.auth.login(username, password, self._client_version)
        try:
            user, self._changes_mark = self._read_me()
            manifest = RpcManifest.load(self.auth)
        except Exception:
            self.forget_session()
            raise
        self._user, self._manifest = user, manifest
        set_current_user(None if user.force_password_change else user)
        return user

    def watch_changes(self) -> None:
        """Publish ServerDataChanged when others change data, from the last sign-in on.

        It goes on when the user has to sign in again, and ends with logout().
        """
        self._changes = ChangePoller(
            self.auth, self._event_dispatcher.publish, since=self._changes_mark
        )
        self._changes.start()

    def logout(self) -> None:
        """End the session; it is forgotten here even if the server is away."""
        if self._changes is not None:
            self._changes.stop()
        try:
            self.auth.logout()
        finally:
            self._forget_user()

    def forget_session(self) -> None:
        """Drop the session on this computer without contacting the server."""
        self._forget_user()
        self.auth.discard_session()

    def fetch_user(self) -> User:
        """Read the signed-in user from the server."""
        return self._read_me()[0]

    def _read_me(self) -> tuple[User, str | None]:
        """The user, and the mark after which changes are news to this desktop."""
        response = self.auth.request("GET", "/api/v1/auth/me", writes=False)
        if response.status_code != 200:
            raise RemoteHTTPError(
                response.status_code, "Unable to load the signed-in user."
            )
        try:
            payload = response.json()
            user = _detached_user(payload)
        except (AttributeError, KeyError, TypeError, ValueError, WireDecodeError) as exc:
            raise RemoteHTTPError(
                500, "Server returned an invalid signed-in user."
            ) from exc
        self._timezone = payload.get("timezone")
        return user, payload.get("changes_mark")

    def _current_manifest(self) -> RpcManifest:
        if self._manifest is None:
            raise SessionExpired("Please sign in to continue.")
        return self._manifest

    def _forget_user(self) -> None:
        self._user = None
        self._manifest = None
        set_current_user(None)


def _detached_user(payload: dict) -> User:
    """Build the user as the codec would, so unloaded columns still raise."""
    ids = count(1)

    def orm(name: str, source: dict, fields: tuple[str, ...], relations: dict) -> dict:
        return {
            "$orm": f"centermanager.models.{name.lower()}.{name}",
            "$id": next(ids),
            "f": {field: source[field] for field in fields},
            "r": relations,
        }

    role = payload["role"]
    encoded_role = None if role is None else orm("Role", role, _ROLE_FIELDS, {
        "permissions": [
            orm("Permission", permission, _PERMISSION_FIELDS, {})
            for permission in role["permissions"]
        ],
    })
    return decode(
        orm("User", payload["user"], _USER_FIELDS, {"role": encoded_role}),
        allow_import=True,
    )


__all__ = ["RemoteBackend"]
