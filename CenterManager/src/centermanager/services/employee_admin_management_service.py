from __future__ import annotations

"""Administrative boundary for Employee Work Registration data management."""

from datetime import date
from typing import Optional

from centermanager.services.recovery_change_outbox import record_for_active_write, mirror_after_successful_commit
from centermanager.core.current_user import get_current_user
from centermanager.models.employee_work_registration_period import EmployeeWorkRegistrationPeriod
from centermanager.models.role import RoleDefinitions
from centermanager.models.user import User
from centermanager.repositories.provider import RepositoryProvider, SqlAlchemyRepositoryProvider
from centermanager.services.audit_service import AuditService


class EmployeeAdminManagementError(Exception):
    """Base error for administrator-only work-registration data operations."""


class EmployeeAdminManagementAccessDeniedError(EmployeeAdminManagementError):
    """Raised when the actor is not an administrator."""


class EmployeeAdminManagementValidationError(EmployeeAdminManagementError):
    """Raised when an administrative operation violates the data contract."""


class EmployeeAdminManagementService:
    """Admin-only lifecycle and data-management boundary."""

    AUDIT_MODULE = "employee_work_registration_admin"
    ACTION_PERIOD_REOPENED = "WORK_REGISTRATION_PERIOD_ADMIN_REOPENED"
    ACTION_REGISTRATION_DELETED = "WORK_REGISTRATION_ADMIN_DELETED"
    ACTION_EMPLOYEE_DELETED = "EMPLOYEE_ADMIN_DELETED"

    CAPABILITY_PERIOD_OVERRIDE = "work_registration.period.admin_override"
    CAPABILITY_REGISTRATION_DELETE = "work_registration.delete"
    CAPABILITY_EMPLOYEE_DELETE = "employee.delete"

    def __init__(self, session_factory, repository_provider: Optional[RepositoryProvider] = None):
        self._session_factory = session_factory
        self._repository_provider = repository_provider or SqlAlchemyRepositoryProvider()
        self._audit_service = AuditService(session_factory)

    @staticmethod
    def _resolve_user(user: Optional[User] = None) -> User:
        actor = user if user is not None else get_current_user()
        if actor is None:
            raise EmployeeAdminManagementAccessDeniedError("Authentication is required.")
        return actor

    def _require_admin(self, user: Optional[User] = None) -> User:
        actor = self._resolve_user(user)
        role = getattr(getattr(actor, "role", None), "name", None)
        if role != RoleDefinitions.ADMIN:
            raise EmployeeAdminManagementAccessDeniedError(
                "Administrator privileges are required for this action."
            )
        return actor

    @staticmethod
    def _reason(reason: Optional[str]) -> Optional[str]:
        if reason is None:
            return None
        value = str(reason).strip()
        return value or None

    def reopen_period(
        self,
        week_start: date,
        *,
        reason: Optional[str] = None,
        user: Optional[User] = None,
    ) -> EmployeeWorkRegistrationPeriod:
        """Reopen a CLOSED weekly period as an explicit Admin override."""
        actor = self._require_admin(user)
        reason = self._reason(reason)
        if not isinstance(week_start, date):
            raise EmployeeAdminManagementValidationError("A valid registration week is required.")
        if not reason:
            raise EmployeeAdminManagementValidationError(
                "A reason is required when an administrator reopens a closed period."
            )

        with self._session_factory() as session:
            period_repo = self._repository_provider.employee_work_registration_periods(session)
            normalized = period_repo.normalize_week_start(week_start)
            period_repo.lock_for_status_change(normalized)
            period = period_repo.get_by_week_start(normalized)
            if period is None:
                raise EmployeeAdminManagementValidationError(
                    f"Registration week {normalized:%d/%m/%Y} not found."
                )
            if period.status != EmployeeWorkRegistrationPeriod.STATUS_CLOSED:
                raise EmployeeAdminManagementValidationError(
                    "Only a CLOSED registration period can be reopened."
                )

            old_status = period.status
            period.status = EmployeeWorkRegistrationPeriod.STATUS_OPEN
            period.closed_at = None
            period.closed_by_user_id = None
            self._audit_service.record_in_session(
                session,
                self.ACTION_PERIOD_REOPENED,
                self.AUDIT_MODULE,
                target_type="EmployeeWorkRegistrationPeriod",
                target_id=period.id,
                target_name=normalized.isoformat(),
                details={
                    "week_start": normalized.isoformat(),
                    "week_end": period.week_end.isoformat(),
                    "old_status": old_status,
                    "new_status": period.status,
                    "reason": reason,
                },
                actor=actor,
            )
            record_for_active_write(
                session, module="employee", action="REOPEN_REGISTRATION_PERIOD",
                entity_type="EmployeeWorkRegistrationPeriod", entity_id=period.id, entity_object=period,
                summary_args={"registration_period_id": period.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
            period_repo.refresh(period)
            return period

    def delete_registration(
        self,
        registration_id: int,
        *,
        reason: Optional[str] = None,
        user: Optional[User] = None,
    ) -> None:
        """Delete one registration aggregate, including its availability blocks."""
        actor = self._require_admin(user)
        reason = self._reason(reason)
        if not reason:
            raise EmployeeAdminManagementValidationError(
                "A reason is required when an administrator deletes a registration."
            )

        with self._session_factory() as session:
            repo = self._repository_provider.employee_work_registrations(session)
            repo.lock_registration(registration_id)
            registration = repo.get(registration_id)
            if registration is None:
                raise EmployeeAdminManagementValidationError(
                    f"Registration {registration_id} not found."
                )

            employee_code = getattr(registration.employee, "employee_code", None)
            period = registration.period
            details = {
                "registration_id": registration.id,
                "employee_id": registration.employee_id,
                "period_id": registration.period_id,
                "week_start": getattr(period, "week_start", None).isoformat()
                if getattr(period, "week_start", None)
                else None,
                "period_status": getattr(period, "status", None),
                "registration_status": registration.status,
                "block_count": len(registration.blocks),
                "reason": reason,
            }
            repo.delete(registration_id)
            self._audit_service.record_in_session(
                session,
                self.ACTION_REGISTRATION_DELETED,
                self.AUDIT_MODULE,
                target_type="EmployeeWorkRegistration",
                target_id=registration_id,
                target_name=employee_code,
                details=details,
                actor=actor,
            )
            record_for_active_write(
                session, module="employee", action="DELETE_REGISTRATION",
                entity_type="EmployeeWorkRegistration", entity_id=registration.id, entity_object=registration,
                summary_args={"registration_id": registration.id},
            )
            session.commit()
            mirror_after_successful_commit(session)

    def delete_employee(
        self,
        employee_id: int,
        *,
        reason: Optional[str] = None,
        user: Optional[User] = None,
    ) -> None:
        """Hard-delete an employee only when no operational history exists."""
        actor = self._require_admin(user)
        reason = self._reason(reason)
        if not reason:
            raise EmployeeAdminManagementValidationError(
                "A reason is required when an administrator deletes an employee."
            )

        with self._session_factory() as session:
            repo = self._repository_provider.employees(session)
            repo.lock_for_delete(employee_id)
            employee = repo.get_by_id(employee_id)
            if employee is None:
                raise EmployeeAdminManagementValidationError(
                    f"Employee {employee_id} not found."
                )

            history_counts = repo.operational_history_counts(employee_id)
            if any(history_counts.values()):
                raise EmployeeAdminManagementValidationError(
                    "Employee has operational history and cannot be hard-deleted. "
                    "Archive the employee instead."
                )

            employee_code = employee.employee_code
            user_id = employee.user_id
            repo.delete(employee)
            self._audit_service.record_in_session(
                session,
                self.ACTION_EMPLOYEE_DELETED,
                self.AUDIT_MODULE,
                target_type="Employee",
                target_id=employee_id,
                target_name=employee_code,
                details={
                    "employee_id": employee_id,
                    "employee_code": employee_code,
                    "user_id": user_id,
                    "reason": reason,
                },
                actor=actor,
            )
            record_for_active_write(
                session, module="employee", action="DELETE_EMPLOYEE",
                entity_type="Employee", entity_id=employee.id, entity_object=employee,
                summary_args={"employee_id": employee.id},
            )
            session.commit()
            mirror_after_successful_commit(session)
