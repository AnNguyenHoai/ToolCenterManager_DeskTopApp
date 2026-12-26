# -*- coding: utf-8 -*-
"""Employee domain application service and access-control boundary."""
from __future__ import annotations

import logging
from datetime import date
from typing import Optional, List, Callable, Any

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.models.employee import Employee
from centermanager.models.role import RoleDefinitions
from centermanager.models.user import User
from centermanager.repositories.provider import RepositoryProvider, create_default_repository_provider
from centermanager.core.current_user import get_current_user
from centermanager.core.clock import get_clock
from centermanager.services.employee_capability_policy import EmployeeCapabilityPolicy
from centermanager.services.permission_service import PermissionService, UserLifecycleError

logger = logging.getLogger(__name__)


class EmployeeServiceError(Exception):
    pass


class EmployeeNotFoundError(EmployeeServiceError):
    pass


class EmployeeValidationError(EmployeeServiceError):
    pass


class EmployeeAccessDeniedError(EmployeeServiceError):
    pass


class EmployeeService:
    """Employee business service with self/all data-level authorization."""

    VIEW_SELF = "employee.view.self"
    VIEW_ALL = "employee.view.all"
    UPDATE_SELF = "employee.update.self"
    CREATE = "employee.create"
    UPDATE = "employee.update"
    ARCHIVE = "employee.archive"

    def __init__(
        self, session_factory: Callable[[], Any],
        repository_provider: RepositoryProvider | None = None,
        *, permission_service: PermissionService,
    ):
        self._session_factory = session_factory
        self._permission_service = permission_service
        self._repository_provider = repository_provider or create_default_repository_provider()

    @staticmethod
    def _text(v):
        if v is None:
            return None
        v = v.strip()
        return v or None

    @staticmethod
    def _validate_status(status: str) -> str:
        """Validate and normalize an Employee employment status."""
        if status is None:
            raise EmployeeValidationError("Employment status is required.")
        normalized = str(status).strip().upper()
        if normalized not in Employee.VALID_STATUSES:
            raise EmployeeValidationError(
                f"Invalid employment status: {status}. "
                f"Expected one of: {', '.join(sorted(Employee.VALID_STATUSES))}."
            )
        return normalized

    @staticmethod
    def _is_manager_or_admin(user: Optional[User]) -> bool:
        """Legacy role helper retained only for compatibility with callers/tests."""
        return bool(user and user.role and user.role.name in {
            RoleDefinitions.ADMIN,
            RoleDefinitions.MANAGER,
        })

    @staticmethod
    def _is_employee_account(user: Optional[User]) -> bool:
        """Return whether the account may own an Employee identity."""
        return bool(
            user
            and user.role
            and user.role.name != RoleDefinitions.ADMIN
        )

    @staticmethod
    def _require_user(user: Optional[User]) -> User:
        user = user or get_current_user()
        if user is None:
            raise EmployeeAccessDeniedError("Authentication is required.")
        return user

    @staticmethod
    def _has(user: User, capability: str) -> bool:
        return EmployeeCapabilityPolicy.has(user, capability)

    def can_view_all(self, user: Optional[User] = None) -> bool:
        user = self._require_user(user)
        return self._has(user, self.VIEW_ALL)

    def can_view_self(self, user: Optional[User] = None) -> bool:
        user = self._require_user(user)
        return self._has(user, self.VIEW_SELF) or self.can_view_all(user)

    def can_access_workspace(self, user: Optional[User] = None) -> bool:
        user = self._require_user(user)
        return self.can_view_all(user) or self.can_view_self(user)

    def _require_management(self, user: Optional[User] = None) -> User:
        """Require the canonical capability for employee management writes."""
        user = self._require_user(user)
        self._require_capability(user, self.UPDATE)
        return user

    def _require_capability(self, user: User, capability: str) -> None:
        EmployeeCapabilityPolicy.require(user, capability, EmployeeAccessDeniedError)

    def _lock_accounts_to_terminate(self, session, status: Optional[str]) -> None:
        """Called before anything is read, so the account is seen as it is now."""
        if status == Employee.STATUS_TERMINATED:
            self._repository_provider.users(session).lock_accounts()

    def _lock_account_of_leaver(self, session, employee: Employee) -> None:
        """Whoever has left cannot sign in; coming back does not undo it (BUG-033)."""
        if employee.employment_status != Employee.STATUS_TERMINATED or employee.user_id is None:
            return
        actor = get_current_user()
        if actor is not None and actor.id == employee.user_id:
            raise EmployeeValidationError(
                "Không thể lưu trạng thái nghỉ việc cho chính mình, vì tài khoản bạn đang "
                "dùng sẽ bị khóa. Hãy nhờ người quản lý khác làm việc này."
            )
        try:
            self._permission_service.deactivate_in_session(
                session, employee.user_id,
                details={"employee_code": employee.employee_code, "reason": "employee_terminated"},
            )
        except UserLifecycleError as exc:
            # The own account is refused above, so this is the last administrator.
            raise EmployeeValidationError(
                "Không thể lưu trạng thái nghỉ việc, vì tài khoản của nhân viên này là quản "
                "trị viên cuối cùng còn hoạt động. Hãy giao quyền quản trị cho người khác trước."
            ) from exc

    def get_current_employee(self, user: Optional[User] = None) -> Employee:
        """Resolve the employee identity from an authenticated employee account.

        Administrator accounts are system identities and never acquire an Employee
        identity through this self-service resolver. Legacy non-admin accounts may
        still be repaired lazily when their Employee link is missing.
        """
        user = self._require_user(user)
        if not self._is_employee_account(user):
            raise EmployeeAccessDeniedError(
                "Administrator accounts do not have an employee identity."
            )
        with self._session_factory() as session:
            employee_repo = self._repository_provider.employees(session)
            employee = employee_repo.get_by_user_id(user.id)
            if employee:
                return employee
            # Two screens may open at once: the second finds the first one's row.
            employee_repo.lock_employee_codes()
            employee = employee_repo.get_by_user_id(user.id)
            if employee:
                return employee
            number = (employee_repo.get_highest_employee_number() or 0) + 1
            employee = Employee(
                employee_code=f"EMP-{number:05d}", full_name=user.full_name,
                phone=user.phone, email=user.email,
                employment_status=Employee.STATUS_ACTIVE, user_id=user.id,
            )
            from centermanager.database.mutation_authority import verified_employee_identity_repair
            with verified_employee_identity_repair(user.id):
                employee_repo.add(employee)
                session.commit(); employee_repo.refresh(employee)
            logger.info(
                "Repaired legacy user-to-employee link: user_id=%s employee_id=%s",
                user.id, employee.id,
            )
            return employee

    def list_visible_employees(self, user: Optional[User] = None) -> List[Employee]:
        """Return only records the authenticated user is authorized to see."""
        user = self._require_user(user)
        with self._session_factory() as session:
            repo = self._repository_provider.employees(session)
            if self.can_view_all(user):
                return repo.list_all()
            if self.can_view_self(user):
                employee = repo.get_by_user_id(user.id)
                return [employee] if employee else []
            raise EmployeeAccessDeniedError(
                "You do not have permission to view employee information."
            )

    def get_employee_for_user(self, employee_id: int, user: Optional[User] = None) -> Employee:
        """Get one employee while enforcing self/all visibility at service level."""
        user = self._require_user(user)
        with self._session_factory() as session:
            repo = self._repository_provider.employees(session)
            employee = repo.get_by_id(employee_id)
            if employee is None:
                raise EmployeeNotFoundError(f"Employee {employee_id} not found.")
            if self.can_view_all(user) or (employee.user_id == user.id and self.can_view_self(user)):
                return employee
            raise EmployeeAccessDeniedError("You can only access your own employee profile.")

    def get_or_create_employee_for_user(self, user: Optional[User] = None) -> Employee:
        """Resolve the authenticated employee, repairing a legacy account when safe."""
        return self.get_current_employee(user)

    def create_employee(
        self, full_name: str, *, date_of_birth: Optional[date] = None,
        gender=None, phone=None, email=None, address=None, department=None,
        position=None, employment_status=Employee.STATUS_ACTIVE,
        hire_date: Optional[date] = None, user_id: Optional[int] = None,
    ) -> Employee:
        """Create a linked employee; requires the explicit employee.create capability."""
        actor = self._require_user(None)
        self._require_capability(actor, self.CREATE)
        if user_id is None:
            raise EmployeeValidationError(
                "An employee account is required. Create or select a user account first."
            )
        full_name = self._text(full_name)
        if not full_name:
            raise EmployeeValidationError("Full name is required.")
        if email := self._text(email):
            if "@" not in email:
                raise EmployeeValidationError("Invalid email format.")
        status = self._validate_status(employment_status)
        with self._session_factory() as s:
            self._lock_accounts_to_terminate(s, status)
            repo = self._repository_provider.employees(s)
            user_repo = self._repository_provider.users(s)
            user = user_repo.get_by_id_with_role(user_id)
            if user is None:
                raise EmployeeValidationError("Selected user account does not exist.")
            if not self._is_employee_account(user):
                raise EmployeeValidationError("Administrator accounts cannot be linked to an employee profile.")
            repo.lock_employee_codes()
            if repo.get_by_user_id(user_id):
                raise EmployeeValidationError("User is already linked to an employee.")
            n = (repo.get_highest_employee_number() or 0) + 1
            e = Employee(
                employee_code=f"EMP-{n:05d}", full_name=full_name,
                date_of_birth=date_of_birth, gender=self._text(gender),
                phone=self._text(phone), email=email, address=self._text(address),
                department=self._text(department), position=self._text(position),
                employment_status=status, hire_date=hire_date or get_clock().today(),
                user_id=user_id,
            )
            repo.add(e)
            self._lock_account_of_leaver(s, e)
            record_for_active_write(s, module="employee", action="CREATE", entity_type="Employee", entity_id=e.id, entity_object=e, summary_args={"employee_id": e.id})
            s.commit(); mirror_after_successful_commit(s); repo.refresh(e); return e

    def create_employee_with_account(
        self, full_name: str, username: str, role_name: str, *,
        temp_password: Optional[str] = None, date_of_birth: Optional[date] = None,
        gender=None, phone=None, email=None, address=None, department=None,
        position=None, employment_status=Employee.STATUS_ACTIVE,
        hire_date: Optional[date] = None,
    ):
        """Atomically create an employee and its mandatory login account."""
        actor = self._require_user(None)
        self._require_capability(actor, self.CREATE)
        from centermanager.security.password import hash_password
        import secrets, string
        username = self._text(username)
        if not username:
            raise EmployeeValidationError("Username is required.")
        if role_name not in RoleDefinitions.all_roles():
            raise EmployeeValidationError(f"Invalid account role: {role_name}")
        if role_name == RoleDefinitions.ADMIN:
            raise EmployeeValidationError("Administrator accounts are system identities and cannot be employees.")
        if actor.role and actor.role.name == RoleDefinitions.MANAGER and role_name in {RoleDefinitions.ADMIN, RoleDefinitions.MANAGER}:
            raise EmployeeAccessDeniedError("Managers cannot create administrator or manager accounts.")
        full_name = self._text(full_name)
        if not full_name:
            raise EmployeeValidationError("Full name is required.")
        if email := self._text(email):
            if "@" not in email:
                raise EmployeeValidationError("Invalid email format.")
        status = self._validate_status(employment_status)
        with self._session_factory() as s:
            self._lock_accounts_to_terminate(s, status)
            user_repo = self._repository_provider.users(s)
            if user_repo.get_by_username(username):
                raise EmployeeValidationError(f"Username '{username}' already exists.")
            role = self._repository_provider.roles(s).get_by_name(role_name)
            if role is None:
                raise EmployeeValidationError(f"Role '{role_name}' not found.")
            if temp_password is None:
                alphabet = string.ascii_letters + string.digits
                temp_password = "".join(secrets.choice(alphabet) for _ in range(10))
            user = User(
                username=username, password_hash=hash_password(temp_password),
                full_name=full_name, email=email, phone=self._text(phone),
                role_id=role.id, is_active=True, force_password_change=True, login_attempts=0,
            )
            user_repo.add(user); s.flush()
            repo = self._repository_provider.employees(s); repo.lock_employee_codes(); n = (repo.get_highest_employee_number() or 0) + 1
            employee = Employee(
                employee_code=f"EMP-{n:05d}", full_name=full_name,
                date_of_birth=date_of_birth, gender=self._text(gender), phone=self._text(phone),
                email=email, address=self._text(address), department=self._text(department),
                position=self._text(position), employment_status=status,
                hire_date=hire_date or get_clock().today(), user_id=user.id,
            )
            repo.add(employee)
            self._lock_account_of_leaver(s, employee)
            record_for_active_write(s, module="employee", action="CREATE_WITH_ACCOUNT", entity_type="Employee", entity_id=employee.id, entity_object=employee, summary_args={"employee_id": employee.id})
            s.commit(); mirror_after_successful_commit(s); repo.refresh(employee)
            employee._temporary_password = temp_password
            employee._account_username = username
            return employee

    def link_existing_user(self, employee_id: int, user_id: int) -> Employee:
        actor = self._require_user(None)
        self._require_capability(actor, self.UPDATE)
        with self._session_factory() as s:
            repo = self._repository_provider.employees(s)
            employee = repo.get_by_id(employee_id)
            if not employee:
                raise EmployeeNotFoundError(f"Employee {employee_id} not found.")
            if employee.user_id is not None and employee.user_id != user_id:
                raise EmployeeValidationError("Employee is already linked to an account.")
            existing = repo.get_by_user_id(user_id)
            if existing and existing.id != employee_id:
                raise EmployeeValidationError("User is already linked to another employee.")
            user = self._repository_provider.users(s).get_by_id_with_role(user_id)
            if user is None:
                raise EmployeeValidationError("User account does not exist.")
            if not self._is_employee_account(user):
                raise EmployeeValidationError("Administrator accounts cannot be linked to an employee profile.")
            employee.user_id = user_id
            record_for_active_write(s, module="employee", action="LINK_USER", entity_type="Employee", entity_id=employee.id, entity_object=employee, summary_args={"employee_id": employee.id})
            s.commit(); mirror_after_successful_commit(s); repo.refresh(employee); return employee

    def get_employee(self, employee_id: int, user: Optional[User] = None) -> Employee:
        return self.get_employee_for_user(employee_id, user)

    def list_employees(self) -> List[Employee]:
        """Legacy management API; callers should prefer list_visible_employees."""
        return self.list_visible_employees()

    def update_status(self, employee_id: int, status: str, termination_date: Optional[date] = None) -> Employee:
        actor = self._require_user(None)
        self._require_capability(actor, self.UPDATE)
        status = self._validate_status(status)
        with self._session_factory() as s:
            self._lock_accounts_to_terminate(s, status)
            e = self._repository_provider.employees(s).get_by_id(employee_id)
            if not e:
                raise EmployeeNotFoundError(f"Employee {employee_id} not found.")
            e.employment_status = status
            e.termination_date = termination_date
            self._lock_account_of_leaver(s, e)
            record_for_active_write(s, module="employee", action="CHANGE_STATUS", entity_type="Employee", entity_id=e.id, entity_object=e, summary_args={"employee_id": e.id})
            s.commit(); mirror_after_successful_commit(s); self._repository_provider.employees(s).refresh(e); return e

    @staticmethod
    def _profile(employee: Employee) -> tuple:
        return tuple(getattr(employee, name) for name in (
            "full_name", "date_of_birth", "gender", "phone", "email", "address",
            "department", "position", "employment_status", "hire_date",
        ))

    def update_employee(self, employee_id: int, **data) -> Employee:
        actor = self._require_user(None)
        status = None
        if "employment_status" in data:
            status = self._validate_status(data["employment_status"])
        with self._session_factory() as s:
            self._lock_accounts_to_terminate(s, status)
            repo = self._repository_provider.employees(s)
            e = repo.get_by_id(employee_id)
            if not e:
                raise EmployeeNotFoundError(f"Employee {employee_id} not found.")
            is_self = e.user_id == actor.id
            has_update_all = self._has(actor, self.UPDATE)
            has_update_self = self._has(actor, self.UPDATE_SELF)
            has_view_all = self._has(actor, self.VIEW_ALL)
            if has_update_all and (is_self or has_view_all):
                pass
            elif is_self and has_update_self:
                forbidden = set(data) - {"full_name", "phone", "email", "address", "date_of_birth", "gender"}
                if forbidden:
                    raise EmployeeAccessDeniedError("Employees may only update personal profile information.")
            else:
                raise EmployeeAccessDeniedError("You do not have permission to update this employee profile.")
            before = self._profile(e)
            for key in ("full_name", "phone", "email", "address", "department", "position", "gender"):
                if key in data:
                    setattr(e, key, self._text(data[key]))
            if "full_name" in data and not e.full_name:
                raise EmployeeValidationError("Full name is required.")
            if e.email and "@" not in e.email:
                raise EmployeeValidationError("Invalid email format.")
            if "employment_status" in data:
                self._require_capability(actor, self.UPDATE)
                e.employment_status = status
                self._lock_account_of_leaver(s, e)
            if "hire_date" in data:
                self._require_capability(actor, self.UPDATE)
                e.hire_date = data["hire_date"]
            if "date_of_birth" in data:
                e.date_of_birth = data["date_of_birth"]
            if self._profile(e) != before:
                record_for_active_write(s, module="employee", action="UPDATE", entity_type="Employee", entity_id=e.id, entity_object=e, summary_args={"employee_id": e.id})
            s.commit(); mirror_after_successful_commit(s); repo.refresh(e); return e
