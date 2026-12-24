"""Authentication, keyring-backed refresh tokens, and single-flight refresh."""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from typing import Callable

import httpx
from centermanager.client.transport import (
    HTTPTransport,
    RemoteHTTPError,
    ServerUnavailable,
    WriteOutcomeUnknown,
)

# The connection was never established, so the server cannot have run the call.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
# Answers of the reverse proxy when the application server gave none.
_GATEWAY_FAILURES = frozenset({502, 503, 504})


def error_detail(response: httpx.Response, default: str) -> str:
    """Return the server's own message, or ``default`` when it sent none."""
    try:
        detail = response.json().get("detail")
    except (ValueError, AttributeError):
        return default
    return detail if isinstance(detail, str) and detail else default


class SessionExpired(RuntimeError):
    """The refresh session is no longer valid and the user must sign in again."""


class KeyringTokenStore:
    """Persist only refresh-token material in the OS credential store."""

    def __init__(self, service_name: str = "CenterManager", account: str = "default", *, backend=None):
        self.service_name = service_name
        self.account = account
        self._backend = backend

    def _get_backend(self):
        if self._backend is None:
            import keyring
            self._backend = keyring
        return self._backend

    def save(self, refresh_token: str, refresh_expires_at: str) -> None:
        payload = json.dumps(
            {"refresh_token": refresh_token, "refresh_expires_at": refresh_expires_at},
            separators=(",", ":"),
        )
        self._get_backend().set_password(self.service_name, self.account, payload)

    def load(self) -> tuple[str, str] | None:
        payload = self._get_backend().get_password(self.service_name, self.account)
        if not payload:
            return None
        try:
            value = json.loads(payload)
            token, expiry = value["refresh_token"], value["refresh_expires_at"]
        except (ValueError, TypeError, KeyError) as exc:
            raise SessionExpired("Stored refresh session is invalid; sign in again.") from exc
        if not isinstance(token, str) or not token or not isinstance(expiry, str):
            raise SessionExpired("Stored refresh session is invalid; sign in again.")
        return token, expiry

    def clear(self) -> None:
        backend = self._get_backend()
        try:
            backend.delete_password(self.service_name, self.account)
        except getattr(getattr(backend, "errors", None), "PasswordDeleteError", ()):
            pass


class AuthClient:
    """Own access-token memory and serialize concurrent refresh attempts."""

    def __init__(
        self,
        transport: HTTPTransport,
        token_store: KeyringTokenStore | None = None,
        *,
        on_session_expired: Callable[[], None] | None = None,
    ) -> None:
        self.transport = transport
        self.token_store = token_store or KeyringTokenStore()
        self.on_session_expired = on_session_expired
        self._access_token: str | None = None
        # Counts sign-ins and sign-outs. An answer to a call of an earlier session must
        # not replace or end the present one: ChangePoller calls from its own thread.
        self._session_number = 0
        self._session_lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self.session_expired = threading.Event()

    @property
    def access_token(self) -> str | None:
        return self._access_token

    def login(self, username: str, password: str, client_version: str) -> dict:
        # A login whose answer is lost changes no data, so it counts as a read.
        response = self._send(
            "POST",
            "/api/v1/auth/login",
            json={
                "username": username,
                "password": password,
                "client_version": client_version,
            },
            writes=False,
        )
        if response.status_code != 200:
            raise RemoteHTTPError(
                response.status_code, error_detail(response, "Login failed.")
            )
        payload = response.json()
        self._accept_tokens(payload)
        self.session_expired.clear()
        return payload.get("user", {})

    def logout(self) -> None:
        try:
            stored = self.token_store.load()
            if stored is not None:
                self._send(
                    "POST",
                    "/api/v1/auth/logout",
                    json={"refresh_token": stored[0]},
                    writes=False,
                )
        finally:
            self._clear_session()

    def discard_session(self) -> None:
        """Forget the local tokens without contacting the server."""
        self._clear_session()

    def request(
        self, method: str, path: str, *, json: object = None, writes: bool = True
    ) -> httpx.Response:
        """Send an authenticated call; only a 401 is answered by sending it again.

        ``writes`` tells whether the call may change data. A lost answer raises
        WriteOutcomeUnknown for a write and ServerUnavailable for a read.
        """
        with self._session_lock:
            observed_token, session = self._access_token, self._session_number
        if not observed_token:
            raise SessionExpired("Please sign in to continue.")
        response = self._send(
            method, path, json=json, access_token=observed_token, writes=writes
        )
        if response.status_code != 401:
            return response

        self._refresh_single_flight(observed_token, session)
        current_token = self._access_token
        if not current_token:
            raise SessionExpired("Session expired; please sign in again.")
        # The server rejected the first call before running it.
        retry = self._send(
            method, path, json=json, access_token=current_token, writes=writes
        )
        if retry.status_code == 401:
            self._expire_session(session)
            raise SessionExpired("Session expired; please sign in again.")
        return retry

    def _send(
        self,
        method: str,
        path: str,
        *,
        json: object,
        writes: bool,
        access_token: str | None = None,
    ) -> httpx.Response:
        try:
            response = self.transport.request(
                method, path, json=json, access_token=access_token
            )
        except _NEVER_SENT as exc:
            raise ServerUnavailable() from exc
        except httpx.TransportError as exc:
            if writes:
                raise WriteOutcomeUnknown() from exc
            raise ServerUnavailable() from exc
        if response.status_code in _GATEWAY_FAILURES:
            if writes:
                raise WriteOutcomeUnknown()
            raise ServerUnavailable(status_code=response.status_code)
        return response

    def _refresh_single_flight(self, observed_token: str, session: int) -> None:
        with self._refresh_lock:
            if self.session_expired.is_set():
                raise SessionExpired("Session expired; please sign in again.")
            if self._access_token != observed_token and self._access_token:
                return

            try:
                stored = self.token_store.load()
                if stored is None:
                    raise SessionExpired(
                        "No refresh session is available; sign in again."
                    )
                refresh_token, expires_at = stored
                expiry = datetime.fromisoformat(
                    expires_at.replace("Z", "+00:00")
                )
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) >= expiry.astimezone(timezone.utc):
                    raise SessionExpired(
                        "Refresh session expired; please sign in again."
                    )
            except SessionExpired:
                self._expire_session(session)
                raise
            except (TypeError, ValueError) as exc:
                self._expire_session(session)
                raise SessionExpired(
                    "Stored refresh session is invalid; sign in again."
                ) from exc

            try:
                response = self.transport.request(
                    "POST",
                    "/api/v1/auth/refresh",
                    json={"refresh_token": refresh_token},
                )
            except httpx.TransportError as exc:
                raise ServerUnavailable() from exc

            if response.status_code in {400, 401, 403}:
                self._expire_session(session)
                raise SessionExpired(
                    "Refresh session is invalid or revoked; please sign in again."
                )
            if response.status_code >= 500:
                raise ServerUnavailable(
                    status_code=response.status_code
                )
            if response.status_code != 200:
                raise RemoteHTTPError(
                    response.status_code,
                    "Remote refresh request failed.",
                )

            try:
                payload = response.json()
                self._accept_tokens(payload, session)
            except (ValueError, TypeError, AttributeError, SessionExpired) as exc:
                self._expire_session(session)
                raise SessionExpired(
                    "Server returned an invalid authentication session."
                ) from exc

    def _accept_tokens(self, payload: dict, session: int | None = None) -> None:
        """Keep the tokens of a sign-in, or those that renew ``session``."""
        access, refresh, expires_at = (
            payload.get("access_token"),
            payload.get("refresh_token"),
            payload.get("refresh_expires_at"),
        )
        if not all(isinstance(value, str) and value for value in (access, refresh, expires_at)):
            raise SessionExpired("Server returned an invalid authentication session.")
        with self._session_lock:
            if session is None:
                self._session_number += 1
            elif session != self._session_number:
                raise SessionExpired("The session has ended in the meantime.")
            self.token_store.save(refresh, expires_at)
            self._access_token = access

    def _clear_session(self) -> None:
        with self._session_lock:
            self._session_number += 1
            self._access_token = None
            self.token_store.clear()

    def _expire_session(self, session: int) -> None:
        with self._session_lock:
            if session != self._session_number:
                return
            self._clear_session()
            first_notification = not self.session_expired.is_set()
            self.session_expired.set()
        if first_notification and self.on_session_expired is not None:
            try:
                self.on_session_expired()
            except Exception:
                pass
