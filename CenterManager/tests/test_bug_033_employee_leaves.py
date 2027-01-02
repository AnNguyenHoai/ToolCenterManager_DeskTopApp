"""BUG-033 in the local app: whoever is saved as no longer employed cannot sign in."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402
from sqlalchemy import event, select  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402

from centermanager.core.current_user import CurrentUserContext  # noqa: E402
from centermanager.database.base import Base  # noqa: E402
from centermanager.database.engine import create_engine_for_path  # noqa: E402
from centermanager.models import Employee, Permission, Role, User  # noqa: E402
from centermanager.models.audit_log import AuditLog  # noqa: E402
from centermanager.security.password import hash_password  # noqa: E402
from centermanager.services.employee_document_service import EmployeeDocumentService  # noqa: E402
from centermanager.services.employee_schedule_service import EmployeeScheduleService  # noqa: E402
from centermanager.services.employee_service import (  # noqa: E402
    EmployeeService,
    EmployeeValidationError,
)
from centermanager.services.employee_working_time_service import (  # noqa: E402
    EmployeeWorkingTimeService,
)
from centermanager.services.permission_service import (  # noqa: E402
    AuthenticationError,
    PermissionService,
)
from centermanager.ui.employee_workspace.employee_workspace_shell import (  # noqa: E402
    LazyEmployeeProfileDialog,
)

PASSWORD = "Synthetic-1"
CAPABILITIES = (
    "employee.view.all", "employee.create", "employee.update", "schedule.view.all",
    "working_time.view.all",
)


@pytest.fixture
def local(tmp_path):
    engine = create_engine_for_path(tmp_path / "leaves.db")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory.begin() as db:
        granted = [
            Permission(name=name, description=name, category="employee") for name in CAPABILITIES
        ]
        password = hash_password(PASSWORD)
        for name, permissions in (("admin", granted), ("manager", granted), ("teacher", [])):
            role = Role(name=name, display_name=name, is_system=True, permissions=permissions)
            db.add(User(
                username=name, password_hash=password, full_name=f"User {name}", role=role,
                is_active=True, force_password_change=False, login_attempts=0,
            ))
    permissions = PermissionService(factory)
    service = EmployeeService(factory, permission_service=permissions)
    manager = permissions.get_user(permissions.get_user_by_username("manager").id)
    with CurrentUserContext(manager):
        employee = service.create_employee(
            "Employee Teacher", user_id=permissions.get_user_by_username("teacher").id
        )
        yield SimpleNamespace(
            factory=factory, permissions=permissions, service=service, manager=manager,
            employee=employee, files=tmp_path,
        )
    engine.dispose()


def _account(local, username: str = "teacher") -> User:
    return local.permissions.get_user_by_username(username)


def _status(local) -> str:
    return local.service.get_employee(local.employee.id).employment_status


@pytest.mark.parametrize("leave", [
    lambda service, key: service.update_employee(key, employment_status="TERMINATED"),
    lambda service, key: service.update_status(key, "TERMINATED"),
], ids=["profile", "status"])
def test_the_account_is_locked_with_the_status(local, leave) -> None:
    assert local.permissions.authenticate_user("teacher", PASSWORD).username == "teacher"
    leave(local.service, local.employee.id)

    assert _status(local) == "TERMINATED"
    assert _account(local).is_active is False
    with pytest.raises(AuthenticationError):
        local.permissions.authenticate_user("teacher", PASSWORD)
    with local.factory() as db:
        log = db.scalars(select(AuditLog).where(AuditLog.action == "USER_DEACTIVATED")).one()
    assert (log.actor_name, log.target_name) == ("manager", "teacher")


def test_status_and_account_are_saved_in_one_transaction(local) -> None:
    commits = []
    event.listen(local.factory, "after_commit", lambda _session: commits.append(1))
    local.service.update_employee(local.employee.id, employment_status="TERMINATED")
    assert len(commits) == 1


def test_a_failed_save_locks_nothing(local, monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr("centermanager.services.employee_service.record_for_active_write", fail)
    with pytest.raises(RuntimeError):
        local.service.update_employee(local.employee.id, employment_status="TERMINATED")
    assert _status(local) == "ACTIVE" and _account(local).is_active is True


def test_coming_back_does_not_unlock(local) -> None:
    local.service.update_employee(local.employee.id, employment_status="TERMINATED")
    local.service.update_employee(local.employee.id, employment_status="ACTIVE")
    assert _status(local) == "ACTIVE" and _account(local).is_active is False


def test_a_new_profile_of_somebody_who_has_left_is_locked_too(local) -> None:
    with local.factory.begin() as db:
        teacher = db.query(Role).filter(Role.name == "teacher").one()
        db.add(User(username="former", password_hash="x", full_name="Former", role_id=teacher.id,
                    is_active=True, force_password_change=False, login_attempts=0))
    local.service.create_employee(
        "Former", user_id=_account(local, "former").id, employment_status="TERMINATED"
    )
    local.service.create_employee_with_account(
        "Former Two", "former2", "teacher", employment_status="TERMINATED"
    )
    assert _account(local, "former").is_active is False
    assert _account(local, "former2").is_active is False
    assert _account(local).is_active is True


def test_the_last_administrator_and_the_own_account_are_refused(local) -> None:
    with local.factory.begin() as db:
        admin = db.query(Role).filter(Role.name == "admin").one()
        db.query(User).filter(User.username == "admin").one().is_active = False
        db.get(User, local.employee.user_id).role_id = admin.id
    with pytest.raises(EmployeeValidationError, match="quản trị viên cuối cùng"):
        local.service.update_employee(local.employee.id, employment_status="TERMINATED")
    assert _status(local) == "ACTIVE" and _account(local).is_active is True

    own = local.service.create_employee("Manager", user_id=local.manager.id)
    with pytest.raises(EmployeeValidationError, match="chính mình"):
        local.service.update_employee(own.id, employment_status="TERMINATED")
    assert _account(local, "manager").is_active is True


# --- The form -----------------------------------------------------------------------


@pytest.fixture
def form(local, monkeypatch):
    """The profile form, and the questions it asks; ``form.answer`` is the reply."""
    app = QApplication.instance() or QApplication([])
    schedules = EmployeeScheduleService(local.factory)
    dialog = LazyEmployeeProfileDialog(
        local.service, EmployeeDocumentService(local.factory, local.files), schedules,
        EmployeeWorkingTimeService(local.factory, schedules),
        local.service.get_employee(local.employee.id), embedded=True,
    )
    asked = []
    state = SimpleNamespace(
        dialog=dialog, asked=asked, answer=QMessageBox.StandardButton.Yes
    )

    def question(_parent, _title, text, _buttons, default):
        assert default == QMessageBox.StandardButton.No
        asked.append(text)
        return state.answer

    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    yield state
    dialog.deleteLater()
    app.processEvents()


def test_the_form_says_what_happens_to_the_account_and_waits_for_yes(local, form) -> None:
    form.dialog.status.setCurrentText("Đã nghỉ việc")
    form.answer = QMessageBox.StandardButton.No
    form.dialog.save()
    assert _status(local) == "ACTIVE" and _account(local).is_active is True
    assert form.dialog.status.currentData() == "TERMINATED", "what was entered stays"

    form.answer = QMessageBox.StandardButton.Yes
    form.dialog.save()
    assert _status(local) == "TERMINATED" and _account(local).is_active is False
    assert len(form.asked) == 2
    for part in ("Employee Teacher", "“teacher”", "bị khóa", "chuyển lại đang làm"):
        assert part in form.asked[0]

    # The account is locked by now, so there is nothing more to ask.
    form.dialog.phone.setText("0900000009")
    form.dialog.save()
    assert len(form.asked) == 2


def test_the_form_asks_nothing_for_another_status(local, form) -> None:
    form.dialog.status.setCurrentText("Đang nghỉ phép")
    form.dialog.save()
    assert _status(local) == "ON_LEAVE" and _account(local).is_active is True
    assert form.asked == []
