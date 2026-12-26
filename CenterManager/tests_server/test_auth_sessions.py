"""Acceptance tests for TECH-103b server authentication sessions."""

from __future__ import annotations

import hashlib
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier

import jwt
import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from centermanager.database.base import Base
import centermanager.models  # noqa: F401 — register User and related tables
from centermanager.models.user import User
from centermanager_server.auth.models import AuthSession
from centermanager_server.auth.session_service import SessionService
from centermanager_server.auth.tokens import (
    InvalidToken,
    issue_access_token,
    verify_access_token,
    verify_access_token_session,
)
from centermanager_server.settings import Settings


def _settings() -> Settings:
    return Settings(
        _env_file=None,
        database_url="postgresql+psycopg://test:test@localhost/test",
        jwt_secret="test-only-secret-with-at-least-32-characters",
    )


@pytest.fixture
def session_factory():
    """Create an isolated PostgreSQL schema for each session-service test."""
    database_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not database_url:
        pytest.fail("CM_SERVER_TEST_DATABASE_URL is required for auth-session tests.")

    schema = "cm_auth_" + uuid.uuid4().hex[:16]
    admin_engine = create_engine(database_url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    engine = create_engine(
        database_url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    try:
        Base.metadata.create_all(engine)
        yield sessionmaker(
            bind=engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
        )
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()


def _create_user(session_factory, *, active: bool = True) -> int:
    with session_factory() as db:
        with db.begin():
            user = User(
                username="auth_" + uuid.uuid4().hex[:12],
                password_hash="not-used-by-session-tests",
                full_name="Auth Session Test",
                is_active=active,
            )
            db.add(user)
            db.flush()
            return user.id


def test_access_tokens_accept_valid_and_reject_expired_bad_signature_and_none() -> None:
    settings = _settings()
    token = issue_access_token(123, settings, family_id="test-family")
    assert verify_access_token(token, settings) == 123

    now = datetime.now(timezone.utc)
    expired = jwt.encode(
        {
            "sub": "123",
            "iat": int((now - timedelta(minutes=20)).timestamp()),
            "exp": int((now - timedelta(minutes=5)).timestamp()),
            "jti": str(uuid.uuid4()),
        },
        settings.jwt_secret.get_secret_value(),
        algorithm="HS256",
    )
    with pytest.raises(InvalidToken):
        verify_access_token(expired, settings)

    with pytest.raises(InvalidToken):
        verify_access_token(
            jwt.encode(
                {"sub": "123", "iat": 1, "exp": 4102444800, "jti": "bad-signature"},
                "different-secret-with-more-than-32-characters",
                algorithm="HS256",
            ),
            settings,
        )

    none_algorithm = jwt.encode(
        {"sub": "123", "iat": 1, "exp": 4102444800, "jti": "none"},
        key=None,
        algorithm="none",
    )
    with pytest.raises(InvalidToken):
        verify_access_token(none_algorithm, settings)


def test_refresh_tokens_are_hashed_rotated_and_reuse_revokes_family(
    session_factory, caplog: pytest.LogCaptureFixture
) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)

    _, original_refresh = service.start(user_id, "1.2.3", "203.0.113.9")
    original_hash = hashlib.sha256(original_refresh.encode("utf-8")).hexdigest()
    with session_factory() as db:
        original = db.scalar(select(AuthSession))
        assert original is not None
        assert original.refresh_token_hash == original_hash
        assert original_refresh not in repr(original)
        original_expires_at = original.expires_at

    _, replacement_refresh = service.rotate(original_refresh)
    replacement_hash = hashlib.sha256(replacement_refresh.encode("utf-8")).hexdigest()
    with session_factory() as db:
        rotated = db.scalar(
            select(AuthSession).where(AuthSession.refresh_token_hash == original_hash)
        )
        replacement = db.scalar(
            select(AuthSession).where(
                AuthSession.refresh_token_hash == replacement_hash
            )
        )
        assert rotated is not None and rotated.revoked_reason == "rotated"
        assert replacement is not None
        assert replacement.family_id == rotated.family_id
        assert replacement.expires_at == original_expires_at

    with pytest.raises(InvalidToken):
        service.rotate(original_refresh)

    with session_factory() as db:
        family = db.scalars(select(AuthSession)).all()
        assert len(family) == 2
        assert all(row.revoked_reason == "reuse_detected" for row in family)
        assert all(row.revoked_at is not None for row in family)

    assert original_refresh not in caplog.text


def test_multiple_rotations_keep_the_login_family_absolute_expiry(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    _, original_refresh = service.start(user_id)

    with session_factory() as db:
        original = db.scalar(select(AuthSession))
        assert original is not None
        family_id = original.family_id
        absolute_expires_at = original.expires_at

    _, first_replacement = service.rotate(original_refresh)
    _, second_replacement = service.rotate(first_replacement)

    second_hash = hashlib.sha256(second_replacement.encode("utf-8")).hexdigest()
    with session_factory() as db:
        family = db.scalars(
            select(AuthSession)
            .where(AuthSession.family_id == family_id)
            .order_by(AuthSession.created_at)
        ).all()
        assert len(family) == 3
        assert all(row.expires_at == absolute_expires_at for row in family)
        current = db.scalar(
            select(AuthSession).where(AuthSession.refresh_token_hash == second_hash)
        )
        assert current is not None
        assert current.revoked_at is None


def test_expired_refresh_session_is_revoked_and_cannot_rotate(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    _, refresh = service.start(user_id)

    with session_factory() as db:
        with db.begin():
            record = db.scalar(select(AuthSession))
            assert record is not None
            record.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)

    with pytest.raises(InvalidToken, match="expired"):
        service.rotate(refresh)

    with session_factory() as db:
        record = db.scalar(select(AuthSession))
        assert record is not None
        assert record.revoked_reason == "expired"
        assert record.revoked_at is not None


def test_inactive_user_cannot_rotate_and_session_is_revoked(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    _, refresh = service.start(user_id)

    with session_factory() as db:
        with db.begin():
            user = db.get(User, user_id)
            assert user is not None
            user.is_active = False

    with pytest.raises(InvalidToken):
        service.rotate(refresh)

    with session_factory() as db:
        record = db.scalar(select(AuthSession))
        assert record is not None
        assert record.revoked_at is not None
        assert record.revoked_reason == "user_inactive"


def test_temporary_login_lockout_does_not_revoke_existing_session(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    _, refresh = service.start(user_id)

    with session_factory() as db:
        with db.begin():
            user = db.get(User, user_id)
            assert user is not None
            user.locked_until = datetime.now() + timedelta(minutes=15)

    _, replacement = service.rotate(refresh)
    assert replacement
    with session_factory() as db:
        records = db.scalars(select(AuthSession)).all()
        assert len(records) == 2
        assert records[0].revoked_reason == "rotated"
        assert records[1].revoked_at is None


def test_revoke_one_and_revoke_all_for_user(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    _, first_refresh = service.start(user_id)
    _, second_refresh = service.start(user_id)

    service.revoke(first_refresh)
    assert service.revoke_all_for_user(user_id, "password_changed") == 1

    with session_factory() as db:
        records = db.scalars(select(AuthSession)).all()
        assert len(records) == 2
        reasons = {record.revoked_reason for record in records}
        assert reasons == {"logout", "password_changed"}
        assert all(record.revoked_at is not None for record in records)


def test_two_concurrent_rotations_of_same_refresh_have_one_success(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    _, refresh = service.start(user_id)
    barrier = Barrier(2)

    def rotate_once():
        barrier.wait(timeout=10)
        try:
            return service.rotate(refresh)
        except InvalidToken:
            return None

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: rotate_once(), range(2)))

    assert sum(result is not None for result in results) == 1
    with session_factory() as db:
        family = db.scalars(select(AuthSession)).all()
        assert len(family) == 2
        assert all(row.revoked_reason == "reuse_detected" for row in family)

def test_access_token_sid_is_bound_to_family_and_revocation_state(session_factory) -> None:
    service = SessionService(session_factory, _settings())
    user_id = _create_user(session_factory)
    access_token, refresh = service.start(user_id)

    token_user_id, family_id = verify_access_token_session(access_token, _settings())
    assert token_user_id == user_id
    assert service.is_family_active(user_id, family_id)

    assert service.revoke_all_for_user(user_id, "password_changed") == 1
    assert not service.is_family_active(user_id, family_id)
    with pytest.raises(InvalidToken):
        service.rotate(refresh)

