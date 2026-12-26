"""Persistent refresh-session lifecycle and reuse detection."""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from typing import Callable, Sequence

from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from centermanager.models.user import User
from centermanager_server.auth.models import AuthSession
from centermanager_server.auth.tokens import (
    InvalidToken,
    issue_access_token,
    new_refresh_token,
    successor_refresh_token,
)
from centermanager_server.settings import Settings

_REFRESH_LIFETIME = timedelta(hours=12)
# How long a replaced token still gets its answer again. The client gives up on an
# answer after 15 seconds and asks again at most 30 seconds later (BUG-018).
_RESEND_PERIOD = timedelta(seconds=60)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _hash_refresh_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _user_invalid_reason(user: User | None) -> str | None:
    if user is None or not user.is_active:
        return "user_inactive"
    if user.is_locked:
        return "user_locked"
    return None


def _locked_user(db: Session, user_id: int | None) -> User | None:
    """Read the account and keep it unchanged until this transaction ends.

    A session is then either revoked together with the account's change, or it
    starts from the new state; it never slips past the revocation.
    """
    if user_id is None:
        return None
    return db.get(User, user_id, with_for_update={"read": True, "of": User})


class SessionService:
    """Create, rotate and revoke refresh-token sessions.

    Each public operation owns its SQLAlchemy transaction. The injected
    sessionmaker keeps this service independent of FastAPI and HTTP concerns.
    """

    def __init__(self, session_factory: sessionmaker, settings: Settings) -> None:
        self._session_factory: Callable[[], Session] = session_factory
        self._settings = settings

    def start(
        self,
        user_id: int,
        client_version: str | None = None,
        ip: str | None = None,
        *,
        password_hash: str | None = None,
    ) -> tuple[str, str]:
        """Start a refresh-token family with an absolute 12-hour lifetime.

        ``password_hash`` is the one the sign-in was checked against: if it was
        replaced in the meantime, the old password must not open a session.
        """
        if client_version is not None and len(client_version) > 32:
            raise ValueError("client_version must be at most 32 characters")
        if ip is not None and len(ip) > 45:
            raise ValueError("ip must be at most 45 characters")

        refresh_token = new_refresh_token()
        family_id = str(uuid.uuid4())
        now = _utcnow()
        with self._session_factory() as db:
            with db.begin():
                user = _locked_user(db, user_id)
                if _user_invalid_reason(user) is not None or (
                    password_hash is not None and user.password_hash != password_hash
                ):
                    raise InvalidToken("User is not allowed to start a session")
                db.add(
                    AuthSession(
                        user_id=user_id,
                        refresh_token_hash=_hash_refresh_token(refresh_token),
                        family_id=family_id,
                        created_at=now,
                        last_used_at=now,
                        expires_at=now + _REFRESH_LIFETIME,
                        client_version=client_version,
                        ip_address=ip,
                    )
                )
        return issue_access_token(
            user_id, self._settings, family_id=family_id
        ), refresh_token

    def rotate(self, refresh: str) -> tuple[str, str]:
        """Rotate within the original family lifetime; never extend its expiry.

        A client that lost the answer sends the same token again and gets the same
        replacement, so there is one chain even if both requests run at once. Any
        other use of a rotated token revokes the whole family.
        """
        if not isinstance(refresh, str) or not refresh:
            raise InvalidToken("Invalid refresh token")

        access_token: str | None = None
        replacement_token = successor_refresh_token(refresh, self._settings)
        failure: str | None = None
        now = _utcnow()
        token_hash = _hash_refresh_token(refresh)

        with self._session_factory() as db:
            with db.begin():
                # The account first, as when it is locked, reset or deleted.
                user = _locked_user(db, db.scalar(
                    select(AuthSession.user_id)
                    .where(AuthSession.refresh_token_hash == token_hash)
                ))
                current = db.scalar(
                    select(AuthSession)
                    .where(AuthSession.refresh_token_hash == token_hash)
                    .with_for_update()
                )
                if current is None:
                    failure = "Invalid refresh token"
                elif self._answer_may_be_lost(db, current, replacement_token, now):
                    if user is None or not user.is_active:
                        failure = "User is not allowed to refresh this session"
                    else:
                        access_token = issue_access_token(
                            current.user_id,
                            self._settings,
                            family_id=current.family_id,
                        )
                elif current.revoked_at is not None:
                    if current.revoked_reason == "rotated":
                        db.execute(
                            update(AuthSession)
                            .where(AuthSession.family_id == current.family_id)
                            .values(
                                revoked_at=now,
                                revoked_reason="reuse_detected",
                            )
                        )
                    failure = "Refresh token has already been revoked"
                elif current.expires_at <= now:
                    current.revoked_at = now
                    current.revoked_reason = "expired"
                    failure = "Refresh token has expired"
                else:
                    # Temporary failed-login lockout must not revoke an
                    # existing family: otherwise an attacker can force logout
                    # by deliberately submitting bad passwords.
                    if user is None or not user.is_active:
                        current.revoked_at = now
                        current.revoked_reason = "user_inactive"
                        failure = "User is not allowed to refresh this session"
                    else:
                        current.last_used_at = now
                        current.revoked_at = now
                        current.revoked_reason = "rotated"
                        db.add(
                            AuthSession(
                                user_id=current.user_id,
                                refresh_token_hash=_hash_refresh_token(
                                    replacement_token
                                ),
                                family_id=current.family_id,
                                created_at=now,
                                last_used_at=now,
                                expires_at=current.expires_at,
                                client_version=current.client_version,
                                ip_address=current.ip_address,
                            )
                        )
                        access_token = issue_access_token(
                            current.user_id,
                            self._settings,
                            family_id=current.family_id,
                        )

        if failure is not None:
            raise InvalidToken(failure)
        assert access_token is not None
        return access_token, replacement_token

    @staticmethod
    def _answer_may_be_lost(
        db: Session, rotated: AuthSession, replacement_token: str, now: datetime
    ) -> bool:
        """Whether ``rotated`` was replaced just now and its replacement never was.

        Once the replacement was itself replaced its owner has it, so whoever still
        sends the old token is somebody else.
        """
        if rotated.revoked_reason != "rotated" or now - rotated.revoked_at > _RESEND_PERIOD:
            return False
        return db.scalar(
            select(AuthSession.id).where(
                AuthSession.refresh_token_hash == _hash_refresh_token(replacement_token),
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        ) is not None

    def get_refresh_expires_at(self, refresh: str) -> datetime:
        """Return the persisted absolute expiry for a refresh token."""
        if not isinstance(refresh, str) or not refresh:
            raise InvalidToken("Invalid refresh token")
        with self._session_factory() as db:
            expires_at = db.scalar(
                select(AuthSession.expires_at).where(
                    AuthSession.refresh_token_hash == _hash_refresh_token(refresh),
                    AuthSession.revoked_at.is_(None),
                )
            )
        if expires_at is None:
            raise InvalidToken("Invalid refresh token")
        return expires_at

    def revoke(self, refresh: str) -> None:
        """End the sign-in of this token without treating logout as token reuse.

        The client may hold a token whose replacement it never received; that one
        must not outlive the sign-in.
        """
        if not isinstance(refresh, str) or not refresh:
            return
        now = _utcnow()
        with self._session_factory() as db:
            with db.begin():
                family_id = db.scalar(
                    select(AuthSession.family_id)
                    .where(
                        AuthSession.refresh_token_hash == _hash_refresh_token(refresh)
                    )
                    # A renewal of this token ends first, so its new row is seen below.
                    .with_for_update()
                )
                db.execute(
                    update(AuthSession)
                    .where(
                        AuthSession.family_id == family_id,
                        AuthSession.revoked_at.is_(None),
                    )
                    .values(revoked_at=now, revoked_reason="logout")
                )

    def revoke_all_for_users_in_session(
        self, db: Session, user_ids: Sequence[int], reason: str
    ) -> int:
        """Revoke active sessions using the caller's transaction; never commits."""
        if not isinstance(reason, str) or not reason or len(reason) > 40:
            raise ValueError("reason must contain 1 to 40 characters")
        ids = tuple(dict.fromkeys(user_ids))
        if not ids:
            return 0
        result = db.execute(
            update(AuthSession)
            .where(
                AuthSession.user_id.in_(ids),
                AuthSession.revoked_at.is_(None),
            )
            .values(revoked_at=_utcnow(), revoked_reason=reason)
        )
        return int(result.rowcount or 0)

    def revoke_all_for_user(self, user_id: int, reason: str) -> int:
        """Compatibility wrapper that owns a transaction for one user."""
        with self._session_factory() as db:
            with db.begin():
                return self.revoke_all_for_users_in_session(db, (user_id,), reason)

    def is_family_active(self, user_id: int, family_id: str) -> bool:
        """Return whether a token family still has an unrevoked refresh session."""
        with self._session_factory() as db:
            return db.scalar(
                select(AuthSession.id).where(
                    AuthSession.user_id == user_id,
                    AuthSession.family_id == family_id,
                    AuthSession.revoked_at.is_(None),
                    AuthSession.expires_at > _utcnow(),
                ).limit(1)
            ) is not None
