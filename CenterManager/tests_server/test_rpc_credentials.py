"""BUG-009: no RPC answer carries a stored credential.

Every allowlisted method is scanned, so a new method is covered as soon as it
has the parity or write case that the other test modules demand.
"""

from __future__ import annotations

import importlib
import pkgutil

import pytest
from sqlalchemy import select

import centermanager.models
from centermanager.database.base import Base, is_credential
from centermanager.models.user import User
from centermanager.security.password import verify_password
from centermanager_server.auth.models import AuthSession
from test_rpc_reads import PARITY_CASES, PASSWORD
from test_rpc_writes import (  # noqa: F401  (env and write_env are fixtures)
    ALLOWED_ROLES,
    DOMAIN_ERRORS,
    ROLES,
    WRITE_CASES,
    env,
    write_env,
)

CREDENTIAL_KEYS = ("password_hash", "refresh_token_hash")
CREDENTIAL_WORDS = ("password", "hash", "secret", "token")
# Named like a credential, but safe to send.
NOT_CREDENTIALS = {
    "User.force_password_change",  # a flag
    "ReportCache.data_hash",  # digest of the report's input data
}


def _stored_credentials(env) -> set[str]:
    with env.factory() as db:
        return {
            *db.scalars(select(User.password_hash)),
            *db.scalars(select(AuthSession.refresh_token_hash)),
        }


def _leaks(text: str, stored: set[str]) -> set[str]:
    return {item for item in (*CREDENTIAL_KEYS, *stored) if item in text}


def _call_and_scan(env, role: str, name: str, args, kwargs):
    before = _stored_credentials(env)
    assert before
    response = env.rpc(role, name, *args, **kwargs)
    # A password reset stores a new hash during the call.
    assert _leaks(response.text, before | _stored_credentials(env)) == set()
    return response


# --- Scan ---------------------------------------------------------------------


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", sorted(PARITY_CASES))
def test_no_read_returns_a_credential(env, name: str, role: str) -> None:
    args, kwargs = PARITY_CASES[name](env.ids)
    response = _call_and_scan(env, role, name, args, kwargs)
    assert response.status_code in ((200,) if role == "admin" else (200, 403)), response.text


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", sorted(WRITE_CASES))
def test_no_write_returns_a_credential(env, name: str, role: str) -> None:
    args, kwargs = WRITE_CASES[name](env.ids)
    response = _call_and_scan(env, role, name, args, kwargs)
    assert response.status_code == (200 if role in ALLOWED_ROLES[name] else 403), response.text


@pytest.mark.parametrize("role", ROLES)
def test_no_error_returns_a_credential(env, role: str) -> None:
    env.ids.full_class = env.ids.target_class
    for name, case, _status, _error in DOMAIN_ERRORS:
        args, kwargs = case(env.ids)
        _call_and_scan(env, role, name, args, kwargs)


# --- The three methods that returned the hash ---------------------------------


@pytest.mark.parametrize(("name", "arguments", "field", "expected"), [
    ("PermissionService.update_user", {"full_name": "Renamed"}, "full_name", "Renamed"),
    ("PermissionService.update_user_role", {"role_name": "teacher"}, "role_id", None),
    ("PermissionService.set_user_active", {"active": False}, "is_active", False),
])
def test_user_edits_are_saved_and_keep_the_password(env, name, arguments, field, expected) -> None:
    with env.factory() as db:
        before = db.get(User, env.ids.target_user)
        if field == "role_id":
            expected = db.scalars(select(User.role_id).where(User.username == "teacher")).one()
    assert getattr(before, field) != expected

    returned = env.result("admin", name, env.ids.target_user, **arguments)

    with env.factory() as db:
        stored = db.get(User, env.ids.target_user)
    assert getattr(returned, field) == getattr(stored, field) == expected
    assert stored.password_hash == before.password_hash
    assert verify_password(PASSWORD, stored.password_hash)[0]


# --- Guard for new columns ----------------------------------------------------


def test_every_column_named_like_a_credential_is_marked() -> None:
    """Mark a new one with info=CREDENTIAL, or list it in NOT_CREDENTIALS."""
    for module in pkgutil.iter_modules(centermanager.models.__path__):
        importlib.import_module(f"centermanager.models.{module.name}")
    suspicious, marked = set(), set()
    for mapper in Base.registry.mappers:
        for prop in mapper.column_attrs:
            label = f"{mapper.class_.__name__}.{prop.key}"
            names = (prop.key, *(column.name for column in prop.columns))
            if any(word in name.lower() for name in names for word in CREDENTIAL_WORDS):
                suspicious.add(label)
            if is_credential(prop):
                marked.add(label)
    assert {"User.password_hash", "AuthSession.refresh_token_hash"} <= marked
    assert suspicious - marked == NOT_CREDENTIALS
