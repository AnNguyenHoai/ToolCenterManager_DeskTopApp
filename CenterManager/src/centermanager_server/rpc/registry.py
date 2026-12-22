"""Read-only RPC registry and declarative authorization policies."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Callable, Mapping

from centermanager.core.capabilities import Capability


@dataclass(frozen=True)
class Requires:
    """Capability checked by the RPC endpoint before service invocation."""

    capability: Capability


@dataclass(frozen=True)
class ServiceEnforced:
    """The canonical service enforces authorization internally."""

    note: str


RPC_METHODS: Mapping[str, Mapping[str, Requires | ServiceEnforced]] = MappingProxyType({
    "PermissionService": MappingProxyType({
        "reset_user_password": Requires(Capability.USER_RESET_PASSWORD),
        "set_user_active": Requires(Capability.USER_UPDATE),
        "update_user_role": Requires(Capability.USER_UPDATE),
        "update_user": Requires(Capability.USER_UPDATE),
        "update_role": Requires(Capability.ROLE_MANAGE),
    }),
    "StudentService": MappingProxyType({
        "get_student": Requires(Capability.STUDENT_VIEW),
        "get_student_by_code": Requires(Capability.STUDENT_VIEW),
        "list_students": Requires(Capability.STUDENT_VIEW),
        "list_active_non_archived_students": Requires(Capability.STUDENT_VIEW),
        "search_students": Requires(Capability.STUDENT_VIEW),
        "search_students_page": Requires(Capability.STUDENT_VIEW),
        "get_student_with_relations": Requires(Capability.STUDENT_VIEW),
    }),
    "ParentService": MappingProxyType({
        "get_parents_for_student": Requires(Capability.STUDENT_VIEW),
    }),
    "StudentSummaryService": MappingProxyType({
        "get_summary": Requires(Capability.STUDENT_VIEW),
    }),
})


class RPCRegistry:
    """Resolve only explicitly declared RPC methods and authorization policies."""

    def __init__(self, services: Mapping[str, object]) -> None:
        self._services = dict(services)

    def policy_for(self, service_name: str, method_name: str) -> Requires | ServiceEnforced | None:
        return RPC_METHODS.get(service_name, {}).get(method_name)

    def resolve(self, service_name: str, method_name: str) -> Callable | None:
        if self.policy_for(service_name, method_name) is None:
            return None
        service = self._services.get(service_name)
        method = getattr(service, method_name, None)
        return method if callable(method) else None

    def manifest(self, user: object, permission_service: object) -> tuple[str, ...]:
        methods = []
        for service_name in sorted(RPC_METHODS):
            for method_name in sorted(RPC_METHODS[service_name]):
                policy = self.policy_for(service_name, method_name)
                if self.resolve(service_name, method_name) is None:
                    continue
                if isinstance(policy, Requires) and not permission_service.has_permission(
                    policy.capability.value, user
                ):
                    continue
                methods.append(f"{service_name}.{method_name}")
        return tuple(methods)


__all__ = ["Requires", "ServiceEnforced", "RPC_METHODS", "RPCRegistry"]
