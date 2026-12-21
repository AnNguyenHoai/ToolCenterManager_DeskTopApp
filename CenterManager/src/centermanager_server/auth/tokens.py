"""JWT access-token and opaque refresh-token helpers."""

from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

import jwt

if TYPE_CHECKING:
    from centermanager_server.settings import Settings


class InvalidToken(ValueError):
    """Raised when an access or refresh token is invalid."""


_ACCESS_TOKEN_LIFETIME = timedelta(minutes=15)


def issue_access_token(user_id: int, settings: Settings) -> str:
    """Issue a 15-minute HS256 access token for a positive user ID."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("user_id must be a positive integer")

    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int((now + _ACCESS_TOKEN_LIFETIME).timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(
        claims,
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )


def verify_access_token(token: str, settings: Settings) -> int:
    """Verify an HS256 token and return its positive integer subject."""
    if not isinstance(token, str) or not token:
        raise InvalidToken("Invalid access token")

    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "iat", "exp", "jti"]},
        )
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject.isdecimal():
            raise InvalidToken("Invalid access token")
        user_id = int(subject)
        if user_id <= 0 or not isinstance(claims["jti"], str) or not claims["jti"]:
            raise InvalidToken("Invalid access token")
        return user_id
    except InvalidToken:
        raise
    except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise InvalidToken("Invalid access token") from exc


def new_refresh_token() -> str:
    """Return a cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(32)
