"""TECH-105d2 PR 1: UI service injection and private-boundary regression guards."""
from __future__ import annotations

import ast
from pathlib import Path

from centermanager.services.financial_settlement_service import FinancialSettlementService


ROOT = Path(__file__).resolve().parents[1]
UI_ROOT = ROOT / "src" / "centermanager" / "ui"

# Narrow desktop-only exceptions documented by Issue #28. Keys are
# repository-relative UI paths, never bare file names.
ALLOWED_DESKTOP_PRIVATE_ACCESS = {
    ("main_window.py", "_event_bus"): "TECH-112 will remove the desktop-only sync event bridge.",
    ("admin_workspace/backup_recovery_page.py", "_recovery_publisher"): "TECH-112 will replace the desktop recovery publisher.",
    ("git_config_dialog.py", "_config_path"): "Desktop Git configuration path is removed by TECH-112.",
}

PR1_UI_FILES = {
    "class_workspace/class_detail_page.py",
    "class_workspace/class_workspace_shell.py",
    "class_workspace/class_schedule_widget.py",
    "employee_workspace/employee_list_page.py",
    "employee_workspace/employee_work_registration_review_page.py",
    "employee_workspace/employee_workspace_shell.py",
    "finance_workspace/finance_workspace_shell.py",
    "finance_workspace/outstanding_list_page.py",
    "finance_workspace/financial_settlement_page.py",
    "permission_helpers.py",
    "main_window.py",
}


def _service_receiver(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        value = node.id.lower()
        return value.endswith("service") or value.endswith("_service")
    if isinstance(node, ast.Attribute):
        value = node.attr.lower()
        return value.endswith("service") or value.endswith("_service")
    return False


FORBIDDEN_UI_IDENTIFIERS = {
    "session_factory",
    "_session_factory",
    "_sf",
    "_repository_provider",
}
FORBIDDEN_UI_IMPORT_PREFIXES = (
    "sqlalchemy",
    "centermanager.database",
    "centermanager.repositories",
)


def _architecture_violations(relative: str, tree: ast.AST) -> list[str]:
    violations = []
    for node in ast.walk(tree):
        identifier = None
        if isinstance(node, ast.Name):
            identifier = node.id
        elif isinstance(node, ast.arg):
            identifier = node.arg
        elif isinstance(node, ast.Attribute):
            identifier = node.attr
        elif isinstance(node, ast.keyword):
            identifier = node.arg
        elif isinstance(node, ast.alias):
            identifier = node.asname

        if identifier in FORBIDDEN_UI_IDENTIFIERS:
            violations.append(f"forbidden UI identifier: {identifier}")

        if isinstance(node, ast.Attribute) and _service_receiver(node.value):
            if node.attr.startswith("_") and node.attr not in FORBIDDEN_UI_IDENTIFIERS:
                if (relative, node.attr) not in ALLOWED_DESKTOP_PRIVATE_ACCESS:
                    violations.append(f"private service attribute: {ast.unparse(node)}")

        if isinstance(node, ast.Call):
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value in FORBIDDEN_UI_IDENTIFIERS
            ):
                violations.append(f"forbidden UI getattr name: {ast.unparse(node)}")
            if (
                isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and _service_receiver(node.args[0])
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and node.args[1].value.startswith("_")
                and node.args[1].value not in FORBIDDEN_UI_IDENTIFIERS
            ):
                private_name = node.args[1].value
                if (relative, private_name) not in ALLOWED_DESKTOP_PRIVATE_ACCESS:
                    violations.append(f"private service getattr: {ast.unparse(node)}")
            if isinstance(node.func, ast.Attribute) and node.func.attr.startswith("from_"):
                owner = node.func.value
                if isinstance(owner, ast.Name) and owner.id.endswith("Service"):
                    violations.append(f"service factory in UI: {ast.unparse(node)}")
            if isinstance(node.func, ast.Name) and node.func.id.endswith("Service"):
                is_local_null_adapter = (
                    relative == "teacher_workspace/teacher_workspace_shell.py"
                    and node.func.id == "_NullNotificationService"
                )
                if not is_local_null_adapter:
                    violations.append(f"service constructor in UI: {ast.unparse(node)}")

        if isinstance(node, ast.Import):
            for alias in node.names:
                if any(
                    alias.name == prefix or alias.name.startswith(prefix + ".")
                    for prefix in FORBIDDEN_UI_IMPORT_PREFIXES
                ):
                    violations.append(f"forbidden UI import: {alias.name}")

        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module == "centermanager" and any(
                alias.name in {"database", "repositories"} for alias in node.names
            ):
                violations.append("forbidden UI import: from centermanager import database/repositories")
            if any(
                module == prefix or module.startswith(prefix + ".")
                for prefix in FORBIDDEN_UI_IMPORT_PREFIXES
            ):
                allowed_database_key_store = (
                    relative == "main_window.py"
                    and module == "centermanager.database.encryption"
                    and len(node.names) == 1
                    and node.names[0].name == "DatabaseKeyStore"
                    and node.names[0].asname is None
                )
                if not allowed_database_key_store:
                    violations.append(f"forbidden UI import: from {module} import ...")
    return violations

def test_all_ui_modules_avoid_private_service_access_and_service_construction():
    violations = []
    for path in sorted(UI_ROOT.rglob("*.py")):
        if path.name == "__init__.py":
            continue
        relative = path.relative_to(UI_ROOT).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=relative)
        violations.extend(
            (relative, issue) for issue in _architecture_violations(relative, tree)
        )
    assert not violations, "\n".join(f"{path}: {issue}" for path, issue in violations)


def test_architecture_guard_detects_private_access_names_imports_and_construction():
    source = """
permission_service._session_factory
self.ps._session_factory
parent.session_factory()
_sf = object()
def use_provider(_repository_provider): pass
def use_session_factory(session_factory): pass
getattr(any_receiver, "_sf")
getattr(any_receiver, "session_factory")
import sqlalchemy
import centermanager.database
import centermanager.repositories
from centermanager import database
from centermanager import repositories
from sqlalchemy.orm import Session
from centermanager.database.session import get_session
from centermanager.repositories import EmployeeRepository
AuditService(session_factory)
EnrollmentTransferService.from_class_service(class_service)
"""
    violations = _architecture_violations("probe.py", ast.parse(source))
    assert any("forbidden UI identifier: _session_factory" in item for item in violations)
    assert any("forbidden UI identifier: session_factory" in item for item in violations)
    assert any("forbidden UI identifier: _sf" in item for item in violations)
    assert any("forbidden UI identifier: _repository_provider" in item for item in violations)
    assert any("forbidden UI getattr name" in item for item in violations)
    assert any("forbidden UI import: sqlalchemy" in item for item in violations)
    assert any("forbidden UI import: from sqlalchemy.orm" in item for item in violations)
    assert any("forbidden UI import: from centermanager.database.session" in item for item in violations)
    assert any("forbidden UI import: from centermanager.repositories" in item for item in violations)
    assert any("from centermanager import database/repositories" in item for item in violations)
    assert any("AuditService(session_factory)" in item for item in violations)
    assert any("EnrollmentTransferService.from_class_service" in item for item in violations)

    allowed = ast.parse(
        "from centermanager.database.encryption import DatabaseKeyStore"
    )
    assert not _architecture_violations("main_window.py", allowed)
    assert any(
        "forbidden UI import" in item
        for item in _architecture_violations("other.py", allowed)
    )

def test_pr1_workspace_files_do_not_construct_or_recover_services_from_private_state():
    for relative in PR1_UI_FILES:
        source = (UI_ROOT / relative).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=relative)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert not node.func.id.endswith("Service"), (
                    relative,
                    f"UI constructs service {node.func.id}",
                )


def test_settlement_calculation_is_public_and_keeps_existing_contract():
    totals = {
        "income_cash": 50,
        "income_bank": 10,
        "expense_cash": 5,
        "expense_bank": 2,
    }
    result = FinancialSettlementService.calculate(100, 200, totals, 160, 208)
    assert result == {
        "expected_closing_cash": 145,
        "expected_closing_bank": 208,
        "difference_cash": 15,
        "difference_bank": 0,
    }


def test_admin_workspace_services_are_composed_and_required_at_bootstrap():
    app_source = (ROOT / "src" / "centermanager" / "app.py").read_text(encoding="utf-8")
    shell_source = (
        UI_ROOT / "admin_workspace" / "admin_workspace_shell.py"
    ).read_text(encoding="utf-8")
    settings_source = (
        UI_ROOT / "admin_workspace" / "settings_page.py"
    ).read_text(encoding="utf-8")
    employee_page_source = (
        UI_ROOT / "admin_workspace" / "admin_employee_work_data_page.py"
    ).read_text(encoding="utf-8")

    for dependency in (
        "audit_service",
        "system_operations_service",
        "admin_data_reset_service",
        "backup_operations_service",
        "configuration_service",
    ):
        assert f"{dependency}={dependency}" in app_source
        assert dependency in shell_source

    assert "getattr(self._permission_service" not in shell_source
    assert "AuditService(" not in shell_source
    assert "SystemOperationsService(" not in shell_source
    assert "AdminDataResetService(" not in shell_source
    assert "BackupOperationsService(" not in shell_source
    assert "ConfigurationService(" not in settings_source
    assert "EmployeeService(" not in employee_page_source
    assert "EmployeeWorkRegistrationService(" not in employee_page_source
    assert "EmployeeAdminManagementService(" not in employee_page_source
    assert "session_factory" not in employee_page_source


def test_working_time_minutes_is_a_public_static_helper():
    from centermanager.services.employee_working_time_service import (
        EmployeeWorkingTimeService,
    )

    assert EmployeeWorkingTimeService.minutes(
        __import__("datetime").time(9, 0),
        __import__("datetime").time(10, 30),
    ) == 90
