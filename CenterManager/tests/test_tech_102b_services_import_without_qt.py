"""TECH-102b: prove service imports do not require the Qt runtime."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
QT_MODULE = "PySide" + "6"


def test_services_import_in_subprocess_with_pyside6_blocked():
    """pytest-qt loads Qt in the parent; isolate the no-Qt contract."""
    code = (
        "import sys; "
        f"sys.path.insert(0, {str(SRC)!r}); "
        f"sys.modules[{QT_MODULE!r}] = None; "
        "import centermanager.services; "
        "assert 'centermanager.platform.collaboration.poller' not in sys.modules; "
        "assert 'centermanager.platform.sync' not in sys.modules; "
        "assert 'centermanager.platform.sync.authoritative_runtime_sync_service' not in sys.modules; "
        "import centermanager.events.dispatcher"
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
        "Service import must not require the Qt runtime.\\n"
        f"stdout:\\n{result.stdout}\\nstderr:\\n{result.stderr}"
    )


def test_non_ui_layers_and_pure_dispatcher_do_not_import_pyside6():
    roots = [
        SRC / "centermanager" / "services",
        SRC / "centermanager" / "repositories",
        SRC / "centermanager" / "models",
        SRC / "centermanager" / "dto",
    ]
    files = [path for root in roots if root.exists() for path in root.rglob("*.py")]
    files.append(SRC / "centermanager" / "events" / "dispatcher.py")
    violations = []
    for path in files:
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if QT_MODULE in line:
                violations.append(f"{path.relative_to(SRC)}:{line_number}: {line.strip()}")
    assert not violations, "\\n".join(violations)
