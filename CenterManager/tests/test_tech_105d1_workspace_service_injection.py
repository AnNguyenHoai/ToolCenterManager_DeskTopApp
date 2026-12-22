"""TECH-105d1: desktop workspace service-injection architecture contract."""
import ast
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MIGRATED_WIDGETS = (
    "src/centermanager/ui/finance_workspace/finance_workspace_shell.py",
    "src/centermanager/ui/finance_workspace/tuition_period_movement_dialog.py",
    "src/centermanager/ui/student_workspace/student_financial_widget.py",
    "src/centermanager/ui/student_workspace/enrollment_widget.py",
    "src/centermanager/ui/student_workspace/student_workspace_shell.py",
)


def _dotted_name(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def test_migrated_workspace_widgets_depend_on_injected_services_only():
    for relative_path in MIGRATED_WIDGETS:
        source = (PROJECT_ROOT / relative_path).read_text(encoding="utf-8")
        tree = ast.parse(source, filename=relative_path)

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
                assert not any(
                    name == "sqlalchemy" or name.startswith("sqlalchemy.")
                    or name == "centermanager.database"
                    or name.startswith("centermanager.database.")
                    for name in imported
                ), relative_path
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                assert not (
                    module == "sqlalchemy" or module.startswith("sqlalchemy.")
                    or module == "centermanager.database"
                    or module.startswith("centermanager.database.")
                ), relative_path

            if isinstance(node, ast.Name):
                assert node.id != "session_factory", relative_path
            if isinstance(node, ast.Attribute):
                assert node.attr != "session_factory", relative_path

            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                owner = _dotted_name(node.value).rsplit(".", 1)[-1]
                assert not owner.endswith("service"), (
                    relative_path,
                    f"private service attribute: {ast.unparse(node)}",
                )

            if isinstance(node, ast.Call):
                called = _dotted_name(node.func)
                assert not called.rsplit(".", 1)[-1].endswith("Service"), (
                    relative_path,
                    called,
                )
                if called == "isinstance" and len(node.args) > 1:
                    checked_type = _dotted_name(node.args[1])
                    assert not checked_type.rsplit(".", 1)[-1].endswith("Service"), (
                        relative_path,
                        checked_type,
                    )
