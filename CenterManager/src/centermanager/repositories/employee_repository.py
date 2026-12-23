# -*- coding: utf-8 -*-
from typing import Optional, List
from sqlalchemy import select
from sqlalchemy.orm import Session
from centermanager.models.employee import Employee
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.base import BaseRepository


class EmployeeRepository(BaseRepository[Employee]):
    def __init__(self, session: Session):
        super().__init__(session, Employee)

    def get_by_code(self, code: str) -> Optional[Employee]: return self._session.query(Employee).filter(Employee.employee_code == code).first()
    def get_by_user_id(self, user_id: int) -> Optional[Employee]: return self._session.query(Employee).filter(Employee.user_id == user_id).first()
    def list_all(self) -> List[Employee]: return self._session.query(Employee).order_by(Employee.employee_code).all()

    def count_non_archived(self) -> int:
        return self._session.query(Employee).filter(Employee.employment_status != Employee.STATUS_ARCHIVED).count()

    def count_by_status(self, status: str) -> int:
        return self._session.query(Employee).filter(Employee.employment_status == status).count()

    def lock_employee_codes(self) -> None:
        """Hold the right to assign employee codes until this transaction ends."""
        lock_allocation(self._session, AllocationLock.EMPLOYEE_CODE)

    def lock_for_delete(self, employee_id: int) -> None:
        """Keep history from being added to this employee until this transaction ends."""
        self._session.execute(select(Employee.id).where(Employee.id == employee_id).with_for_update())

    def get_highest_employee_number(self) -> Optional[int]:
        rows = self._session.query(Employee.employee_code).all(); nums = []
        for (code,) in rows:
            if code.startswith('EMP-') and code[4:].isdigit(): nums.append(int(code[4:]))
        return max(nums) if nums else None

    def operational_history_counts(self, employee_id: int) -> dict[str, int]:
        employee = self.get_by_id(employee_id)
        if employee is None:
            return {}
        return {
            "work_registrations": len(employee.work_registrations),
            "schedule_rules": len(employee.schedule_rules),
            "schedule_exceptions": len(employee.schedule_exceptions),
            "working_time_entries": len(employee.working_time_entries),
        }
