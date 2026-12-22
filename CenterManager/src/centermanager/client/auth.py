"""Authentication, keyring-backed refresh tokens, and single-flight refresh."""
from __future__ import annotations

import json

import httpx
import threading
from datetime import datetime, timezone
from typing import Callable

from centermanager.client.transport import HTTPTransport, RemoteHTTPError, ServerUnavailable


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
        self._refresh_lock = threading.Lock()
        self.session_expired = threading.Event()

    @property
    def access_token(self) -> str | None:
        return self._access_token

    def login(self, username: str, password: str, client_version: str) -> dict:
        response = self.transport.request(
            "POST",
            "/api/v1/auth/login",
            json={
                "username": username,
                "password": password,
                "client_version": client_version,
            },
        )
        if response.status_code != 200:
            raise RemoteHTTPError(response.status_code, "Login failed.")
        payload = response.json()
        self._accept_tokens(payload)
        self.session_expired.clear()
        return payload.get("user", {})

    def logout(self) -> None:
        try:
            stored = self.token_store.load()
            if stored is not None:
                self.transport.request(
                    "POST",
                    "/api/v1/auth/logout",
                    json={"refresh_token": stored[0]},
                )
        finally:
            self._clear_session()

    def request(self, method: str, path: str, *, json: object = None):
        observed_token = self._access_token
        if not observed_token:
            raise SessionExpired("Please sign in to continue.")
        response = self.transport.request(
            method, path, json=json, access_token=observed_token
        )
        if response.status_code != 401:
            return response

        self._refresh_single_flight(observed_token)
        current_token = self._access_token
        if not current_token:
            raise SessionExpired("Session expired; please sign in again.")
        retry = self.transport.request(
            method, path, json=json, access_token=current_token
        )
        if retry.status_code == 401:
            self._expire_session()
            raise SessionExpired("Session expired; please sign in again.")
        return retry

    def _refresh_single_flight(self, observed_token: str) -> None:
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
                self._expire_session()
                raise
            except (TypeError, ValueError) as exc:
                self._expire_session()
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
                self._expire_session()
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
                self._accept_tokens(payload)
            except (ValueError, TypeError, AttributeError, SessionExpired) as exc:
                self._expire_session()
                raise SessionExpired(
                    "Server returned an invalid authentication session."
                ) from exc

    def _accept_tokens(self, payload: dict) -> None:
        access, refresh, expires_at = (
            payload.get("access_token"),
            payload.get("refresh_token"),
            payload.get("refresh_expires_at"),
        )
        if not all(isinstance(value, str) and value for value in (access, refresh, expires_at)):
            raise SessionExpired("Server returned an invalid authentication session.")
        self.token_store.save(refresh, expires_at)
        self._access_token = access

    def _clear_session(self) -> None:
        self._access_token = None
        self.token_store.clear()

    def _expire_session(self) -> None:
        self._clear_session()
        first_notification = not self.session_expired.is_set()
        self.session_expired.set()
        if first_notification and self.on_session_expired is not None:
            try:
                self.on_session_expired()
            except Exception:
                pass
