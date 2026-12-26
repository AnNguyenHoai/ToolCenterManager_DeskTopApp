# -*- coding: utf-8 -*-
"""
Class repository - data access for Class entity.
"""
from datetime import date
from typing import List, Optional, Tuple
import re

from sqlalchemy.orm import Session, joinedload, selectinload, with_loader_criteria
from sqlalchemy import or_

from centermanager.models.class_ import Class
from centermanager.models.class_fee_history import ClassFeeHistory
from centermanager.models.enrollment import Enrollment
from centermanager.repositories.base import BaseRepository
from centermanager.repositories.finance_period_repository import FinancePeriodRepository


class ClassRepository(BaseRepository[Class]):
    def __init__(self, session: Session) -> None:
        super().__init__(session, Class)

    def lock_ledger(self, day: date) -> None:
        """Keep the books of ``day`` from being closed while tuition contracts change."""
        FinancePeriodRepository(self._session).lock_ledger([day])

    def get_by_name(self, name: str) -> Optional[Class]:
        return self._session.query(Class).filter(Class.name == name).first()

    def list_active(self) -> List[Class]:
        return self._session.query(Class).options(joinedload(Class.teachers), joinedload(Class.enrollments)).filter(Class.deleted_at.is_(None)).order_by(Class.name).all()

    def list_active_identities(self) -> List[Tuple[int, str, Optional[str], str]]:
        """Return id, name, course and status of the classes in ``list_active``."""
        query = self._session.query(
            Class.id, Class.name, Class.course, Class.status
        ).filter(Class.deleted_at.is_(None))
        return [tuple(row) for row in query.order_by(Class.name)]

    def list_active_with_students(self) -> List[Class]:
        """Return operational ACTIVE classes with only active, unreconciled enrollments."""
        return (
            self._session.query(Class)
            .options(
                selectinload(Class.teachers),
                selectinload(Class.enrollments).selectinload(Enrollment.student),
                with_loader_criteria(
                    Enrollment,
                    lambda enrollment: (
                        (enrollment.status == "ACTIVE")
                        & (enrollment.reconciled_into_enrollment_id.is_(None))
                    ),
                    include_aliases=True,
                ),
            )
            .filter(
                Class.deleted_at.is_(None),
                Class.status == "ACTIVE",
            )
            .order_by(Class.name)
            .all()
        )

    def list_archived(self) -> List[Class]:
        return self._session.query(Class).options(joinedload(Class.teachers), joinedload(Class.enrollments)).filter(Class.deleted_at.is_not(None)).order_by(Class.name).all()

    def list_all(self) -> List[Class]:
        return self._session.query(Class).options(joinedload(Class.teachers), joinedload(Class.enrollments)).order_by(Class.name).all()

    def get_by_id_with_relations(self, class_id: int) -> Optional[Class]:
        return self._session.query(Class).options(joinedload(Class.teachers), joinedload(Class.enrollments).joinedload(Enrollment.student)).filter(Class.id == class_id).first()

    def get_fee_version_for_date(self, class_id: int, on_date: date) -> Optional[ClassFeeHistory]:
        return (
            self._session.query(ClassFeeHistory)
            .filter(ClassFeeHistory.class_id == class_id, ClassFeeHistory.effective_from <= on_date)
            .order_by(ClassFeeHistory.effective_from.desc(), ClassFeeHistory.id.desc())
            .first()
        )

    def add_fee_version(
        self,
        class_id: int,
        *,
        effective_from: date,
        fee: Optional[int],
        source: str,
        changed_by: Optional[str] = None,
    ) -> ClassFeeHistory:
        version = ClassFeeHistory(
            class_id=class_id,
            effective_from=effective_from,
            fee=fee,
            source=source,
            changed_by=changed_by,
        )
        self._session.add(version)
        return version

    def flush(self) -> None:
        """Materialize pending Class identity inside the caller transaction."""
        self._session.flush()

    def search_classes(self, query: str) -> List[Class]:
        q = self._session.query(Class).options(joinedload(Class.teachers), joinedload(Class.enrollments)).filter(Class.deleted_at.is_(None))
        if query:
            q = q.filter(or_(Class.name.ilike(f"%{query}%"), Class.course.ilike(f"%{query}%"), Class.teacher.ilike(f"%{query}%")))
        return q.all()

    def get_highest_class_number(self) -> Optional[int]:
        all_codes = [c.name for c in self._session.query(Class.name).all() if c.name]
        pattern = re.compile(r"^CLS(\d+)$")
        max_num = None
        for code in all_codes:
            match = pattern.match(code)
            if match:
                num = int(match.group(1))
                if max_num is None or num > max_num:
                    max_num = num
        return max_num

    def add(self, class_obj: Class) -> Class:
        self._session.add(class_obj)
        return class_obj

    def delete(self, class_obj: Class) -> None:
        self._session.delete(class_obj)
