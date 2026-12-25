"""Acceptance tests for the TECH-102d server skeleton and TECH-103a import boundary."""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from centermanager_server.app import create_app
from centermanager_server.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
SERVER_PACKAGE = ROOT / "src" / "centermanager_server"
SRC = ROOT / "src"


def _settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret="test-only-secret-with-at-least-32-characters",
    )


def test_health_is_ok_with_real_postgresql_service() -> None:
    database_url = os.environ.get("CM_SERVER_TEST_DATABASE_URL")
    if not database_url:
        pytest.fail(
            "CM_SERVER_TEST_DATABASE_URL is required; run tests_server with the PostgreSQL 16 CI service."
        )

    app = create_app(_settings(database_url))
    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


def test_health_returns_redacted_503_when_database_is_unavailable() -> None:
    unavailable_url = (
        "postgresql+psycopg://health_user:health_password@127.0.0.1:1/"
        "health_db?connect_timeout=1"
    )
    app = create_app(_settings(unavailable_url))

    with TestClient(app) as client:
        response = client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.json() == {"status": "degraded", "db": "error"}
    assert "health_password" not in response.text
    assert unavailable_url not in response.text


def test_settings_require_database_and_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CM_SERVER_DATABASE_URL", raising=False)
    monkeypatch.delenv("CM_SERVER_JWT_SECRET", raising=False)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_reject_short_jwt_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "CM_SERVER_DATABASE_URL",
        "postgresql+psycopg://postgres:postgres@localhost:5432/postgres",
    )
    monkeypatch.setenv("CM_SERVER_JWT_SECRET", "too-short")

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_settings_repr_redacts_database_password() -> None:
    password = "db-password-that-must-not-appear"
    settings = _settings(
        f"postgresql+psycopg://server_user:{password}@localhost:5432/center"
    )

    assert password not in repr(settings)
    assert password not in str(settings)
    assert settings.database_url.get_secret_value().find(password) >= 0


def test_server_package_has_no_desktop_or_qt_imports() -> None:
    forbidden_roots = ("PySide6", "centermanager.ui", "centermanager.platform")
    violations: list[str] = []

    for path in sorted(SERVER_PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported: list[str] = []
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
                if node.module == "centermanager":
                    imported.extend(
                        f"centermanager.{alias.name}"
                        for alias in node.names
                        if alias.name in {"ui", "platform"}
                    )

            for module in imported:
                if any(
                    module == root or module.startswith(root + ".")
                    for root in forbidden_roots
                ):
                    relative = path.relative_to(SERVER_PACKAGE)
                    violations.append(
                        f"{relative}:{node.lineno}: forbidden import {module}"
                    )

    assert not violations, "\n".join(violations)


def test_server_service_imports_work_without_desktop_dependencies() -> None:
    script = r'''
import importlib.abc
import sys

blocked = ("PySide6", "sqlcipher3", "git", "reportlab", "PIL")

class BlockedDependencyFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if any(fullname == root or fullname.startswith(root + ".") for root in blocked):
            raise ModuleNotFoundError("blocked optional dependency: " + fullname)
        return None

sys.meta_path.insert(0, BlockedDependencyFinder())

import centermanager_server.app
import centermanager.services

assert "centermanager.services.student_service" not in sys.modules
assert "centermanager.services.write_transaction" not in sys.modules

import centermanager.services.permission_service
import centermanager.services.authorization_service
import centermanager.services.audit_service

assert not any(
    name == "centermanager.platform" or name.startswith("centermanager.platform.")
    for name in sys.modules
), sorted(name for name in sys.modules if name.startswith("centermanager.platform"))

assert not any(
    name == root or name.startswith(root + ".")
    for root in blocked
    for name in sys.modules
), sorted(name for name in sys.modules if any(
    name == root or name.startswith(root + ".") for root in blocked
))
'''
    env = os.environ.copy()
    env["PYTHONPATH"] = str(SRC)
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, (
        "Headless server/service import failed.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


@pytest.mark.parametrize("value", [None, "", "files", "./files"])
def test_settings_require_an_absolute_folder_for_files(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv("CM_SERVER_FILES_DIR")
    else:
        monkeypatch.setenv("CM_SERVER_FILES_DIR", value)
    with pytest.raises(ValidationError, match="files_dir"):
        _settings("postgresql+psycopg://unused/unused")
