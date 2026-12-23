# -*- coding: utf-8 -*-
"""Regression coverage for application-owned RuntimeSyncService wiring."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_application_composes_authoritative_recovery_publisher_from_live_sync_service():
    source = (ROOT / "src" / "centermanager" / "app.py").read_text(encoding="utf-8")
    shell = (
        ROOT / "src" / "centermanager" / "ui" / "admin_workspace"
        / "admin_workspace_shell.py"
    ).read_text(encoding="utf-8")

    assert "AuthoritativeRecoveryPublisher(sync_service)" in source
    assert "recovery_publisher=recovery_publisher" in source
    assert "runtime_sync_service=sync_service" in source
    assert "AuthoritativeRecoveryPublisher(" not in shell
    assert "_resolve_runtime_sync_service" not in shell
