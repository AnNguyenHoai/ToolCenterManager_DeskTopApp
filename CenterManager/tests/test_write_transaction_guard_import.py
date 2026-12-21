"""Regression tests for installing the desktop write-transaction entry guard."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"


def _assert_guard_installed(import_statement: str) -> None:
    code = (
        f"{import_statement}; "
        "assert M._entry_guard_installed, "
        "'WriteTransactionManager entry guard was not installed'"
    )
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": str(SRC)},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, (
        "Write-transaction guard import regression.\n"
        f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
    )


def test_direct_write_transaction_module_import_installs_guard() -> None:
    _assert_guard_installed(
        "from centermanager.services.write_transaction import WriteTransactionManager as M"
    )


def test_package_level_write_transaction_export_installs_guard() -> None:
    _assert_guard_installed(
        "from centermanager.services import WriteTransactionManager as M"
    )
