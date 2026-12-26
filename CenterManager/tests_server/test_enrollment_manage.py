"""Issue #98 (D-024): enrollment.manage over real RPC, and its PostgreSQL migration.

The table of the seeded roles is ALLOWED_ROLES in test_rpc_writes.py.
"""

from __future__ import annotations

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

import enrollment_grants as rows
from centermanager.models.permission import Permission
from centermanager.models.role import Role
from centermanager.models.user import User
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import decode_exception
from test_postgres_migrations import ROOT, _empty_database
from test_rpc_reads import PARITY_CASES
from test_rpc_writes import ALLOWED_ROLES, ROLES, WRITE_CASES, env, write_env  # noqa: F401

PREVIEW = "ClassService.preview_restore_student"
COMMANDS = (
    "ClassService.restore_student", "EnrollmentService.freeze", "EnrollmentService.resume",
    "EnrollmentService.restore", "EnrollmentTransferService.transfer",
)
CUSTOM = "no_reads"  # signed in before the snapshot, so its token stays valid


def _custom_role(env, *permissions: str) -> None:  # noqa: F811
    with env.remote.factory.begin() as db:
        granted = db.scalars(select(Permission).where(Permission.name.in_(permissions))).all()
        assert len(granted) == len(permissions)
        role = Role(name="helper", display_name="Helper", permissions=list(granted))
        db.add(role)
        db.flush()
        db.scalars(select(User).where(User.username == CUSTOM)).unique().one().role_id = role.id


def _assert_refused(response) -> None:
    assert response.status_code == 403, response.text
    assert isinstance(decode_exception(response.json()["error"]), PermissionDeniedError)


@pytest.mark.parametrize("name", COMMANDS)
def test_student_update_alone_is_not_enough(env, name) -> None:  # noqa: F811
    _custom_role(env, "student.view", "class.view", "student.update")
    before = env.remote.fingerprint()
    args, kwargs = env.write_case(name)
    _assert_refused(env.rpc(CUSTOM, name, *args, **kwargs))
    assert env.remote.fingerprint() == before


@pytest.mark.parametrize("name", COMMANDS)
def test_a_custom_role_with_the_permission_may(env, name) -> None:  # noqa: F811
    _custom_role(env, "student.view", "class.view", "enrollment.manage")
    before = env.remote.fingerprint()
    args, kwargs = env.write_case(name)
    response = env.rpc(CUSTOM, name, *args, **kwargs)
    assert response.status_code == 200, response.text
    assert env.remote.fingerprint() != before


@pytest.mark.parametrize("role", ROLES)
def test_the_preview_follows_the_restore(env, role) -> None:  # noqa: F811
    args, kwargs = PARITY_CASES[PREVIEW](env.ids)
    response = env.rpc(role, PREVIEW, *args, **kwargs)
    if role in ALLOWED_ROLES["ClassService.restore_student"]:
        assert response.status_code == 200, response.text
    else:
        _assert_refused(response)


def test_the_commands_are_those_of_the_decision() -> None:
    assert set(COMMANDS) <= set(WRITE_CASES)
    assert all(ALLOWED_ROLES[name] == {"admin", "manager"} for name in COMMANDS)


# --- The migration --------------------------------------------------------------------------

OLD, NEW = "bug036_credit_reversal", "feat010_enrollment_manage"


def test_the_migration_grants_it_to_the_management_only(monkeypatch) -> None:
    config = Config(str(ROOT / "alembic_server.ini"))
    with _empty_database(monkeypatch) as engine:
        command.upgrade(config, OLD)
        with engine.begin() as connection:
            rows.store(connection)
        command.upgrade(config, "head")
        with engine.begin() as connection:
            assert rows.grants(connection) == rows.NEW
            assert rows.described(connection) == [("enrollment.manage permission", "enrollment")]
            rows.grant(connection, "helper", rows.NAME)

        # The revision is applied to rows that it has already written.
        command.stamp(config, OLD)
        command.upgrade(config, NEW)
        with engine.connect() as connection:
            assert rows.grants(connection) == sorted([*rows.NEW, ("helper", rows.NAME)])
            assert len(rows.described(connection)) == 1

        command.downgrade(config, OLD)
        with engine.connect() as connection:
            assert rows.grants(connection) == rows.OLD
            assert rows.described(connection) == []


def test_a_new_database_stays_empty_for_the_data_migration(monkeypatch) -> None:
    with _empty_database(monkeypatch) as engine:
        command.upgrade(Config(str(ROOT / "alembic_server.ini")), "head")
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM permissions")).scalar_one() == 0
