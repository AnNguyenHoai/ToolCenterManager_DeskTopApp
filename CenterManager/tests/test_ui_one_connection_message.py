"""A screen must not add its own box to the message about a lost connection.

In server mode the main window tells the user that the connection or the
session is lost. Every broad handler of a screen therefore asks
``shown_by_main_window`` before it opens a ``QMessageBox``.
"""

from __future__ import annotations

import ast
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "ui"
BOXES = {"critical", "warning", "information", "question"}
SCREENS = (
    "assessment", "class_workspace", "parents", "session", "student_workspace", "students",
    "enrollment_transfer_dialog.py", "teacher_workspace", "employee_workspace", "admin_workspace",
)
# Not offered in server mode, so they never meet a server error.
LOCAL_ONLY = {
    "student_workspace/profile_image_dialog.py",
    "student_workspace/report_list_widget.py",
    "student_workspace/reports_widget.py",
    "students/student_import_dialog.py",
    # Pages of the Administration workspace about this computer.
    "admin_workspace/admin_employee_work_data_page.py",
    "admin_workspace/backup_recovery_page.py",
    "admin_workspace/data_management_panel.py",
    "admin_workspace/git_settings_page.py",
    "admin_workspace/system_operations_page.py",
}
LOCAL_ONLY_ACTIONS = {
    ("class_workspace/class_schedule_widget.py", "_export_session_pdf"),
    ("class_workspace/monthly_attendance_exceptions_page.py", "export_csv"),
    ("student_workspace/documents_widget.py", "_on_upload"),
    ("student_workspace/documents_widget.py", "mouseDoubleClickEvent"),
    ("teacher_workspace/teacher_documents_widget.py", "_on_upload"),
    ("teacher_workspace/teacher_documents_widget.py", "mouseDoubleClickEvent"),
    ("teacher_workspace/teacher_documents_widget.py", "_delete_document"),
    ("employee_workspace/employee_list_page.py", "upload_cv"),
    ("employee_workspace/employee_list_page.py", "open_selected"),
}


def _files():
    for screen in SCREENS:
        path = UI / screen
        yield from [path] if path.is_file() else sorted(path.rglob("*.py"))


def _is_broad(handler: ast.ExceptHandler) -> bool:
    return handler.type is None or (
        isinstance(handler.type, ast.Name) and handler.type.id == "Exception"
    )


def _opens_box(node: ast.AST) -> bool:
    return any(
        isinstance(item, ast.Call) and isinstance(item.func, ast.Attribute)
        and item.func.attr in BOXES
        and isinstance(item.func.value, ast.Name) and item.func.value.id == "QMessageBox"
        for item in ast.walk(node)
    )


def _asks(handler: ast.ExceptHandler) -> bool:
    # UnsavedLine.explain asks the same question for an open form.
    return any(
        isinstance(item, ast.Name) and item.id == "shown_by_main_window"
        or isinstance(item, ast.Attribute) and item.attr == "explain"
        for item in ast.walk(handler)
    )


def test_broad_handlers_leave_the_connection_message_to_the_main_window() -> None:
    checked, missing = 0, []
    for path in _files():
        name = path.relative_to(UI).as_posix()
        if name in LOCAL_ONLY:
            continue
        for function in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(function, ast.FunctionDef):
                continue
            for handler in ast.walk(function):
                if not (isinstance(handler, ast.ExceptHandler) and _is_broad(handler)
                        and _opens_box(handler)):
                    continue
                checked += 1
                if not _asks(handler) and (name, function.name) not in LOCAL_ONLY_ACTIONS:
                    missing.append(f"{name}:{handler.lineno} {function.name}")
    assert missing == []
    assert checked > 30
