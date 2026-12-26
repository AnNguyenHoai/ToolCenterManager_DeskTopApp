# -*- coding: utf-8 -*-
"""
PermissionService - business logic for permission checking and management.

Authorization checks are delegated to the canonical capability service.
Persistence is delegated to RepositoryProvider; the service owns business
validation and transaction orchestration.
"""
import logging
import secrets
import string
from typing import Optional, List, Set, Callable, Any, Sequence

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.services.unset import UNSET
from centermanager.core.capabilities import Capability
from centermanager.core.clock import get_clock
from centermanager.models.user import User
from centermanager.models.role import Role, RoleDefinitions
from centermanager.models.permission import Permission
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.core.current_user import get_current_user, set_current_user

logger = logging.getLogger(__name__)


class PermissionDeniedError(Exception):
    pass


class UserNotFoundError(Exception):
    pass


class UserLifecycleError(ValueError):
    """Raised when a user-management action would violate account invariants."""
    pass


class RoleLifecycleError(ValueError):
    """Raised when a role operation would violate RBAC invariants."""
    pass


class AuthenticationError(ValueError):
    """Raised when an authentication or password-change operation is rejected."""
    pass


class PermissionService:
    def __init__(
        self,
        session_factory: Callable[[], Any],
        repository_provider: Optional[RepositoryProvider] = None,
        on_security_event: Optional[Callable[[Any, Sequence[int], str], None]] = None,
    ) -> None:
        self._session_factory = session_factory
        self._repository_provider = repository_provider or create_default_repository_provider()
        self._on_security_event = on_security_event

    def _security_event(self, session: Any, user_ids: Sequence[int], reason: str) -> None:
        """Run server session revocation in the caller's transaction."""
        if self._on_security_event is not None and user_ids:
            self._on_security_event(session, tuple(user_ids), reason)

    def _audit(self, action: str, target=None, details=None) -> None:
        """Best-effort audit; administration must not fail because audit storage fails."""
        try:
            from centermanager.services.audit_service import AuditService
            module = "admin"
            target_type = "role" if isinstance(target, Role) else "user" if isinstance(target, User) else None
            AuditService(self._session_factory, self._repository_provider).record(
                action, module, target_type, getattr(target, "id", None),
                getattr(target, "name", None) or getattr(target, "username", None),
                details=details,
            )
        except Exception:
            logger.exception("Audit logging failed for %s", action)

    # ===== Permission Checking =====

    def has_permission(self, permission_name: str, user: Optional[User] = None) -> bool:
        """Check a persisted permission through the canonical capability contract."""
        user = user or get_current_user()
        if user is None:
            return False
        capability = Capability.from_value(permission_name)
        from centermanager.services.authorization_service import AuthorizationService
        return AuthorizationService.allows(user, capability)

    def has_any_permission(self, permission_names: List[str], user: Optional[User] = None) -> bool:
        user = user or get_current_user()
        if user is None:
            return False
        capabilities = [Capability.from_value(name) for name in permission_names]
        from centermanager.services.authorization_service import AuthorizationService
        return AuthorizationService.allows_any(user, capabilities)

    def has_all_permissions(self, permission_names: List[str], user: Optional[User] = None) -> bool:
        user = user or get_current_user()
        if user is None:
            return False
        capabilities = [Capability.from_value(name) for name in permission_names]
        from centermanager.services.authorization_service import AuthorizationService
        return AuthorizationService.allows_all(user, capabilities)

    def require_permission(self, permission_name: str, user: Optional[User] = None) -> None:
        if not self.has_permission(permission_name, user):
            raise PermissionDeniedError(f"Capability '{permission_name}' is required.")

    def require_any_permission(self, permission_names: List[str], user: Optional[User] = None) -> None:
        if not self.has_any_permission(permission_names, user):
            raise PermissionDeniedError(f"Any of these capabilities is required: {', '.join(permission_names)}")

    def get_user_permissions(self, user: Optional[User] = None) -> Set[str]:
        user = user or get_current_user()
        if user is None or user.role is None:
            return set()
        return user.role.permission_names

    def get_user_role(self, user: Optional[User] = None) -> Optional[str]:
        user = user or get_current_user()
        if user is None or user.role is None:
            return None
        return user.role.name

    def is_admin(self, user: Optional[User] = None) -> bool:
        user = user or get_current_user()
        return bool(user and user.is_admin)

    def is_teacher(self, user: Optional[User] = None) -> bool:
        user = user or get_current_user()
        return bool(user and user.is_teacher)

    def is_reception(self, user: Optional[User] = None) -> bool:
        user = user or get_current_user()
        return bool(user and user.is_reception)

    # ===== Role & Permission Management =====

    def get_all_roles(self) -> List[Role]:
        with self._session_factory() as session:
            return self._repository_provider.roles(session).list_all_with_permissions()

    def get_role(self, role_id: int) -> Optional[Role]:
        with self._session_factory() as session:
            return self._repository_provider.roles(session).get_by_id_with_permissions(role_id)

    def get_permissions_by_category(self):
        with self._session_factory() as session:
            permissions = self._repository_provider.permissions(session).list_all()
            grouped = {}
            for permission in permissions:
                grouped.setdefault(permission.category or "other", []).append(permission)
            return grouped

    @staticmethod
    def _validate_role_name(name: str) -> None:
        if not name:
            raise ValueError("Role key is required.")
        normalized = name.replace("_", "")
        if not normalized.isalnum() or name != name.lower():
            raise ValueError("Role key must use lowercase letters, numbers and underscores only.")

    def _resolve_permissions(self, session, permission_names: Set[str]) -> List[Permission]:
        known = {p.name: p for p in self._repository_provider.permissions(session).list_all()}
        canonical_names = {Capability.from_value(name).value for name in permission_names}
        unknown = sorted(canonical_names - set(known))
        if unknown:
            raise ValueError(f"Unknown capabilities: {', '.join(unknown)}")
        return [known[name] for name in sorted(canonical_names)]

    def create_role(self, name: str, display_name: str, description: Optional[str], permission_names: Set[str]) -> Role:
        name = name.strip(); display_name = display_name.strip()
        self._validate_role_name(name)
        if not display_name:
            raise ValueError("Display name is required.")
        with self._session_factory() as session:
            self._repository_provider.users(session).lock_accounts()
            repo = self._repository_provider.roles(session)
            if repo.get_by_name(name) is not None:
                raise ValueError(f"Role '{name}' already exists.")
            role = Role(name=name, display_name=display_name, description=description, is_system=False)
            role.permissions = self._resolve_permissions(session, permission_names)
            repo.add(role)
            record_for_active_write(
                session, module="security", action="CREATE_ROLE",
                entity_type="Role", entity_id=role.id, entity_object=role,
                summary_args={"role_id": role.id},
            )
            session.commit(); mirror_after_successful_commit(session); repo.refresh(role)
            logger.info("Custom role created: %s", name)
            self._audit("ROLE_CREATED", role, {"permissions": sorted(permission_names)})
            return role

    def update_role(self, role_id: int, display_name: str, description: Optional[str], permission_names: Set[str]) -> Role:
        display_name = display_name.strip()
        if not display_name:
            raise ValueError("Display name is required.")
        with self._session_factory() as session:
            self._repository_provider.users(session).lock_accounts()
            repo = self._repository_provider.roles(session)
            role = repo.get_by_id_with_permissions(role_id)
            if role is None:
                raise ValueError("Role not found.")
            role.display_name = display_name
            role.description = description
            if role.is_system:
                current = role.permission_names
                if set(permission_names) != current:
                    raise RoleLifecycleError("Permissions of protected system roles cannot be changed.")
            else:
                role.permissions = self._resolve_permissions(session, permission_names)
            record_for_active_write(
                session, module="security", action="UPDATE_ROLE",
                entity_type="Role", entity_id=role.id, entity_object=role,
                summary_args={"role_id": role.id},
            )
            session.commit(); mirror_after_successful_commit(session); repo.refresh(role)
            logger.info("Role updated: %s", role.name)
            self._audit("ROLE_UPDATED", role, {"permissions": sorted(permission_names)})
            return role

    def delete_role(self, role_id: int) -> None:
        with self._session_factory() as session:
            self._repository_provider.users(session).lock_accounts()
            repo = self._repository_provider.roles(session)
            role = repo.get_by_id_with_permissions(role_id)
            if role is None:
                raise ValueError("Role not found.")
            if role.is_system:
                raise RoleLifecycleError("Protected system roles cannot be deleted.")
            if repo.count_users(role_id) > 0:
                raise RoleLifecycleError("A role assigned to users cannot be deleted. Reassign its users first.")
            role_name = role.name; target_role_id = role.id
            record_for_active_write(
                session, module="security", action="DELETE_ROLE",
                entity_type="Role", entity_id=role.id, entity_object=role,
                summary_args={"role_id": role.id},
            )
            repo.delete(role); session.commit(); mirror_after_successful_commit(session)
            self._audit("ROLE_DELETED", None, {"role_id": target_role_id, "role": role_name})
            logger.info("Custom role deleted: %s", role_name)

    # ===== User Management =====

    def _current_user_id(self) -> Optional[int]:
        current = get_current_user()
        return getattr(current, "id", None) if current is not None else None

    def _count_active_admins(self, session) -> int:
        admin_role = self._repository_provider.roles(session).get_by_name(RoleDefinitions.ADMIN)
        if admin_role is None:
            return 0
        return self._repository_provider.users(session).count_active_by_role_id(admin_role.id)

    def _is_last_active_admin(self, session, user: User) -> bool:
        return bool(
            user.is_active
            and user.role is not None
            and user.role.name == RoleDefinitions.ADMIN
            and self._count_active_admins(session) <= 1
        )

    def _ensure_not_current_user(self, user_id: int, action: str) -> None:
        if self._current_user_id() == user_id:
            raise UserLifecycleError(f"You cannot {action} your own account.")

    def _ensure_not_last_admin(self, session, user: User, action: str) -> None:
        if self._is_last_active_admin(session, user):
            raise UserLifecycleError(f"Cannot {action} the last active administrator.")

    def get_user(self, user_id: int) -> Optional[User]:
        with self._session_factory() as session:
            return self._repository_provider.users(session).get_by_id_with_role(user_id)

    def get_user_by_username(self, username: str) -> Optional[User]:
        with self._session_factory() as session:
            return self._repository_provider.users(session).get_by_username(username)

    def get_current_user(self) -> Optional[User]:
        return get_current_user()

    def set_current_user(self, user: User) -> None:
        set_current_user(user)

    def get_all_users(self) -> List[User]:
        """Return all accounts, including inactive accounts, for administration."""
        with self._session_factory() as session:
            return self._repository_provider.users(session).list_all()

    @staticmethod
    def _ensure_may_sign_in(user: Optional[User]) -> None:
        if user is None:
            raise AuthenticationError("Invalid username or password.")
        if not user.is_active:
            raise AuthenticationError("Account is deactivated.")
        if user.is_locked:
            raise AuthenticationError("Account is locked. Please try again later.")

    def authenticate_user(self, username: str, password: str) -> User:
        """Authenticate a user and persist login-attempt state in the service layer.

        The password is verified without holding the account, because hashing is
        slow. The result is stored only if the account still has the verified hash;
        otherwise the password is checked once more, against the new one. The
        returned user carries the hash that this sign-in verified or wrote.
        """
        from centermanager.security.password import verify_password, hash_password

        for replaced in (False, True):
            with self._session_factory() as session:
                user = self._repository_provider.users(session).get_by_username(username)
                self._ensure_may_sign_in(user)
                user_id, verified_hash = user.id, user.password_hash
                password_valid, needs_upgrade = verify_password(password, verified_hash)
                # Login precedes WRITE identity. Runtime authentication must be SQL
                # read-only; a local encrypted throttle preserves the operational
                # lockout without producing unaccepted shared account edits.
                from centermanager.database.mutation_authority import authentication_activity_policy
                protected, login_key = authentication_activity_policy(session)
                if protected:
                    from centermanager.security.local_login_state import LocalLoginState
                    local = LocalLoginState(user, key=login_key)
                    try:
                        local.assert_unlocked()
                    except ValueError as exc:
                        raise AuthenticationError(str(exc)) from exc
                    attempts = local.record(password_valid)
                    if not password_valid:
                        remaining = 5 - attempts
                        raise AuthenticationError(f"Invalid username or password. {remaining} attempts remaining."
                                                  if remaining > 0 else "Account locked due to too many failed attempts.")
                    # Password hash upgrades are deferred to an authorized password
                    # change; login never changes shared credentials or journal state.
                    return user

            if replaced and not password_valid:
                # Typed for the password that was just replaced: not a wrong guess
                # at the new one, so it does not count against the account.
                raise AuthenticationError("Invalid username or password.")
            new_hash = hash_password(password) if needs_upgrade else verified_hash

            with self._session_factory() as session:
                user = self._repository_provider.users(session).get_for_change(user_id)
                self._ensure_may_sign_in(user)
                if user.password_hash != verified_hash:
                    continue
                if not password_valid:
                    user.increment_login_attempts()
                    remaining = 5 - user.login_attempts
                    session.commit()
                    if remaining > 0:
                        raise AuthenticationError(
                            f"Invalid username or password. {remaining} attempts remaining."
                        )
                    raise AuthenticationError("Account locked due to too many failed attempts.")
                if needs_upgrade:
                    user.password_hash = new_hash
                    logger.info("Upgraded legacy password hash for user: %s", username)
                user.reset_login_attempts()
                user.last_login = get_clock().now()
                session.commit()

            authenticated = self.get_user(user_id)
            if authenticated is None or authenticated.password_hash != new_hash:
                raise AuthenticationError("Invalid username or password.")
            return authenticated
        raise AuthenticationError("Invalid username or password.")

    def change_password(self, user_id: int, current_password: str, new_password: str) -> User:
        """Validate and persist a user password change behind the service boundary."""
        from centermanager.security.password import verify_password, hash_password

        with self._session_factory() as session:
            repo = self._repository_provider.users(session)
            user = repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")
            password_valid, _ = verify_password(current_password, user.password_hash)
            if not password_valid:
                raise AuthenticationError("Current password is incorrect.")
            if len(new_password) < 6:
                raise AuthenticationError("New password must be at least 6 characters.")
            if new_password == current_password:
                raise AuthenticationError("New password must be different from current password.")
            from centermanager.database.mutation_authority import verified_self_password_change
            with verified_self_password_change(user_id):
                user.password_hash = hash_password(new_password)
                user.force_password_change = False
                user.login_attempts = 0
                user.locked_until = None
                self._security_event(session, (user.id,), "password_changed")
                session.commit()
            user_id = user.id

        updated_user = self.get_user(user_id)
        if updated_user is None:
            raise UserNotFoundError("User not found after password change.")
        logger.info("Password changed for user %s", updated_user.username)
        return updated_user

    def create_user(self, username: str, password_hash: str, full_name: str,
                    email: Optional[str] = None,
                    role_name: str = RoleDefinitions.RECEPTION) -> User:
        with self._session_factory() as session:
            repo = self._repository_provider.users(session)
            repo.lock_accounts()
            if repo.get_by_username(username) is not None:
                raise ValueError(f"Username '{username}' already exists.")
            role_repo = self._repository_provider.roles(session)
            role = role_repo.get_by_name(role_name)
            if role is None:
                raise ValueError(f"Role '{role_name}' not found.")
            user = User(username=username, password_hash=password_hash, full_name=full_name,
                        email=email, role_id=role.id, is_active=True)
            repo.add(user)
            record_for_active_write(
                session, module="security", action="CREATE_USER",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            session.commit(); mirror_after_successful_commit(session); repo.refresh(user)
            self._audit("USER_CREATED", user, {"role": role_name})
            return user

    def update_user_role(self, user_id: int, role_name: str) -> User:
        with self._session_factory() as session:
            user_repo = self._repository_provider.users(session)
            user_repo.lock_accounts()
            user = user_repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")
            role_repo = self._repository_provider.roles(session)
            role = role_repo.get_by_name(role_name)
            if role is None:
                raise ValueError(f"Role '{role_name}' not found.")
            if user.role is not None and user.role.name == RoleDefinitions.ADMIN and role.name != RoleDefinitions.ADMIN:
                self._ensure_not_current_user(user_id, "remove administrator access from")
                self._ensure_not_last_admin(session, user, "remove administrator access from")
            role_changed = user.role_id != role.id
            user.role_id = role.id
            record_for_active_write(
                session, module="security", action="CHANGE_ROLE",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            if role_changed:
                self._security_event(session, (user.id,), "role_changed")
            session.commit(); mirror_after_successful_commit(session); user_repo.refresh(user)
            self._audit("USER_ROLE_CHANGED", user)
            return user

    def delete_user(self, user_id: int) -> None:
        with self._session_factory() as session:
            repo = self._repository_provider.users(session)
            repo.lock_accounts()
            user = repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")
            self._ensure_not_current_user(user_id, "delete")
            self._ensure_not_last_admin(session, user, "delete")
            linked_employee = repo.get_employee_linked_to_user(user_id)
            if linked_employee is not None:
                raise UserLifecycleError(
                    "This account is linked to employee "
                    f"{linked_employee.employee_code}. Deactivate the account instead of deleting it."
                )
            deleted_name = user.username
            repo.delete(user)
            if not repo.flush_deletion():
                raise UserLifecycleError(
                    "This account is named in work schedules or registrations. "
                    "Deactivate the account instead of deleting it."
                )
            record_for_active_write(
                session, module="security", action="DELETE_USER",
                entity_type="User", entity_id=user_id, entity_object=user,
                summary_args={"user_id": user_id},
            )
            session.commit(); mirror_after_successful_commit(session)
            self._audit("USER_DELETED", None, {"user_id": user_id, "username": deleted_name})

    def _set_active(self, session, user: User, active: bool) -> None:
        user_id = user.id
        if not active:
            self._ensure_not_current_user(user_id, "deactivate")
            self._ensure_not_last_admin(session, user, "deactivate")
        was_active = user.is_active
        user.is_active = active
        if was_active and not active:
            self._security_event(session, (user_id,), "user_deactivated")

    def deactivate_in_session(self, session, user_id: int, details=None) -> None:
        """Deactivate an account in the caller's transaction, audit included.

        The caller calls ``lock_accounts()`` before it reads any account and commits.
        An account that is inactive already stays as it is.
        """
        from centermanager.services.audit_service import AuditService

        user = self._repository_provider.users(session).get_for_change(user_id)
        if user is None:
            raise UserNotFoundError(f"User {user_id} not found.")
        if not user.is_active:
            return
        self._set_active(session, user, False)
        record_for_active_write(
            session, module="security", action="SET_ACTIVE",
            entity_type="User", entity_id=user.id, entity_object=user,
            summary_args={"user_id": user.id},
        )
        AuditService(self._session_factory, self._repository_provider).record_in_session(
            session, "USER_DEACTIVATED", "admin", "user", user.id, user.username,
            details=details,
        )

    def set_user_active(self, user_id: int, active: bool) -> User:
        with self._session_factory() as session:
            user_repo = self._repository_provider.users(session)
            user_repo.lock_accounts()
            user = user_repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")
            self._set_active(session, user, active)
            record_for_active_write(
                session, module="security", action="SET_ACTIVE",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            session.commit(); mirror_after_successful_commit(session); user_repo.refresh(user)
            logger.info("User account status changed: user_id=%s active=%s", user_id, active)
            self._audit("USER_ACTIVATED" if active else "USER_DEACTIVATED", user)
            return user

    @staticmethod
    def _should_provision_employee(role_name: str) -> bool:
        """Only employee roles receive an Employee identity; admin is account-only."""
        return role_name != RoleDefinitions.ADMIN

    def create_user_with_temp_password(
        self, username: str, full_name: str, role_name: str,
        email: Optional[str] = None, phone: Optional[str] = None,
        temp_password: Optional[str] = None,
    ) -> User:
        from centermanager.security.password import hash_password
        with self._session_factory() as session:
            user_repo = self._repository_provider.users(session)
            user_repo.lock_accounts()
            if user_repo.get_by_username(username) is not None:
                raise ValueError(f"Username '{username}' already exists.")
            role_repo = self._repository_provider.roles(session)
            role = role_repo.get_by_name(role_name)
            if role is None:
                raise ValueError(f"Role '{role_name}' not found.")
            if temp_password is None:
                alphabet = string.ascii_letters + string.digits
                temp_password = "".join(secrets.choice(alphabet) for _ in range(10))
            user = User(
                username=username, password_hash=hash_password(temp_password),
                full_name=full_name, email=email, phone=phone, role_id=role.id,
                is_active=True, force_password_change=True, login_attempts=0,
            )
            user_repo.add(user)
            user_repo.flush()

            employee = None
            if self._should_provision_employee(role_name):
                from centermanager.models.employee import Employee
                employee_repo = self._repository_provider.employees(session)
                employee_repo.lock_employee_codes()
                next_number = (employee_repo.get_highest_employee_number() or 0) + 1
                employee = Employee(
                    employee_code=f"EMP-{next_number:05d}", full_name=full_name,
                    phone=phone, email=email, employment_status=Employee.STATUS_ACTIVE,
                    hire_date=None, user_id=user.id,
                )
                employee_repo.add(employee)

            record_for_active_write(
                session, module="security", action="CREATE_WITH_EMPLOYEE",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            session.commit(); mirror_after_successful_commit(session)
            user_repo.refresh(user)
            if employee is not None:
                employee_repo.refresh(employee)
                logger.info(
                    "User created with employee profile: username=%s role=%s employee_id=%s",
                    username, role_name, employee.id,
                )
                self._audit("USER_CREATED", user, {"role": role_name, "employee_id": employee.id})
                user._employee_id = employee.id
            else:
                logger.info("User created without employee profile: username=%s role=%s", username, role_name)
                self._audit("USER_CREATED", user, {"role": role_name})
            user._temporary_password = temp_password
            return user

    def reset_user_password(self, user_id: int, temp_password: Optional[str] = None) -> str:
        from centermanager.security.password import hash_password
        with self._session_factory() as session:
            user_repo = self._repository_provider.users(session)
            user_repo.lock_accounts()
            user = user_repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")
            if temp_password is None:
                alphabet = string.ascii_letters + string.digits
                temp_password = "".join(secrets.choice(alphabet) for _ in range(10))
            user.password_hash = hash_password(temp_password)
            user.force_password_change = True
            user.login_attempts = 0
            user.locked_until = None
            self._security_event(session, (user.id,), "password_reset")
            record_for_active_write(
                session, module="security", action="RESET_PASSWORD",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            session.commit(); mirror_after_successful_commit(session)
            logger.info("Password reset for user_id=%s", user_id)
            self._audit("USER_PASSWORD_RESET", user)
            return temp_password

    def update_user(self, user_id: int, full_name: Optional[str] = None,
                    email: Optional[str] = UNSET, phone: Optional[str] = UNSET,
                    role_name: Optional[str] = None) -> User:
        """Change what is passed; None empties the email or the phone (BUG-031)."""
        with self._session_factory() as session:
            user_repo = self._repository_provider.users(session)
            user_repo.lock_accounts()
            user = user_repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")

            if full_name is not None:
                user.full_name = full_name
            if email is not UNSET:
                user.email = email or None
            if phone is not UNSET:
                user.phone = phone or None
            role_changed = False
            if role_name is not None:
                role_repo = self._repository_provider.roles(session)
                role = role_repo.get_by_name(role_name)
                if role is None:
                    raise ValueError(f"Role '{role_name}' not found.")
                if user.role is not None and user.role.name == RoleDefinitions.ADMIN and role.name != RoleDefinitions.ADMIN:
                    self._ensure_not_current_user(user_id, "remove administrator access from")
                    self._ensure_not_last_admin(session, user, "remove administrator access from")
                role_changed = user.role_id != role.id
                user.role_id = role.id

            if role_changed:
                self._security_event(session, (user.id,), "role_changed")
            record_for_active_write(
                session, module="security", action="UPDATE_USER",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            session.commit(); mirror_after_successful_commit(session); user_repo.refresh(user)
            self._audit("USER_UPDATED", user)
            return user

    def unlock_user(self, user_id: int) -> User:
        with self._session_factory() as session:
            user_repo = self._repository_provider.users(session)
            user_repo.lock_accounts()
            user = user_repo.get_for_change(user_id)
            if user is None:
                raise UserNotFoundError(f"User {user_id} not found.")
            user.login_attempts = 0
            user.locked_until = None
            record_for_active_write(
                session, module="security", action="UNLOCK_USER",
                entity_type="User", entity_id=user.id, entity_object=user,
                summary_args={"user_id": user.id},
            )
            session.commit(); mirror_after_successful_commit(session); user_repo.refresh(user)
            self._audit("USER_UNLOCKED", user)
            return user
