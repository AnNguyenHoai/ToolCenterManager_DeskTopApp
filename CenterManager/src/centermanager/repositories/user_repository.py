# -*- coding: utf-8 -*-
"""
User repository - data access for User entity.
"""
from typing import Optional, List

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from centermanager.models.user import User
from centermanager.models.role import Role
from centermanager.repositories.allocation_lock import AllocationLock, lock_allocation
from centermanager.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, User)

    def lock_accounts(self) -> None:
        """Let one transaction at a time change accounts and roles."""
        lock_allocation(self._session, AllocationLock.ACCOUNTS)

    def list_all(self) -> List[User]:
        """Get all users, oldest first; PostgreSQL has no order of its own."""
        return self._session.query(User).order_by(User.id).all()

    def get_for_change(self, user_id: int) -> Optional[User]:
        """Lock the account, so no session starts or renews on its old state."""
        self._session.query(User.id).filter(User.id == user_id).with_for_update().first()
        return self.get_by_id_with_role(user_id)

    def get_by_username(self, username: str) -> Optional[User]:
        """Get user by username with role and permissions loaded."""
        return self._session.query(User).options(
            joinedload(User.role).joinedload(Role.permissions)
        ).filter(User.username == username).first()

    def get_by_id_with_role(self, user_id: int) -> Optional[User]:
        """Get user by ID with role and permissions loaded."""
        return self._session.query(User).options(
            joinedload(User.role).joinedload(Role.permissions)
        ).filter(User.id == user_id).first()

    def list_active(self) -> List[User]:
        """Get all active users."""
        return self._session.query(User).filter(User.is_active == True).all()

    def count_active_by_role_id(self, role_id: int) -> int:
        """Count active users assigned to a role."""
        return self._session.query(User).filter(
            User.role_id == role_id,
            User.is_active == True,
        ).count()

    def get_employee_linked_to_user(self, user_id: int):
        """Return the employee identity linked to a user, if any."""
        from centermanager.models.employee import Employee
        return self._session.query(Employee).filter(Employee.user_id == user_id).first()

    def add(self, user: User) -> User:
        self._session.add(user)
        return user

    def delete(self, user: User) -> None:
        self._session.delete(user)

    def flush_deletion(self) -> bool:
        """Send the deletion; False if other records still name the account.

        The transaction is unusable after False.
        """
        try:
            self._session.flush()
        except IntegrityError:
            return False
        return True
