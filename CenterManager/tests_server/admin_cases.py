"""TECH-107b: seeded rows and one valid call per administration method.

test_rpc_reads.py and test_rpc_writes.py merge these tables into their own.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from centermanager.core.capabilities import Capability
from centermanager.models.audit_log import AuditLog
from centermanager.services.audit_service import AuditService
from centermanager.services.permission_service import PermissionService
from centermanager_server.center.backup_status import BackupStatusService
from centermanager_server.center.service import CenterSettingsService

EXPECTED_CAPABILITY = {
    Capability.AUDIT_VIEW: {"AuditService.search_logs_page"},
    Capability.SETTING_UPDATE: {"CenterSettingsService.load"},
}
# No role can be given these, so only the administrator reads them.
EXPECTED_ADMIN_ONLY = {
    "BackupStatusService.get_status": Capability.BACKUP_VIEW,
}
EXPECTED_SEVERAL = {
    **{
        f"PermissionService.{method}": (Capability.USER_VIEW, Capability.USER_MANAGE)
        for method in ("get_all_users", "get_user")
    },
    **{
        f"PermissionService.{method}": (Capability.ROLE_VIEW, Capability.USER_MANAGE)
        for method in ("get_all_roles", "get_role", "get_permissions_by_category")
    },
}

PARITY_CASES = {
    "PermissionService.get_all_users": lambda i: ((), {}),
    "PermissionService.get_user": lambda i: ((i.some_user,), {}),
    "PermissionService.get_all_roles": lambda i: ((), {}),
    "PermissionService.get_role": lambda i: ((i.some_role,), {}),
    "PermissionService.get_permissions_by_category": lambda i: ((), {}),
    "AuditService.search_logs_page": lambda i: (
        ("BULK",), {"module": "admin", "result": "success"}
    ),
    "CenterSettingsService.load": lambda i: ((), {}),
    "BackupStatusService.get_status": lambda i: ((), {}),
}
READ_ROLES = {
    **{name: {"admin"} for name in PARITY_CASES},
    # The seeded manager holds audit.view; no other rule applies to the log.
    "AuditService.search_logs_page": {"admin", "manager"},
}

WRITE_CASES = {
    "PermissionService.reset_user_password": lambda i: ((i.target_user,), {}),
    "PermissionService.set_user_active": lambda i: ((i.target_user, False), {}),
    "PermissionService.unlock_user": lambda i: ((i.locked_user,), {}),
    "PermissionService.update_user_role": lambda i: ((i.target_user, "teacher"), {}),
    "PermissionService.update_user": lambda i: ((i.target_user,), {"full_name": "Renamed"}),
    "PermissionService.create_user_with_temp_password": lambda i: (
        (), {"username": "newcomer", "full_name": "New Comer", "role_name": "teacher",
             "email": "newcomer@example.com", "phone": "0977777777"}
    ),
    "PermissionService.delete_user": lambda i: ((i.target_user,), {}),
    "PermissionService.create_role": lambda i: (
        ("assistant", "Assistant", "Helps", ["student.view", "class.view"]), {}
    ),
    "PermissionService.update_role": lambda i: (
        (i.custom_role, "Custom renamed", None, ["student.view"]), {}
    ),
    "PermissionService.delete_role": lambda i: ((i.custom_role,), {}),
    "CenterSettingsService.save": lambda i: (
        ({"center_name": "AnTech Kids", "email": "hello@example.com",
          "academic_year": "2026-2027"},), {}
    ),
}
ALLOWED_ROLES = {name: {"admin"} for name in WRITE_CASES}
# No service publishes an event for these; the desktop app behaves the same.
SILENT_WRITES = {"CenterSettingsService.save"}


def seed_admin(db, ids, bulk: int) -> None:
    db.add_all([
        AuditLog(
            created_at=datetime(2026, 1, 1, 8) + timedelta(minutes=number), actor_name="Old Admin",
            action=f"BULK_{number:02d}", module="admin", target_type="user", target_id=str(number),
            entity_type="user", entity_id=str(number), summary="Bulk", result="success",
        )
        for number in range(bulk)
    ])


def desktop_admin_services(factory) -> dict[str, object]:
    return {
        "PermissionService": PermissionService(factory),
        "AuditService": AuditService(factory),
        # Has no desktop counterpart: there the settings are a file on the computer.
        "CenterSettingsService": CenterSettingsService(factory, timezone="Asia/Ho_Chi_Minh"),
        # Has none either: the local app has other backups.
        "BackupStatusService": BackupStatusService(None),
    }
