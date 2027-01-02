"""Run the real application entry point in its own process and watch it.

Usage: startup_driver.py RUNTIME_DIR SERVER_URL USERNAME PASSWORD
Prints one JSON object. The audit hook sees every import, process, SQLite file
and opened path, whichever library causes it.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

runtime, server_url, username, password = sys.argv[1:5]
# Looking for a Linux credential store starts processes; Windows has its own.
os.environ["PYTHON_KEYRING_BACKEND"] = "keyring.backends.null.Keyring"
seen: dict[str, list[str]] = {"import": [], "process": [], "sqlite": [], "center_db": []}


def watch(event: str, args: tuple) -> None:
    if event == "import" and args[0].split(".")[0] == "sqlcipher3":
        seen["import"].append(args[0])
    elif event in {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn"}:
        seen["process"].append(str(args[0]))
    elif event == "sqlite3.connect":
        seen["sqlite"].append(str(args[0]))
    elif event == "open" and str(args[0]).endswith("center.db"):
        seen["center_db"].append(str(args[0]))


from centermanager.core.paths import get_paths  # noqa: E402

get_paths()._runtime_root = Path(runtime)
config = Path(runtime) / "Config" / "config.json"
config.parent.mkdir(parents=True)
config.write_text(json.dumps({"backend": {"mode": "remote", "server_url": server_url}}))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import centermanager.app as app  # noqa: E402
import centermanager.remote_app as remote_app  # noqa: E402
from centermanager.database import engine as local_engine  # noqa: E402
from centermanager.ui.find_widgets import top_level_widgets

result: dict = {"called": []}


def forbid(owner, name: str) -> None:
    def called(*_args, **_kwargs):
        result["called"].append(name)
        raise AssertionError(f"{name} must not run in server mode")
    setattr(owner, name, called)


for forbidden in (
    "BootstrapManager", "GitProvider", "create_production_engine",
    "initialize_runtime_database", "ensure_schema", "CollaborationManager",
    "CollaborationPoller", "RuntimeSyncService", "WriteTransactionManager",
    "ReportPolicy", "AutoReportService", "MainWindow",
):
    assert hasattr(app, forbidden), forbidden
    forbid(app, forbidden)
forbid(local_engine, "create_production_engine")


open_dialog = remote_app.RemoteLoginDialog.exec


def sign_in(dialog) -> int:
    def act() -> None:
        dialog.username_edit.setText(username)
        dialog.password_edit.setText(password)
        dialog.login_btn.click()

    QTimer.singleShot(0, act)
    QTimer.singleShot(30_000, dialog.reject)
    answer = open_dialog(dialog)
    result["login_error"] = dialog.error_label.text()
    return answer


remote_app.RemoteLoginDialog.exec = sign_in


def wait_for_the_page(window) -> None:
    deadline = time.monotonic() + 30
    while window.page_loader.is_loading() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)


def use_window(*_args) -> int:
    window = next(
        item for item in top_level_widgets()
        if isinstance(item, remote_app.RemoteMainWindow)
    )
    result["visible"] = window.isVisible()
    window._on_workspace_selected("student")
    window.student_workspace.navigate_to("students")
    wait_for_the_page(window)
    result["students"] = window.student_workspace.list_page.data_table.table.rowCount()
    window._on_workspace_selected("class")
    window.class_workspace.navigate_to("classes")
    wait_for_the_page(window)
    result["classes"] = window.class_workspace.list_page.data_table.table.rowCount()
    window.close()
    return 0


QApplication.exec = use_window
sys.addaudithook(watch)
result["exit_code"] = app.main()
result["seen"] = seen
result["sqlcipher_loaded"] = "sqlcipher3" in sys.modules
result["center_db_files"] = [str(path) for path in Path(runtime).rglob("center.db*")]
print("RESULT " + json.dumps(result))
