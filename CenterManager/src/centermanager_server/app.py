"""FastAPI application factory and authentication API."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from math import ceil
from typing import AsyncIterator, Deque

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from centermanager.core.current_user import CurrentUserContext, get_current_user
from centermanager.models.user import User
from centermanager.services.permission_service import AuthenticationError
from centermanager_server.auth.tokens import InvalidToken, verify_access_token
from centermanager_server.composition import build_auth_services
from centermanager_server.db import create_database_engine, create_session_factory
from centermanager_server.settings import Settings

logger = logging.getLogger(__name__)

_BEARER = HTTPBearer(auto_error=False)
_ACCESS_TOKEN_SECONDS = 15 * 60
_VERSION_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)


class LoginRequest(BaseModel):
    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=1024)
    client_version: str = Field(min_length=1, max_length=32)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class LogoutRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class LoginRateLimiter:
    """Thread-safe, process-local sliding-window login limiter for one worker."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self._window = window_seconds
        self._lock = threading.Lock()
        self._by_ip: dict[str, Deque[float]] = {}
        self._by_username: dict[str, Deque[float]] = {}

    def check_and_record(self, ip: str, username: str) -> int | None:
        now = time.monotonic()
        user_key = username.casefold()
        with self._lock:
            ip_events = self._prune(self._by_ip.setdefault(ip, deque()), now)
            user_events = self._prune(
                self._by_username.setdefault(user_key, deque()), now
            )
            retry_at: float | None = None
            if len(ip_events) >= 10:
                retry_at = ip_events[0] + self._window
            if len(user_events) >= 5:
                user_retry_at = user_events[0] + self._window
                retry_at = max(retry_at or user_retry_at, user_retry_at)
            if retry_at is not None:
                return max(1, ceil(retry_at - now))
            ip_events.append(now)
            user_events.append(now)
            self._trim_empty(now)
            return None

    def _prune(self, events: Deque[float], now: float) -> Deque[float]:
        cutoff = now - self._window
        while events and events[0] <= cutoff:
            events.popleft()
        return events

    def _trim_empty(self, now: float) -> None:
        # Bound stale keys without adding a background task.
        if len(self._by_ip) + len(self._by_username) < 2048:
            return
        for mapping in (self._by_ip, self._by_username):
            stale = [
                key for key, events in mapping.items()
                if not events or now - events[-1] > self._window
            ]
            for key in stale:
                mapping.pop(key, None)


def _semantic_version(value: str) -> tuple[int, int, int, int, tuple]:
    match = _VERSION_RE.fullmatch(value.strip())
    if match is None:
        raise ValueError("Invalid semantic version")
    major, minor, patch = (int(match.group(i)) for i in (1, 2, 3))
    prerelease = match.group(4)
    if prerelease is None:
        return major, minor, patch, 1, ()
    parts = []
    for part in prerelease.split("."):
        if part.isdigit():
            parts.append((0, int(part)))
        else:
            parts.append((1, part))
    return major, minor, patch, 0, tuple(parts)


def _version_is_older(client_version: str, minimum: str) -> bool:
    try:
        return _semantic_version(client_version) < _semantic_version(minimum)
    except (AttributeError, ValueError):
        return True


def _unauthorized(detail: str = "Authentication required.") -> JSONResponse:
    return JSONResponse(
        status_code=401,
        content={"detail": detail},
        headers={"WWW-Authenticate": "Bearer"},
    )


def _unauthorized_exception(detail: str = "Authentication required.") -> HTTPException:
    return HTTPException(
        status_code=401,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _user_payload(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "full_name": user.full_name,
        "role": user.role.name if user.role is not None else None,
    }


def _utc_iso(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build API routes and PostgreSQL-backed authentication services."""
    config = settings or Settings()
    engine = create_database_engine(config.database_url.get_secret_value())
    session_factory = create_session_factory(engine)
    permission_service, session_service = build_auth_services(session_factory, config)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="CenterManager Server", lifespan=lifespan)
    app.state.settings = config
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.permission_service = permission_service
    app.state.session_service = session_service
    app.state.login_rate_limiter = LoginRateLimiter()

    async def current_user(
        request: Request,
        credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER),
    ):
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise _unauthorized_exception()
        try:
            user_id = verify_access_token(credentials.credentials, config)
        except InvalidToken:
            raise _unauthorized_exception("Invalid or expired access token.")
        user = await run_in_threadpool(permission_service.get_user, user_id)
        if user is None or not user.is_active or user.is_locked:
            raise _unauthorized_exception("Invalid or expired access token.")
        with CurrentUserContext(user):
            yield user

    @app.get("/api/v1/health")
    def health() -> JSONResponse:
        try:
            with engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            logger.exception("Server health check could not reach PostgreSQL")
            return JSONResponse(
                status_code=503,
                content={"status": "degraded", "db": "error"},
            )
        return JSONResponse(status_code=200, content={"status": "ok", "db": "ok"})

    @app.post("/api/v1/auth/login")
    def login(
        payload: LoginRequest,
        request: Request,
        x_client_version: str | None = Header(default=None, alias="X-Client-Version"),
    ) -> JSONResponse:
        client_version = (x_client_version or payload.client_version).strip()
        if _version_is_older(client_version, config.min_client_version):
            return JSONResponse(
                status_code=426,
                content={
                    "detail": (
                        "Phiên bản ứng dụng không còn được hỗ trợ. "
                        f"Vui lòng cập nhật lên phiên bản {config.min_client_version} hoặc mới hơn."
                    ),
                    "min_client_version": config.min_client_version,
                },
            )

        ip = request.client.host if request.client is not None else "unknown"
        retry_after = app.state.login_rate_limiter.check_and_record(
            ip, payload.username
        )
        if retry_after is not None:
            return JSONResponse(
                status_code=429,
                content={"detail": "Too many login attempts. Please try again later."},
                headers={"Retry-After": str(retry_after)},
            )

        try:
            user = permission_service.authenticate_user(
                payload.username, payload.password
            )
        except AuthenticationError:
            # Distinguish a real locked account (423) without exposing account
            # existence or password validity to the caller.
            failed_user = permission_service.get_user_by_username(payload.username)
            if failed_user is not None and failed_user.is_locked:
                return JSONResponse(
                    status_code=423,
                    content={"detail": "Account is locked. Please contact an administrator."},
                )
            return _unauthorized("Invalid username or password.")
        except Exception:
            # Authentication details and request bodies must never enter logs.
            logger.exception("Authentication service failed")
            return JSONResponse(
                status_code=500,
                content={"detail": "Authentication could not be completed."},
            )

        try:
            access_token, refresh_token = session_service.start(
                user.id, client_version, ip
            )
            refresh_expires_at = session_service.get_refresh_expires_at(refresh_token)
        except (InvalidToken, ValueError):
            return _unauthorized("Invalid username or password.")

        return JSONResponse(
            status_code=200,
            content={
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_in": _ACCESS_TOKEN_SECONDS,
                "refresh_expires_at": _utc_iso(refresh_expires_at),
                "user": _user_payload(user),
            },
        )

    @app.post("/api/v1/auth/refresh")
    def refresh(payload: RefreshRequest) -> JSONResponse:
        try:
            access_token, refresh_token = session_service.rotate(payload.refresh_token)
            refresh_expires_at = session_service.get_refresh_expires_at(refresh_token)
        except InvalidToken:
            return _unauthorized("Invalid or expired refresh token.")
        return JSONResponse(
            status_code=200,
            content={
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expires_in": _ACCESS_TOKEN_SECONDS,
                "refresh_expires_at": _utc_iso(refresh_expires_at),
            },
        )

    @app.post("/api/v1/auth/logout")
    def logout(payload: LogoutRequest) -> dict:
        session_service.revoke(payload.refresh_token)
        return {"ok": True}

    @app.post("/api/v1/auth/logout-all")
    def logout_all(user: User = Depends(current_user)) -> dict:
        revoked = session_service.revoke_all_for_user(user.id, "logout_all")
        return {"ok": True, "revoked_sessions": revoked}

    @app.get("/api/v1/auth/me")
    def me(user: User = Depends(current_user)) -> dict:
        # This also proves the dependency bound the request's user context.
        context_user = get_current_user()
        if context_user is None or context_user.id != user.id:
            raise RuntimeError("Current-user context was not bound for this request.")
        return {
            "user": _user_payload(user),
            "permissions": sorted(permission_service.get_user_permissions(user)),
        }

    return app
