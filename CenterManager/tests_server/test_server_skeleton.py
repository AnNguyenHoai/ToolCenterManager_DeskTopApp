"""Acceptance tests for the TECH-102d server skeleton."""

from __future__ import annotations

import ast
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from centermanager_server.app import create_app
from centermanager_server.settings import Settings

ROOT = Path(__file__).resolve().parents[1]
SERVER_PACKAGE = ROOT / "src" / "centermanager_server"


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
