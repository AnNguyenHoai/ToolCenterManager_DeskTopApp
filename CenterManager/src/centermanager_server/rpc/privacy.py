"""Personal data that a finance answer must not carry (Issue #64)."""

from __future__ import annotations

from collections.abc import Mapping

from centermanager.core.capabilities import Capability
from centermanager.services.permission_service import PermissionService
from centermanager_server.rpc.registry import Requires, ServiceEnforced

# What the Finance screens show of a student.
_STUDENT_IDENTITY = frozenset({"id", "student_code", "full_name", "status"})


def limited_attributes(
    policy: Requires | ServiceEnforced | None, permission_service: PermissionService
) -> Mapping[type, frozenset[str]]:
    """The only attributes of a model that the current user may receive.

    Finance rows bring their whole Student along. Without ``student.view`` the
    answer of a finance method names the student and nothing more.
    """
    if not isinstance(policy, Requires) or not any(
        capability.value.startswith("finance.") for capability in policy.capabilities
    ):
        return {}
    if permission_service.has_permission(Capability.STUDENT_VIEW.value):
        return {}
    from centermanager.models.student import Student

    return {Student: _STUDENT_IDENTITY}


__all__ = ["limited_attributes"]
