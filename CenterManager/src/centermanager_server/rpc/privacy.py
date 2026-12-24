"""Personal data that an answer must not carry (Issues #64 and #67)."""

from __future__ import annotations

from centermanager.core.capabilities import Capability
from centermanager.services.permission_service import PermissionService
from centermanager.wire import Limits
from centermanager_server.rpc.registry import Requires, ServiceEnforced

# What the Finance screens show of a student.
_STUDENT_IDENTITY = frozenset({"id", "student_code", "full_name", "status"})
# What the staff screens show of the person who accepted a registration.
_ACCOUNT_IDENTITY = frozenset({"id", "full_name"})


def limited_attributes(
    policy: Requires | ServiceEnforced | None, permission_service: PermissionService
) -> Limits:
    """The only attributes of a model that the current user may receive.

    Finance rows bring their whole Student along. Without ``student.view`` the
    answer of a finance method names the student and nothing more. A work
    registration brings the account that accepted it. Without ``user.manage``
    any answer names that person and nothing more.
    """
    limits: dict[type | tuple[type, str], frozenset[str]] = {}
    if not permission_service.has_permission(Capability.USER_MANAGE.value):
        from centermanager.models.employee_work_registration import EmployeeWorkRegistration

        limits[EmployeeWorkRegistration, "accepted_by"] = _ACCOUNT_IDENTITY
    if (
        isinstance(policy, Requires)
        and any(capability.value.startswith("finance.") for capability in policy.capabilities)
        and not permission_service.has_permission(Capability.STUDENT_VIEW.value)
    ):
        from centermanager.models.student import Student

        limits[Student] = _STUDENT_IDENTITY
    return limits


__all__ = ["limited_attributes"]
