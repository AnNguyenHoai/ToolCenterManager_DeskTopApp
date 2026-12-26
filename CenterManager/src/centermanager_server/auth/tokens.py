"""JWT access-token and opaque refresh-token helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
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


def issue_access_token(user_id: int, settings: Settings, family_id: str) -> str:
    """Issue a 15-minute HS256 access token bound to a refresh-token family."""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id <= 0:
        raise ValueError("user_id must be a positive integer")

    if not isinstance(family_id, str) or not family_id:
        raise ValueError("family_id must be a non-empty string")
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "sid": family_id,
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
    user_id, _family_id = verify_access_token_session(token, settings)
    return user_id


def verify_access_token_session(token: str, settings: Settings) -> tuple[int, str]:
    """Verify an access token and return its user and session-family IDs."""
    if not isinstance(token, str) or not token:
        raise InvalidToken("Invalid access token")
    try:
        claims: dict[str, Any] = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "sid", "iat", "exp", "jti"]},
        )
        subject, family_id = claims["sub"], claims["sid"]
        if not isinstance(subject, str) or not subject.isdecimal():
            raise InvalidToken("Invalid access token")
        user_id = int(subject)
        if user_id <= 0 or not isinstance(family_id, str) or not family_id:
            raise InvalidToken("Invalid access token")
        return user_id, family_id
    except InvalidToken:
        raise
    except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError) as exc:
        raise InvalidToken("Invalid access token") from exc


def new_refresh_token() -> str:
    """Return a cryptographically random opaque refresh token."""
    return secrets.token_urlsafe(32)


def successor_refresh_token(token: str, settings: Settings) -> str:
    """Return the refresh token that replaces ``token``, the same one on every call.

    The server keeps only hashes, so it could not repeat a random successor to a
    client whose answer was lost. Without the server's secret nobody can compute it.
    """
    digest = hmac.new(
        settings.jwt_secret.get_secret_value().encode("utf-8"),
        # No JWT is signed over a text with a colon, so the two uses never meet.
        b"refresh-token-successor:" + token.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
