"""Issue #127 (BUG-040, D-024) over real RPC: a former student is enrolled again by the management."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from centermanager.models.enrollment import Enrollment
from centermanager.repositories.enrollment_repository import EnrollmentRepository
from centermanager.services.permission_service import PermissionDeniedError
from centermanager.wire import decode_exception
from test_concurrent_finance import _waiting_call
from test_enrollment_manage import CUSTOM, _custom_role
from test_rpc_writes import ROLES, STUDENT_STAFF, env, write_env  # noqa: F401

ENTRANCES = {
    "EnrollmentService.enroll": lambda student, class_id: (student, class_id),
    "ClassService.enroll_student": lambda student, class_id: (class_id, student),
}
ALLOWED = {"admin", "manager"}


def _enroll(env, username: str, name: str, student: int, class_id: int):  # noqa: F811
    return env.rpc(username, name, *ENTRANCES[name](student, class_id))


def _statuses(env, student: int, class_id: int) -> list[str]:  # noqa: F811
    with env.remote.factory() as db:
        return list(db.scalars(select(Enrollment.status).where(
            Enrollment.student_id == student, Enrollment.class_id == class_id
        ).order_by(Enrollment.id)))


def _assert_left_to_the_manager(response) -> None:
    assert response.status_code == 403, response.text
    error = decode_exception(response.json()["error"])
    assert type(error) is PermissionDeniedError
    assert "nhờ quản lý" in str(error) and "enrollment.manage" not in response.text


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("name", ENTRANCES)
def test_only_the_management_enrolls_a_former_student(env, name, role) -> None:  # noqa: F811
    ids, before = env.ids, env.remote.fingerprint()
    response = _enroll(env, role, name, ids.withdrawn, ids.class_)
    if role in ALLOWED:
        assert response.status_code == 200, response.text
        assert _statuses(env, ids.withdrawn, ids.class_) == ["WITHDRAWN", "ACTIVE"]
        return
    if role in STUDENT_STAFF:
        _assert_left_to_the_manager(response)
    assert response.status_code == 403
    assert env.remote.fingerprint() == before


@pytest.mark.parametrize("name", ENTRANCES)
def test_a_custom_role_needs_the_permission(env, name) -> None:  # noqa: F811
    ids = env.ids
    _custom_role(env, "student.view", "class.view", "student.update")
    before = env.remote.fingerprint()
    _assert_left_to_the_manager(_enroll(env, CUSTOM, name, ids.withdrawn, ids.class_))
    assert env.remote.fingerprint() == before
    # The same role still enrolls the student in another class.
    assert _enroll(env, CUSTOM, name, ids.withdrawn, ids.target_class).status_code == 200


@pytest.mark.parametrize("name", ENTRANCES)
def test_a_custom_role_with_the_permission_may(env, name) -> None:  # noqa: F811
    _custom_role(env, "student.view", "class.view", "student.update", "enrollment.manage")
    response = _enroll(env, CUSTOM, name, env.ids.withdrawn, env.ids.class_)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("change", [
    {"status": "COMPLETED"}, {"reconciled_into_enrollment_id": "enrollment"},
], ids=["completed", "merged duplicate"])
@pytest.mark.parametrize("name", ENTRANCES)
def test_reception_enrolls_again_where_nobody_withdrew(env, name, change) -> None:  # noqa: F811
    ids = env.ids
    with env.remote.factory.begin() as db:
        row = db.get(Enrollment, ids.withdrawn_enrollment)
        for column, value in change.items():
            setattr(row, column, getattr(ids, value, value))
    response = _enroll(env, "reception", name, ids.withdrawn, ids.class_)
    assert response.status_code == 200, response.text


@pytest.mark.parametrize("name", ENTRANCES)
def test_a_withdrawal_at_the_same_moment_is_seen(env, name) -> None:  # noqa: F811
    """The check runs behind the lock, on what the other user has saved by then."""
    ids = env.ids
    env.token("reception")
    with env.remote.factory() as other_user:
        EnrollmentRepository(other_user).lock_scope(
            student_id=ids.student, class_ids=[ids.class_]
        )
        call = lambda: _enroll(env, "reception", name, ids.student, ids.class_)  # noqa: E731
        with _waiting_call(other_user, call) as (_pid, answers):
            row = other_user.get(Enrollment, ids.enrollment)
            row.status, row.withdrawn_from_session = "WITHDRAWN", 4
            other_user.commit()
    _assert_left_to_the_manager(answers[0])
    assert _statuses(env, ids.student, ids.class_) == ["WITHDRAWN"]
