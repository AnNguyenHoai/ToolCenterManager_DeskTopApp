"""TECH-106b: every method that can commit is declared, and authorized, as a write."""

from __future__ import annotations

import ast
import importlib
import inspect
import re
import textwrap
from pathlib import Path

import pytest
from sqlalchemy.orm import sessionmaker

from centermanager.core.capabilities import Capability
from centermanager.models.user import User
from centermanager_server.composition import build_auth_services, build_rpc_services
from centermanager_server.rpc.arguments import SERVER_OWNED_PARAMETERS
from centermanager_server.rpc.registry import RPC_METHODS, Requires, ServiceEnforced
from centermanager_server.settings import Settings
import staff_cases

# Methods of the composed services that can commit but are not callable remotely.
# A new write method must be added either here or to RPC_METHODS.
NOT_REMOTE = {
    # BUG-007
    "SessionService.delete_session",
    # Uploads have an endpoint of their own: see test_files.py
    "StudentService.set_profile_image",
    "StudentDocumentService.upload_document",
    "TeacherDocumentService.upload_document",
    "EmployeeDocumentService.upload",
    "FinanceAttachmentService.add_attachment",
    # Takes a file path; the client reads the file and calls import_rows (TECH-110c)
    "StudentImportService.import_from_excel",
    # Compatibility aliases no screen calls
    "ClassService.remove_student",
    "AttendanceService.create_or_update_attendance",
    # The screens call ClassService.renew_student, which also writes the class timeline
    "EnrollmentService.renew",
    # No screen calls it
    "IncomeService.reconcile_tuition_enrollment",
    # Internal: written by the other services
    "TimelineService.log_event",
    "TimelineService.delete_event",
    "ClassTimelineService.log_event",
    # Authentication endpoints
    "PermissionService.authenticate_user",
    "PermissionService.change_password",
    # Takes a ready password hash; screens use create_user_with_temp_password
    "PermissionService.create_user",
    # Internal: written by the other services
    "AuditService.record",
    "AuditService.log_user_action",
    "AuditService.log_role_action",
    # No screen calls them; creating an account also creates its employee
    "EmployeeService.create_employee",
    "EmployeeService.create_employee_with_account",
    "EmployeeService.link_existing_user",
    # Internal: written by the other teacher services
    "TeacherTimelineService.log_event",
    # No screen calls them
    "EmployeeService.get_or_create_employee_for_user",
    "EmployeeService.update_status",
    "EmployeeWorkingTimeService.approve",
    "EmployeeWorkingTimeService.lock_month",
    "EmployeeWorkRegistrationService.set_submission_deadline",
}


class CommitFinder:
    """Follow the calls a method makes until one of them commits.

    Calls are resolved through the composed objects (``self._x.method``), local
    or module names, and services constructed inside the method.
    """

    def __init__(self) -> None:
        self._seen: dict[tuple[int, str], bool] = {}

    def commits(self, owner: object, name: str) -> bool:
        cls = owner if isinstance(owner, type) else type(owner)
        function = inspect.unwrap(inspect.getattr_static(cls, name, None) or _missing)
        if isinstance(function, (staticmethod, classmethod)):
            function = function.__func__
        if not inspect.isfunction(function):
            return False
        return self._function_commits(function, owner)

    def _function_commits(self, function, owner) -> bool:
        key = (id(function), str(id(owner)))
        if key in self._seen:
            return self._seen[key]
        self._seen[key] = False  # recursion adds nothing new
        self._seen[key] = self._scan(inspect.unwrap(function), owner)
        return self._seen[key]

    def _scan(self, function, owner) -> bool:
        tree = ast.parse(textwrap.dedent(inspect.getsource(function)))
        names: dict[str, object] = dict(function.__globals__)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("centermanager.platform"):
                    continue  # desktop only; not installed or reachable on the server
                try:
                    module = importlib.import_module(node.module)
                except ModuleNotFoundError as exc:
                    if (exc.name or "").startswith("centermanager"):
                        raise
                    continue  # needs a desktop package, so the server cannot run it either
                for alias in node.names:
                    names[alias.asname or alias.name] = getattr(module, alias.name, None)
        names.update({"self": owner, "cls": owner})
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                value = self._resolve(node.value, names)
                for target in node.targets:
                    if isinstance(target, ast.Name) and value is not None:
                        names[target.id] = value
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Attribute):
                if _is_super_call(node.func.value):
                    inherited = _inherited(function, owner, node.func.attr)
                    if inherited is not None and self._function_commits(inherited, owner):
                        return True
                    continue
                if node.func.attr in {"commit", "begin"}:
                    return True
                receiver = self._resolve(node.func.value, names)
                if _is_application_object(receiver) and self.commits(receiver, node.func.attr):
                    return True
            elif isinstance(node.func, ast.Name):
                target = names.get(node.func.id)
                if (
                    inspect.isfunction(target)
                    and target.__module__.startswith("centermanager")
                    and self._function_commits(target, None)
                ):
                    return True
        return False

    def _resolve(self, node: ast.expr, names: dict[str, object]) -> object | None:
        """The object, or the class standing for its instance, an expression yields."""
        if isinstance(node, ast.Name):
            return names.get(node.id)
        if isinstance(node, ast.Attribute):
            owner = self._resolve(node.value, names)
            return None if owner is None else getattr(owner, node.attr, None)
        if isinstance(node, ast.Call):
            called = self._resolve(node.func, names)
            return called if isinstance(called, type) else None
        return None


def _is_super_call(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name) and node.func.id == "super"
    )


def _inherited(function, owner: object, name: str):
    """What ``super().name`` means inside ``function``, a method of ``owner``."""
    mro = (owner if isinstance(owner, type) else type(owner)).__mro__
    defining = next(
        index for index, cls in enumerate(mro)
        if any(inspect.unwrap(getattr(value, "__func__", value)) is function
               for value in vars(cls).values() if callable(getattr(value, "__func__", value)))
    )
    for cls in mro[defining + 1:]:
        if name in vars(cls):
            inherited = getattr(vars(cls)[name], "__func__", vars(cls)[name])
            return inherited if inspect.isfunction(inherited) else None
    return None


def _missing() -> None:
    """Stands for an attribute the class does not define."""


def _is_application_object(value: object | None) -> bool:
    if value is None:
        return False
    cls = value if isinstance(value, type) else type(value)
    return cls.__module__.startswith("centermanager")


def undeclared_writes(services, methods) -> list[str]:
    """Allowlisted methods that can commit without a write policy.

    A write policy names a capability, except for the approved methods whose
    services check the caller themselves (proved in test_rpc_staff.py).
    """
    finder = CommitFinder()
    return sorted(
        f"{service}.{method}"
        for service, policies in methods.items()
        for method, policy in policies.items()
        if finder.commits(services[service], method)
        and not (
            policy.writes
            and (isinstance(policy, Requires) or f"{service}.{method}" in staff_cases.SERVICE_ENFORCED_WRITES)
        )
    )


@pytest.fixture(scope="module")
def services():
    factory = sessionmaker()  # never opened
    settings = Settings(
        _env_file=None, database_url="postgresql+psycopg://unused/unused",
        jwt_secret="test-only-secret-with-at-least-32-characters",
    )
    permission_service, _ = build_auth_services(factory, settings)
    return build_rpc_services(
        factory, permission_service, timezone="Asia/Ho_Chi_Minh", attachments_root=Path("unused")
    )


def test_no_allowlisted_method_commits_without_a_write_policy(services) -> None:
    assert undeclared_writes(services, RPC_METHODS) == []


def test_every_declared_write_can_commit(services) -> None:
    finder = CommitFinder()
    declared = {
        f"{service}.{method}": finder.commits(services[service], method)
        for service, policies in RPC_METHODS.items()
        for method, policy in policies.items()
        if policy.writes
    }
    assert declared
    assert [name for name, commits in declared.items() if not commits] == []


def test_every_committing_service_method_is_declared_or_knowingly_left_out(services) -> None:
    finder = CommitFinder()
    committing = {
        f"{service_name}.{name}"
        for service_name, service in services.items()
        for name, _ in inspect.getmembers(type(service), callable)
        if not name.startswith("_") and finder.commits(service, name)
    }
    allowlisted = {
        f"{service}.{method}" for service, policies in RPC_METHODS.items() for method in policies
    }
    assert committing - allowlisted == NOT_REMOTE


class _Leaf:
    def __init__(self, factory) -> None:
        self._session_factory = factory

    def save(self) -> None:
        with self._session_factory() as session:
            session.commit()

    def read(self) -> None:
        with self._session_factory() as session:
            session.get(object, 1)


class _Facade:
    """Reaches the commit through a helper, an injected and a local service."""

    def __init__(self, leaf: _Leaf) -> None:
        self._leaf = leaf

    def _helper(self) -> None:
        self._leaf.save()

    def through_helper(self) -> None:
        self._helper()

    def through_local(self) -> None:
        service = _Leaf(None)
        service.save()

    def read(self) -> None:
        self._leaf.read()


class _Override(_Facade):
    """Reaches the commit through an inherited method it overrides."""

    def through_helper(self) -> None:
        super().through_helper()

    def read(self) -> None:
        super().read()


def test_commit_finder_follows_overridden_methods(monkeypatch) -> None:
    monkeypatch.setitem(globals(), "_is_application_object", lambda value: value is not None)
    service = _Override(_Leaf(None))
    assert CommitFinder().commits(service, "through_helper")
    assert not CommitFinder().commits(service, "read")


@pytest.mark.parametrize("policy", [
    ServiceEnforced("The service checks."),
    ServiceEnforced("The service checks.", writes=True),
    Requires(Capability.STUDENT_VIEW),
])
def test_the_gate_reports_a_write_with_the_wrong_policy(monkeypatch, policy) -> None:
    # The fakes live here, so let the finder follow this module as application code.
    monkeypatch.setitem(globals(), "_is_application_object", lambda value: value is not None)
    fake_services = {"Leaf": _Leaf(None), "Facade": _Facade(_Leaf(None))}
    methods = {
        "Leaf": {"save": policy, "read": policy},
        "Facade": {"through_helper": policy, "through_local": policy, "read": policy},
    }
    assert undeclared_writes(fake_services, methods) == [
        "Facade.through_helper", "Facade.through_local", "Leaf.save",
    ]


def acting_user_parameters(services, methods) -> list[str]:
    """Parameters that could name the acting user and that the client may still send."""
    found = []
    for service_name, policies in methods.items():
        for method_name in policies:
            method = getattr(services[service_name], method_name)
            for name, parameter in inspect.signature(method).parameters.items():
                is_user = name in {"actor", "user", "created_by"} or re.search(
                    r"\bUser\b", str(parameter.annotation)
                )
                if is_user and name not in SERVER_OWNED_PARAMETERS:
                    found.append(f"{service_name}.{method_name}({name})")
    return found


def test_no_method_lets_the_client_name_the_acting_user(services) -> None:
    assert acting_user_parameters(services, RPC_METHODS) == []


class _TakesUsers:
    def typed(self, on_behalf_of: User | None = None) -> None: ...

    def quoted(self, reviewer: "Optional[User]" = None) -> None: ...

    def refused_by_the_endpoint(self, user=None, actor: User | None = None) -> None: ...

    def plain(self, user_id: int, username: str) -> None: ...


def test_the_gate_reports_a_user_under_a_new_name(monkeypatch) -> None:
    services = {"Fake": _TakesUsers()}
    methods = {"Fake": ("typed", "quoted", "refused_by_the_endpoint", "plain")}
    assert acting_user_parameters(services, methods) == [
        "Fake.typed(on_behalf_of)", "Fake.quoted(reviewer)",
    ]
    monkeypatch.setitem(globals(), "SERVER_OWNED_PARAMETERS", frozenset({"actor"}))
    assert "Fake.refused_by_the_endpoint(user)" in acting_user_parameters(services, methods)


def test_no_write_takes_an_actor_under_another_name(services) -> None:
    """The endpoint refuses ``actor`` by name, so it must exist under no other."""
    for service_name, policies in RPC_METHODS.items():
        for method_name in policies:
            method = getattr(services[service_name], method_name)
            suspicious = {
                name for name in inspect.signature(method).parameters
                if name != "actor" and any(
                    word in name for word in ("actor", "created_by", "current_user", "changed_by")
                )
            }
            assert suspicious == set(), f"{service_name}.{method_name}"
