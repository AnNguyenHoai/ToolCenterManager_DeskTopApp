"""The permission tables before and after Issue #98, for the SQLite and PostgreSQL tests."""
from __future__ import annotations

from sqlalchemy import text

NAME = "enrollment.manage"
_ROLES = ("admin", "manager", "teacher", "reception", "finance", "helper")
_PERMISSIONS = ("student.view", "student.update", "class.view")
# Edited by hand: reception lost student.update, the custom role holds it.
_GRANTS = {
    ("admin", "student.view"), ("admin", "student.update"), ("manager", "student.update"),
    ("teacher", "student.update"), ("reception", "student.view"), ("helper", "student.update"),
}


def store(connection) -> None:
    """Rows as an older version left them; whatever the chain itself added goes first."""
    for table in ("role_permissions", "permissions"):
        connection.execute(text(f"DELETE FROM {table}"))
    for name in _ROLES:
        connection.execute(text(
            "INSERT INTO roles (name, display_name, is_system) VALUES (:name, :name, :system)"
        ), {"name": name, "system": name != "helper"})
    for name in _PERMISSIONS:
        connection.execute(text("INSERT INTO permissions (name) VALUES (:name)"), {"name": name})
    for role, name in sorted(_GRANTS):
        grant(connection, role, name)


def grant(connection, role: str, name: str) -> None:
    connection.execute(text(
        "INSERT INTO role_permissions (role_id, permission_id)"
        " SELECT r.id, p.id FROM roles r, permissions p WHERE r.name = :role AND p.name = :name"
    ), {"role": role, "name": name})


def grants(connection) -> list[tuple[str, str]]:
    """Every grant; a list, so that a duplicate shows."""
    return sorted(tuple(row) for row in connection.execute(text(
        "SELECT r.name, p.name FROM role_permissions g"
        " JOIN roles r ON r.id = g.role_id JOIN permissions p ON p.id = g.permission_id"
    )))


def described(connection) -> list[tuple]:
    return [tuple(row) for row in connection.execute(
        text("SELECT description, category FROM permissions WHERE name = :name"), {"name": NAME}
    )]


OLD = sorted(_GRANTS)
NEW = sorted(_GRANTS | {("admin", NAME), ("manager", NAME)})
