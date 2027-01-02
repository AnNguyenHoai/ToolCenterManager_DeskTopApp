"""Issue #142: no click sends something to the server while the window stands still.

The screens are read as source: a call that changes data, or fetches or sends a file, is
written inside a ``lambda`` or a function of a handler, which the background takes over
(``yield lambda: ...`` or ``transfer.run(...)``), never in the handler itself.
"""

from __future__ import annotations

import ast
from pathlib import Path

from centermanager_server.rpc.registry import RPC_METHODS

UI = Path(__file__).resolve().parents[1] / "src" / "centermanager" / "ui"
# What the desktop's own clients add to the calls of the server.
OF_THE_CLIENT = {
    "add_attachment", "download_export", "export_expenses_csv", "export_expenses_zip",
    "export_incomes_zip", "export_transfers_csv", "import_rows", "open_attachment",
    "open_document", "set_profile_image", "upload_document", "write_csv", "write_excel",
    "write_report",
}
# Names of this kind that are also something else, e.g. ``QDialog.accept``.
ALSO_OF_OTHERS = {"accept", "create", "deactivate", "delete", "restore", "save", "update"}
# Makes the profile of the user at the first visit; pages read it in the background.
READ_BY_PAGES = {"get_current_employee"}
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
# Only reached in the local app; in server mode these take another way before.
LOCAL_ONLY = {
    ("finance_workspace/expense_list_page.py", "_export_zip", "export_expenses_zip"),
    ("finance_workspace/income_list_page.py", "_export_zip", "export_incomes_zip"),
    ("finance_workspace/voucher_attachment_widget.py", "add_files", "add_attachment"),
    ("finance_workspace/voucher_attachment_widget.py", "commit_pending", "add_attachment"),
}


def _names() -> set[str]:
    return OF_THE_CLIENT | {
        method for methods in RPC_METHODS.values()
        for method, policy in methods.items() if policy.writes
    } - READ_BY_PAGES


def _is_service(call: ast.Call) -> bool:
    """``self._service.x``, ``service.x`` or ``self.s.x``, not ``super().accept``."""
    owner = call.func.value
    name = owner.attr if isinstance(owner, ast.Attribute) else getattr(owner, "id", "")
    return "service" in name or name in {"s", "ds"}


def _direct_calls(source: str, names: set[str]) -> list[tuple[str, str]]:
    """Handler and method of each such call that the handler makes itself."""
    found = []

    def look(node: ast.AST, inside: tuple) -> None:
        if isinstance(node, FUNCTIONS):
            inside = (*inside, node)
        if (
            isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in names and len(inside) < 2
            and (_is_service(node) or node.func.attr not in ALSO_OF_OTHERS)
        ):
            found.append((getattr(inside[-1], "name", "") if inside else "", node.func.attr))
        for child in ast.iter_child_nodes(node):
            look(child, inside)

    look(ast.parse(source), ())
    return found


def test_no_handler_waits_itself_for_a_write_or_a_file() -> None:
    names = _names()
    direct = {
        (path.relative_to(UI).as_posix(), handler, method)
        for path in UI.rglob("*.py")
        for handler, method in _direct_calls(path.read_text(encoding="utf-8"), names)
    }
    assert sorted(direct - LOCAL_ONLY) == []
    assert LOCAL_ONLY <= direct, "no longer there"


def test_the_guard_sees_a_direct_call() -> None:
    def handler(line: str) -> str:
        return f"class Page:\n    def _save(self):\n        {line}\n"

    names = {"create_note", "accept"}
    call = "self._service.create_note(1)"
    assert _direct_calls(handler(call), names) == [("_save", "create_note")]
    assert _direct_calls(handler(f"yield lambda: {call}"), names) == []
    assert _direct_calls(handler("self.accept()"), names) == []
    assert _direct_calls(handler("self._service.accept(1)"), names) == [("_save", "accept")]
